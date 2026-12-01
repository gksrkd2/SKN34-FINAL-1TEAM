"""공종 공용 평가 도구. 준비·검색·상담 측정·채점 집계."""

import argparse
import asyncio
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent if "__file__" in globals() else Path("/app")
ROOT = HERE.parents[1] if "__file__" in globals() else HERE


def jsonl(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]


def unique(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f"중복: {k}")
        result[k] = row
    return result


def load_set(questions, rubric):
    qs = unique(jsonl(questions), lambda r: r["id"])
    rubrics = unique(jsonl(rubric), lambda r: r["id"])
    if not qs or qs.keys() != rubrics.keys():
        raise ValueError("질문·채점표 ID가 일치하지 않습니다.")
    rows = []
    for qid, q in qs.items():
        turns = q["turns"]
        rs = rubrics[qid]["turn_rubrics"]
        if q["split"] != rubrics[qid]["split"] or not turns or len(turns) != len(rs):
            raise ValueError(f"문항·채점표 턴 불일치: {qid}")
        for n, (question, r) in enumerate(zip(turns, rs, strict=True), 1):
            if r["turn"] != n or not isinstance(question, str) or not question.strip():
                raise ValueError(f"잘못된 턴: {qid}/{n}")
            if r["evidence_scope"] not in ("rank", "partial", "none"):
                raise ValueError(f"잘못된 검색 범위: {qid}/{n}")
            if r["evidence_scope"] == "rank" and not r["gold"]:
                raise ValueError(f"검색 정답 누락: {qid}/{n}")
            if r["ask_back"]["state"] not in ("required", "none", "optional"):
                raise ValueError(f"잘못된 되물음 상태: {qid}/{n}")
            if not r["expected_trade_options"] or not r["expect"]:
                raise ValueError(f"판정 기준 누락: {qid}/{n}")
            rows.append({**r, "id": qid, "question": question, "split": q["split"]})
    return rows


def gold_key(g):
    return (g["dataset_key"], g["dataset_version"], g["record_key"], g["content_hash"])


async def db_worker(payload):
    # Docker API 컨테이너의 별도 프로세스에서 실행한다. API 키는 읽거나 출력하지 않는다.
    from app.agent.v3.trades import BY_CODE, TAG_TO_CODE
    from app.config import settings
    from app.db import SessionLocal, engine
    from app.knowledge import search3, service
    from app.knowledge.models import RagChunk
    from app.refprice.models import RefDatasetVersion
    from sqlalchemy import select, text

    if settings.app_env != "local":
        raise ValueError("로컬 환경에서만 평가합니다.")
    trade = payload["trade"]
    if trade not in BY_CODE:
        raise ValueError("등록되지 않은 공종입니다.")
    try:
        async with SessionLocal() as session:
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            ix, versions = await service.index_with_versions(session)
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
            await session.rollback()
        ref_by_rid = {item.chunk.rid: item.chunk.ref for item in ix.items}
        by_key = {r[:4]: ref_by_rid.get(f"{r[0]}/{r[2]}") for r in identities}
        missing = []
        rows = []
        for row in payload["rows"]:
            gold = {}
            for g in row["gold"]:
                ref = by_key.get(gold_key(g))
                if ref is None or (g.get("ref") and g["ref"] != ref):
                    missing.append(
                        {"id": row["id"], "turn": row["turn"], "key": list(gold_key(g))}
                    )
                    continue
                gold[ref] = max(gold.get(ref, 0), g["grade"])
            if row["evidence_scope"] == "rank":
                entry = {"id": row["id"], "turn": row["turn"], "gold": gold}
                if payload["mode"] != "search":
                    rows.append(entry)
                    continue
                # 고정 공종·원문 질문의 독립 검색 평가. 실제 LLM 해석/필터 결과가 아니다.
                start = perf_counter()
                found = search3.search(
                    ix, row["question"], trades=[trade], tags=TAG_TO_CODE, k=10
                )
                elapsed = (perf_counter() - start) * 1000
                rows.append(
                    {
                        **entry,
                        "ranked": [hit.ref for hit in found.hits],
                        "elapsed_ms": elapsed,
                    }
                )
        fingerprint = hashlib.sha256(
            json.dumps(identities, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        return {
            "active_datasets": len(versions),
            "chunks": len(ix.items),
            "data_fingerprint": fingerprint,
            "missing_gold": missing,
            "rankings": rows,
        }
    finally:
        await engine.dispose()


def run_db(trade, rows, mode):
    # 평가 폴더를 컨테이너에 마운트하거나 환경을 수정할 필요 없이 소스와 입력만 전달.
    proc = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            Path(__file__).read_text(encoding="utf-8"),
            "--worker",
        ],
        cwd=ROOT,
        input=json.dumps(
            {"trade": trade, "rows": rows, "mode": mode}, ensure_ascii=False
        ),
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError(
            "로컬 API 컨테이너의 읽기 전용 점검 실패 (종료 코드 "
            f"{proc.returncode}). DB·Compose 상태를 확인하세요."
        )
    data = json.loads(proc.stdout)
    if data["missing_gold"]:
        raise ValueError(
            "활성 DB 정답 근거 불일치: "
            + json.dumps(data["missing_gold"], ensure_ascii=False)
        )
    if not data["chunks"]:
        raise ValueError("활성 지식이 없습니다.")
    return data


def rate(values, expected):
    measured = [v for v in values if v is not None]
    return {
        "value": sum(measured) / len(measured) if measured else None,
        "numerator": sum(measured),
        "denominator": len(measured),
        "expected": expected,
    }


def latency(values):
    if any(
        v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v < 0)
        for v in values
    ):
        raise ValueError("지연시간은 0 이상의 유한한 밀리초여야 합니다.")
    xs = sorted(v for v in values if v is not None)

    def percentile(p):
        if not xs:
            return None
        pos = (len(xs) - 1) * p
        lo, hi = math.floor(pos), math.ceil(pos)
        return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)

    return {
        "p50_ms": percentile(0.5),
        "p95_ms": percentile(0.95),
        "measured": len(xs),
        "expected": len(values),
    }


