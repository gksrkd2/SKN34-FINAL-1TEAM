"""Evaluation-only ASGI runner; database changes are rolled back."""

import asyncio
import hashlib
import json
import sys
import uuid
from contextlib import ExitStack
from time import perf_counter
from unittest.mock import patch

from api_usage import BudgetStop, Guard

SCOPE = {
    "response": "local_asgi_request_to_sse_done",
    "search": "original_search3_or_bm25_calls_only",
    "ranking": "same_arguments_top10_replay_after_response",
    "auth": "verified_customer_dependency_override",
    "database": "real_db_savepoints_outer_rollback",
    "cache": "process_local_replay_and_waiting",
    "excluded": ["network", "browser", "redis_io", "durable_commit", "top10_replay"],
    "database_difference": "outer_transaction_held_across_turns_and_llm_calls",
}


class Observation:
    def __init__(self):
        self.calls = []
        self.result = None
        self.diagnostics = []

    def wrap(self, engine, original):
        from app.agent.v3.trades import TAG_TO_CODE
        from app.knowledge import bm25

        def search(ix, q, **kwargs):
            start = perf_counter()
            result = original(ix, q, **kwargs)
            elapsed = (perf_counter() - start) * 1000
            k = kwargs.get("k", 6)
            query = (q or "")[:80]
            policy_text = kwargs.get("policy_text") or query
            _, excluded = bm25.policy_of(policy_text)
            excluded = set(excluded) | set(kwargs.get("exclude_kinds", ()))
            trades = list(kwargs.get("trades", ()))
            if engine == "bm25":
                trade = kwargs.get("trade")
                terms = " ".join([query, *kwargs.get("queries", ())])
                trades = [trade] if trade else bm25.trades_of(terms)
                trades = [TAG_TO_CODE.get(t, t) for t in trades]
            returned = [h.ref for h in result.hits]
            self.calls.append(
                (
                    {
                        "engine": engine,
                        "trades": trades,
                        "query": query,
                        "policy_text": policy_text,
                        "policy": result.policy,
                        "exclude_kinds": sorted(excluded),
                        "k": k,
                        "returned": returned,
                        "retained": returned.copy(),
                        "enough": result.enough,
                        "elapsed_ms": elapsed,
                        "index_version": ix.version,
                    },
                    original,
                    ix,
                    q,
                    kwargs,
                )
            )
            return result

        return search

    def install(self, stack):
        from app.agent.v3 import answer, turn
        from app.knowledge import bm25, search3, search_diagnostics

        stack.enter_context(
            patch.object(search3, "search", self.wrap("search3", search3.search))
        )
        stack.enter_context(
            patch.object(bm25, "search", self.wrap("bm25", bm25.search))
        )
        original_turn = turn.run_turn
        original_search = answer.search

        async def observed_turn(*args, **kwargs):
            self.result = await original_turn(*args, **kwargs)
            diagnostics = search_diagnostics.active.get()
            if diagnostics is not None:
                self.diagnostics = list(diagnostics.searches)
            return self.result

        def observed_search(kb, q, trade):
            before = len(self.calls)
            result = original_search(kb, q, trade)
            # The current specialist path calls one base search then filters it.
            # With multiple searches, do not guess individual filter attribution.
            if len(self.calls) == before + 1:
                record = self.calls[before][0]
                record["retained"] = [h.ref for h in result.hits]
                record["retained_enough"] = result.enough
            return result

        stack.enter_context(patch.object(turn, "run_turn", observed_turn))
        stack.enter_context(patch.object(answer, "search", observed_search))
        return self

    def finish(self, analysis):
        from app.knowledge import search_diagnostics

        refs = set((analysis or {}).get("refs", ()))
        search3_records = [r for r, *_ in self.calls if r["engine"] == "search3"]
        # Capture the complete retained set before the router clears its context.
        if len(search3_records) == len(self.diagnostics) and all(
            r["query"] == d.query
            for r, d in zip(search3_records, self.diagnostics, strict=True)
        ):
            for r, d in zip(search3_records, self.diagnostics, strict=True):
                r["retained"] = [ref for ref in r["returned"] if ref in d.retained]
                r["retained_enough"] = d.enough
        out = []
        token = search_diagnostics.active.set(None)
        try:
            for record, original, ix, q, kwargs in self.calls:
                if record["k"] >= 10:
                    ranked = record["returned"][:10]
                else:
                    extended = original(ix, q, **{**kwargs, "k": 10})
                    ranked = [h.ref for h in extended.hits[:10]]
                    if ranked[: record["k"]] != record["returned"]:
                        raise ValueError(
                            "Top10 replay does not match original search prefix"
                        )
                record["ranked"] = ranked
                record["used"] = [ref for ref in record["retained"] if ref in refs]
                out.append(record)
        finally:
            search_diagnostics.active.reset(token)
        return out


async def request_turn(app, body):
    """Run the real ASGI middleware/router and time receipt of the done event."""
    data = json.dumps(body, ensure_ascii=False).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/ai/turns",
        "raw_path": b"/ai/turns",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"accept", b"text/event-stream"),
            (b"x-local-ai-analysis", b"1"),
            (b"content-length", str(len(data)).encode()),
        ],
        "client": ("127.0.0.1", 0),
        "server": ("evaluation", 80),
    }
    pending = True
    status = None
    done = None
    analysis = None
    done_at = None
    buffer = b""
    start = perf_counter()

    async def receive():
        nonlocal pending
        if pending:
            pending = False
            return {"type": "http.request", "body": data, "more_body": False}
        await asyncio.Future()

    async def send(message):
        nonlocal status, done, analysis, done_at, buffer
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body" and status == 200:
            buffer += message.get("body", b"")
            while b"\n\n" in buffer:
                frame, buffer = buffer.split(b"\n\n", 1)
                event, _, raw = frame.partition(b"\ndata: ")
                if event == b"event: done":
                    done_at = perf_counter()
                    done = json.loads(raw)
                elif event == b"event: local_analysis":
                    analysis = json.loads(raw)

    await app(scope, receive, send)
    if status != 200 or done is None or done_at is None:
        raise ValueError(f"Missing SSE done (HTTP {status})")
    return done, analysis, (done_at - start) * 1000