def aggregate_search(data):
    sys.path.insert(0, str(ROOT / "evaluation" / "rag"))
    from metrics import scores

    rankings = data["rankings"]
    for r in rankings:
        r["scores"] = scores(r["ranked"], r["gold"])
    names = ("hit@1", "hit@5", "recall@5", "mrr", "ndcg@5")
    data["metrics"] = {
        ("mrr@10" if m == "mrr" else m): rate(
            [r["scores"][m] for r in rankings], len(rankings)
        )
        for m in names
    }
    data["search_latency"] = latency([r["elapsed_ms"] for r in rankings])
    data["scope"] = "standalone_fixed_trade_raw_question_top10"
    return data


def aggregate_judgments(rows, observations):
    keyed = unique(observations, lambda r: (r["id"], r["turn"]))
    expected = {(r["id"], r["turn"]) for r in rows}
    if keyed.keys() - expected:
        raise ValueError("평가 세트에 없는 판정이 있습니다.")
    pairs = [(r, keyed.get((r["id"], r["turn"]), {})) for r in rows]
    n = len(rows)

    def boolean(name, obs):
        value = obs.get(name)
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{name}: true/false/null만 허용")
        return value

    def flag(name):
        return rate([boolean(name, obs) for _, obs in pairs], n)

    def counts(good, total):
        nums, dens = [], []
        for _, obs in pairs:
            a, b = obs.get(good), obs.get(total)
            if a is None and b is None:
                continue
            if type(a) is not int or type(b) is not int or not 0 <= a <= b:
                raise ValueError(f"잘못된 판정 수치: {good}/{total}")
            nums.append(a)
            dens.append(b)
        return {
            "value": sum(nums) / sum(dens) if sum(dens) else None,
            "numerator": sum(nums),
            "denominator": sum(dens),
            "measured_turns": len(nums),
            "expected_turns": n,
        }

    trades, asks, grouped = [], [], {}
    for row, obs in pairs:
        actual = obs.get("actual_trades")
        if actual is not None and (
            not isinstance(actual, list) or not all(isinstance(x, str) for x in actual)
        ):
            raise ValueError("actual_trades는 공종 코드 목록이어야 합니다.")
        trades.append(
            None
            if actual is None
            else int(
                sorted(actual) not in [sorted(t) for t in row["expected_trade_options"]]
            )
        )
        if row["ask_back"]["state"] != "optional":
            asks.append(boolean("ask_back_error", obs))
        grouped.setdefault(row["id"], []).append(boolean("passed", obs))
    success = [
        False if False in v else True if all(x is True for x in v) else None
        for v in grouped.values()
    ]
    out = {
        "faithfulness": counts("supported_claims", "groundable_claims"),
        "relevance": flag("relevant"),
        "correctness": flag("correct"),
        "success_rate": rate(success, len(grouped)),
        "hallucination_rate": flag("hallucinated"),
        "trade_error_rate": rate(trades, n),
        "ask_back_error_rate": rate(asks, len(asks)),
        "citation_error_rate": counts("citation_errors", "citations_checked"),
        "response_latency": latency([obs.get("response_ms") for _, obs in pairs]),
    }
    # 완전한 호출 범위임을 확인한 사용량만 합산한다. 누락은 0으로 대체하지 않는다.
    usage_fields = ("input_tokens", "cached_tokens", "output_tokens", "cost_usd")
    usage = [
        obs["usage"]
        for _, obs in pairs
        if obs.get("usage_complete") is True and isinstance(obs.get("usage"), dict)
    ]
    for item in usage:
        if any(
            type(item.get(k)) not in (int, float)
            or not math.isfinite(item[k])
            or item[k] < 0
            for k in usage_fields
        ):
            raise ValueError("완전 사용량에 필수 수치가 없습니다.")
    out["usage"] = {
        "complete_turns": len(usage),
        "expected_turns": n,
        "cost_pricing_complete_turns": sum(
            obs.get("usage_complete") is True and obs.get("cost_complete") is True
            for _, obs in pairs
        ),
        "cost_basis": sorted(
            {
                call["cost_basis"]
                for _, obs in pairs
                for call in obs.get("calls", [])
                if call.get("cost_basis")
            }
        ),
        "measured_totals": {k: sum(x[k] for x in usage) for k in usage_fields}
        if usage
        else None,
    }
    return out


def aggregate_live_search(rows, observations, trade, gold_rows):
    """실제 상담 경로의 첫 공종 검색을 평가한다. 검색 미호출과 미실행을 구분한다."""
    sys.path.insert(0, str(ROOT / "evaluation" / "rag"))
    from metrics import scores

    keyed = unique(observations, lambda r: (r["id"], r["turn"]))
    gold = unique(gold_rows, lambda r: (r["id"], r["turn"]))
    rankings, durations = [], []
    no_search_turns = 0
    unobserved_turns = 0
    rank_turns = [r for r in rows if r["evidence_scope"] == "rank"]
    for row in rows:
        key = row["id"], row["turn"]
        obs = keyed.get(key, {})
        completed = obs.get("status") == "completed"
        searches = obs.get("searches")
        if completed and isinstance(searches, list):
            if searches:
                durations.append(obs.get("search_ms"))
            else:
                no_search_turns += 1
        else:
            unobserved_turns += 1
        if key not in gold or not completed or not isinstance(searches, list):
            continue
        matching = [
            s
            for s in searches
            if trade == s.get("trade") or trade in (s.get("trades") or [])
        ]
        # 실제 담당 검색이 없으면 검색 실패(빈 순위). 관측 실패는 미측정.
        first = matching[0] if matching else {"ranked": []}
        ranked = first.get("ranked")
        if not isinstance(ranked, list) or not all(
            isinstance(ref, str) for ref in ranked
        ):
            continue
        entry = {**gold[key], "ranked": ranked[:10], "search_called": bool(matching)}
        entry["scores"] = scores(entry["ranked"], entry["gold"])
        rankings.append(entry)
    names = ("hit@1", "hit@5", "recall@5", "mrr", "ndcg@5")
    return {
        "scope": "live_first_trade_search_top10_observation",
        "rankings": rankings,
        "metrics": {
            ("mrr@10" if m == "mrr" else m): rate(
                [r["scores"][m] for r in rankings], len(rank_turns)
            )
            for m in names
        },
        "search_latency": latency(durations),
        "no_search_turns": no_search_turns,
        "unobserved_turns": unobserved_turns,
    }


def judgment_template(rows):
    fields = (
        "answer",
        "analysis",
        "actual_trades",
        "supported_claims",
        "groundable_claims",
        "relevant",
        "correct",
        "passed",
        "hallucinated",
        "ask_back_error",
        "citation_errors",
        "citations_checked",
        "response_ms",
        "search_ms",
        "searches",
        "usage_complete",
        "cost_complete",
        "usage",
        "notes",
    )
    return [
        {
            "id": row["id"],
            "turn": row["turn"],
            "question": row["question"],
            **dict.fromkeys(fields),
        }
        for row in rows
    ]