async def active_fingerprint(session, versions):
    from app.knowledge.models import RagChunk
    from app.refprice.models import RefDatasetVersion
    from sqlalchemy import select

    result = await session.execute(
        select(
            RefDatasetVersion.dataset_key,
            RefDatasetVersion.version,
            RagChunk.record_key,
            RagChunk.content_hash,
            RefDatasetVersion.processed_sha256,
        )
        .join(RefDatasetVersion, RagChunk.dataset_id == RefDatasetVersion.id)
        .where(RagChunk.dataset_id.in_(versions))
        .order_by(RefDatasetVersion.dataset_key, RagChunk.record_key)
    )
    identities = [tuple(row) for row in result]
    return hashlib.sha256(
        json.dumps(identities, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


async def run(payload):
    from app import db
    from app.agent.v3.trades import BY_CODE
    from app.auth.deps import current_user_optional
    from app.auth.models import User
    from app.chat import service as chat_service
    from app.chat.tools import project_facts
    from app.config import settings
    from app.knowledge import service
    from app.main import app
    from app.project.models import Project
    from app.shared.clock import today_seoul
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker

    if settings.app_env != "local" or not settings.llm_live:
        raise ValueError("Local live environment required")
    if not settings.openai_api_key.get_secret_value() or (
        settings.jev_enabled and not settings.openrouter_api_key.get_secret_value()
    ):
        raise ValueError("Required API keys missing")
    if payload["trade"] not in BY_CODE:
        raise ValueError("Unknown trade")
    pid = uuid.UUID(payload["project_id"])
    uid = uuid.UUID(payload["user_id"])
    guard = Guard(
        payload["budget"],
        estimated=payload["estimated"],
        target=payload.get("target", False),
    )
    today = today_seoul()
    expected_fingerprint = payload.get("data_fingerprint")
    prepare = payload.get("prepare_only")
    try:
        async with db.SessionLocal() as session:
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            project = await session.get(Project, pid)
            user = await session.get(User, uid)
            if (
                not project
                or project.owner_id != uid
                or not user
                or user.role != "customer"
                or user.status != "active"
            ):
                raise ValueError("Test project and customer ownership mismatch")
            facts = await project_facts(session, user, pid, today)
            ix, versions = await service.index_with_versions(session)
            fingerprint = await active_fingerprint(session, versions)
            if expected_fingerprint is not None and fingerprint != expected_fingerprint:
                raise ValueError("Active data fingerprint differs from validated data")
            session.expunge(user)
            await session.rollback()
        if not ix.items:
            raise ValueError("No active knowledge")

        async def verified_user():
            return user

        cache = {}

        async def get_json(key):
            return cache.get(key)

        async def set_json(key, value, ttl):
            if value is None:
                cache.pop(key, None)
            else:
                cache[key] = value

        # Real repository writes and session commits occur within savepoints;
        # the outer transaction is never committed, even on a paid-call stop.
        async with db.engine.connect() as conn:
            outer = await conn.begin()
            try:
                await conn.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                )
                isolated_sessions = async_sessionmaker(
                    conn,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
                async with isolated_sessions() as session:
                    current_ix, current_versions = await service.index_with_versions(
                        session
                    )
                    if (
                        current_ix.version != ix.version
                        or await active_fingerprint(session, current_versions)
                        != fingerprint
                    ):
                        raise ValueError("Active data changed before evaluation")
                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(db, "SessionLocal", isolated_sessions)
                    )
                    stack.enter_context(
                        patch.object(chat_service, "_get_json", get_json)
                    )
                    stack.enter_context(
                        patch.object(chat_service, "_set_json", set_json)
                    )
                    stack.enter_context(
                        patch.dict(
                            app.dependency_overrides,
                            {current_user_optional: verified_user},
                        )
                    )
                    if prepare:
                        # Free-mode smoke through the same real service/router.
                        # Guard rejects all outbound HTTP before transport.
                        stack.enter_context(
                            patch.object(chat_service, "mode", lambda: "free")
                        )
                        stack.enter_context(
                            patch.object(
                                guard,
                                "reserve",
                                lambda request: guard.stop("Preflight HTTP blocked"),
                            )
                        )
                        rows = [
                            {
                                "id": "preflight",
                                "turn": 1,
                                "question": "도배 실크벽지와 합지 차이는?",
                            }
                        ]
                    else:
                        rows = payload["rows"]
                    stack.enter_context(guard.install())
                    previous = None
                    chat_id = None
                    pilot_id = rows[0]["id"] if rows else None
                    for i, row in enumerate(rows):
                        if row["id"] != previous:
                            chat_id = None
                            previous = row["id"]
                        start = len(guard.calls)
                        observed = Observation()
                        base = {
                            "id": row["id"],
                            "turn": row["turn"],
                            "question": row["question"],
                            "data_fingerprint": fingerprint,
                            "measurement_scope": SCOPE,
                        }
                        body = {
                            "text": row["question"],
                            "client_key": uuid.uuid4().hex,
                            "chat_id": chat_id,
                            "context": {
                                "project_id": str(pid),
                                "screen": payload["view"],
                            },
                        }
                        try:
                            with ExitStack() as turn_stack:
                                observed.install(turn_stack)
                                done, local_analysis, response_ms = await request_turn(
                                    app, body
                                )
                            if guard.stopped:
                                # SDK가 차단 예외를 변환해도 중단된 턴을 정상 평가로 기록하지 않는다.
                                raise BudgetStop(guard.stopped)
                            if observed.result is None:
                                raise ValueError("Real agent result not observed")
                            searches = observed.finish(local_analysis)
                            if any(s["index_version"] != ix.version for s in searches):
                                raise ValueError(
                                    "Search index changed during evaluation"
                                )
                            result = observed.result
                            if prepare:
                                if guard.calls or guard.stopped or not searches:
                                    raise ValueError(
                                        "Preflight did not observe an unpaid search"
                                    )
                                print(
                                    json.dumps(
                                        {
                                            "ready": True,
                                            "active_datasets": len(versions),
                                            "chunks": len(ix.items),
                                            "stage": facts.stage,
                                            "models": [
                                                settings.openai_agent_model,
                                                settings.openai_light_model,
                                                settings.openai_embedding_model,
                                                settings.jev_model,
                                            ],
                                            "budget_mode": guard.budget_mode,
                                            "data_fingerprint": fingerprint,
                                            "smoke": {
                                                "sse_done": True,
                                                "searches": len(searches),
                                                "paid_calls": 0,
                                            },
                                            "measurement_scope": SCOPE,
                                        }
                                    ),
                                    flush=True,
                                )
                                return
                            chat_id = done["chat_id"]
                            answer = result.answer
                            record = {
                                "status": "completed",
                                "answer": answer.model_dump(mode="json"),
                                "analysis": answer.trace.model_dump(mode="json"),
                                "local_analysis": local_analysis,
                                "public_answer": done["answer"],
                                "sse_done": True,
                                "actual_trades": list(answer.trace.trades),
                                "searches": searches,
                                "search_ms": sum(s["elapsed_ms"] for s in searches)
                                if searches
                                else None,
                                "response_ms": response_ms,
                            }
                            if (
                                guard.target
                                and row["id"] == pilot_id
                                and (
                                    i + 1 == len(rows) or rows[i + 1]["id"] != pilot_id
                                )
                            ):
                                usage = guard.summary()
                                if usage["usage_complete"]:
                                    record["pilot_projection"] = {
                                        "sample_questions": 1,
                                        "sample_turns": i + 1,
                                        "total_questions": len({r["id"] for r in rows}),
                                        "total_turns": len(rows),
                                        "sample_cost_usd": usage["usage"]["cost_usd"],
                                        "projected_cost_usd": round(
                                            usage["usage"]["cost_usd"]
                                            * len(rows)
                                            / (i + 1),
                                            6,
                                        ),
                                        "projected_conservative_usd": round(
                                            float(guard.spent) * len(rows) / (i + 1), 6
                                        ),
                                        "basis": "first_question_per_turn_extrapolation",
                                    }
                        except BudgetStop:
                            if prepare:
                                raise ValueError(
                                    "Unexpected API attempt in preflight"
                                ) from None
                            record = {"status": "budget_stopped"}
                        except Exception as exc:
                            if prepare:
                                raise
                            record = {
                                "status": "budget_stopped"
                                if guard.stopped
                                else "execution_failed",
                                "error_type": type(exc).__name__,
                            }
                        print(
                            json.dumps(
                                {**base, **record, **guard.summary(start)},
                                ensure_ascii=False,
                            ),
                            flush=True,
                        )
                        if record["status"] != "completed" or guard.target_reached:
                            return
            finally:
                await outer.rollback()
    finally:
        await db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(run(json.load(sys.stdin)))