def live_run(args, rows):
    # Transfer only evaluation source into a separate process, not the running web server.
    usage_source = (HERE / "api_usage.py").read_text(encoding="utf-8")
    runner_source = (HERE / "live_evaluation.py").read_text(encoding="utf-8")
    bootstrap = (
        "import sys, types\n"
        "m=types.ModuleType('api_usage'); sys.modules[m.__name__]=m\n"
        f"exec(compile({usage_source!r}, 'api_usage.py', 'exec'), m.__dict__)\n"
        f"exec(compile({runner_source!r}, 'live_evaluation.py', 'exec'))\n"
    )
    active = run_db(args.trade, rows, "check")
    payload = {
        "trade": args.trade,
        "rows": rows,
        "project_id": args.project_id,
        "user_id": args.user_id,
        "view": args.view,
        "budget": args.budget,
        "estimated": args.estimated_budget,
        "target": args.target_budget,
        "prepare_only": not args.execute,
        "data_fingerprint": active["data_fingerprint"],
    }
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "api",
        "python",
        "-u",
        "-c",
        bootstrap,
    ]
    if not args.execute:
        result = subprocess.run(
            command,
            cwd=ROOT,
            input=json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(
                f"Live runner preflight failed (exit {result.returncode})."
            )
        print(result.stdout, end="")
        return
    if not args.out:
        raise ValueError("Live execution requires a new --out JSONL file.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # Persist every completed or stopped turn immediately. Never overwrite a prior run.
    with args.out.open("x", encoding="utf-8") as output:
        proc = subprocess.Popen(
            command,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False))
            proc.stdin.close()
            for line in proc.stdout:
                row = json.loads(line)
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
                print(
                    row["id"],
                    row["turn"],
                    row["status"],
                    row["budget_upper_usd"],
                    flush=True,
                )
                if row.get("pilot_projection"):
                    print(
                        "Pilot:",
                        json.dumps(row["pilot_projection"], ensure_ascii=False),
                        flush=True,
                    )
                if row.get("budget_target_reached"):
                    print("목표 비용 중단 기준 도달. 추가 API 호출 금지.", flush=True)
            if proc.wait():
                raise RuntimeError(
                    "Live runner failed; preserve partial results and do not retry blindly."
                )
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trade", required=True)
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--rubric", type=Path)
    parser.add_argument("--out", type=Path, help="결과 파일 (기존 파일 덮어쓰기 금지)")
    sub = parser.add_subparsers(dest="mode", required=True)
    check = sub.add_parser("check", help="질문·채점표 검증")
    check.add_argument("--db", action="store_true", help="활성 DB 정답 근거까지 검증")
    sub.add_parser("search", help="별도 검색 성능 평가 (유료 호출 없음)")
    sub.add_parser("template", help="실제 챗봇 판정 기록용 빈 JSONL 생성")
    score = sub.add_parser(
        "score", help="실제 챗봇 판정 JSONL 집계 (추가 API 호출 없음)"
    )
    score.add_argument("--judgments", type=Path, required=True)
    live = sub.add_parser(
        "live", help="격리된 실제 에이전트 평가 (기본은 무과금 준비 확인)"
    )
    live.add_argument("--project-id", required=True)
    live.add_argument("--user-id", required=True)
    live.add_argument(
        "--view", choices=("vendors", "quotes", "plan", "thread"), required=True
    )
    live.add_argument("--budget", default="2")
    budget_modes = live.add_mutually_exclusive_group()
    budget_modes.add_argument(
        "--estimated-budget",
        action="store_true",
        help="입력 토큰 추정 상한 허용 (엄격한 비용 보장 아님)",
    )
    budget_modes.add_argument(
        "--target-budget",
        action="store_true",
        help="실제 응답 사용량 기반 비용 누적, 목표 예산의 90%에서 중단 (절대 상한 아님)",
    )
    live.add_argument(
        "--execute", action="store_true", help="유료 실행을 명시적으로 승인"
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.trade):
        parser.error("공종 코드 형식이 올바르지 않습니다.")
    folder = HERE / "trades" / args.trade
    q = args.questions or folder / "stage2-baseline.jsonl"
    r = args.rubric or folder / "stage2-baseline-rubric.jsonl"
    rows = load_set(q, r)
    if args.mode == "live":
        live_run(args, rows)
        return
    if args.mode == "template":
        if args.out is None:
            parser.error("template은 --out 경로가 필요합니다.")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as stream:
            for row in judgment_template(rows):
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"판정 기록 양식: {args.out} ({len(rows)}턴)")
        return
    summary = {
        "trade": args.trade,
        "questions": len({x["id"] for x in rows}),
        "turns": len(rows),
        "rank_turns": sum(x["evidence_scope"] == "rank" for x in rows),
        "required_ask_turns": sum(x["ask_back"]["state"] == "required" for x in rows),
        "questions_sha256": hashlib.sha256(q.read_bytes()).hexdigest(),
        "rubric_sha256": hashlib.sha256(r.read_bytes()).hexdigest(),
    }
    if args.mode == "search":
        summary.update(aggregate_search(run_db(args.trade, rows, "search")))
    elif args.mode == "score":
        observations = jsonl(args.judgments)
        summary.update(aggregate_judgments(rows, observations))
        if any(
            "searches" in obs and obs.get("status") == "completed"
            for obs in observations
        ):
            active = run_db(args.trade, rows, "check")
            fingerprints = {
                obs.get("data_fingerprint")
                for obs in observations
                if obs.get("status") == "completed"
            }
            if fingerprints != {active["data_fingerprint"]}:
                raise ValueError(
                    "평가 당시 활성 자료 지문을 확인할 수 없습니다. 검색 지표 집계 중단."
                )
            summary["live_search"] = aggregate_live_search(
                rows, observations, args.trade, active["rankings"]
            )
    elif args.db:
        summary.update(run_db(args.trade, rows, "check"))
    result = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(result + "\n")
    print(result)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        print(
            json.dumps(asyncio.run(db_worker(json.load(sys.stdin))), ensure_ascii=False)
        )
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        main()
