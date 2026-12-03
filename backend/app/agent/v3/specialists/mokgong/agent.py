"""목공 공통 지식 경로와 승인된 base/R24 상담 경로를 연결한다."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.agent.v3.answer import KB, Part, Task
from app.agent.v3.schemas import Section, Sentence
from app.knowledge import bm25

from . import source_policy, topics

logger = logging.getLogger(__name__)

_APPROVED_CACHE_SHA256 = "8956f38ceaae4a65343a39173c878f095c38cac2ae704d689246127dbbc3c2a5"
_APPROVED_BASE_INDEX_FINGERPRINT = (
    "06d0095613e320ea1180787c5a3f5c438189bfba8713710addce35ea276156f5"
)
_EXPECTED_EMBEDDING_MODEL = "text-embedding-3-small"
_EXPECTED_CACHE_COVERAGE = {"total": 2182, "available": 2182}
_APPROVED_ASSET_HASHES = {
    "index_source": "917ddd51f30e76333bf91a3271156d3b61a3c6679d9a85e8397e668882c70311",
    "source_policy_py": "850e9fc1ac444241e81365f5def406e18fb827cbe4426fded1c5a551b8441350",
    "verified_rag_csv": "1dccbae7b95b3066de4c7fa37408dc4d0a6d9c4dd514806474c785601bc15024",
    "source_policy": "d9ab1d96cb112764288b362a25e31f3cc69bf5af86e61e3c75f0da0ba113b17a",
}


@dataclass(frozen=True)
class _ApprovedKnowledge:
    kb: object
    cache: object


@dataclass(frozen=True)
class _Runtime:
    kb: object
    model: object
    search: object
    options: object


def _asset_hashes(root: Path) -> dict[str, str]:
    backend = root / "backend"
    paths = {
        "index_source": backend / "app/agent/v3/specialists/mokgong/engine/index.py",
        "source_policy_py": backend / "app/agent/v3/specialists/mokgong/source_policy.py",
        "verified_rag_csv": backend
        / "app/agent/v3/specialists/mokgong/engine/data/16_mokgong_verified_rag.csv",
        "source_policy": backend / "app/agent/v3/specialists/mokgong/source_policy.json",
    }
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest().lower() for name, path in paths.items()
    }


@lru_cache(maxsize=2)
def _approved_knowledge(embedding_model: str) -> _ApprovedKnowledge:
    """승인된 로컬 색인과 임베딩만 읽는다. 공급자 호출은 하지 않는다."""
    from app.agent.v3.specialists.mokgong.engine.index import ROOT, build_index
    from app.agent.v3.specialists.mokgong.engine.retrieval import EmbeddingCache

    if embedding_model != _EXPECTED_EMBEDDING_MODEL:
        raise RuntimeError("approved_mokgong_embedding_model_changed")
    if _asset_hashes(ROOT) != _APPROVED_ASSET_HASHES:
        raise RuntimeError("approved_mokgong_source_assets_changed")

    cache_path = ROOT / "evaluation/v3/trades/mokgong/v2_dev/embeddings_001.json"
    if not cache_path.is_file():
        raise RuntimeError("approved_mokgong_embedding_cache_missing")
    cache_sha = hashlib.sha256(cache_path.read_bytes()).hexdigest().lower()
    if cache_sha != _APPROVED_CACHE_SHA256:
        raise RuntimeError("approved_mokgong_embedding_cache_changed")

    kb = build_index()
    if kb.fingerprint != _APPROVED_BASE_INDEX_FINGERPRINT:
        raise RuntimeError("approved_mokgong_index_fingerprint_changed")
    cache = EmbeddingCache.load(cache_path, model=embedding_model, dimensions=1536)
    if cache.coverage(kb) != _EXPECTED_CACHE_COVERAGE:
        raise RuntimeError("approved_mokgong_embedding_cache_coverage_incomplete")
    return _ApprovedKnowledge(kb=kb, cache=cache)


def _build_runtime() -> _Runtime:
    """기존 app.agent.llm 경계와 QA10에서 검증한 색인/검색 조립을 재사용한다."""
    from app.agent.v3.specialists.mokgong.engine.providers import (
        ApiBudget,
        ProjectEmbedder,
        ProjectModel,
        require_live,
    )
    from app.agent.v3.specialists.mokgong.engine.retrieval import LocalSearch
    from app.agent.v3.specialists.mokgong.engine.schemas import ConsultOptions
    from app.agent.v3.specialists.mokgong.engine.search_pipeline import R24Search
    from app.config import settings

    require_live()
    approved = _approved_knowledge(settings.openai_embedding_model)
    budget = ApiBudget(max_generation_calls=3, max_embedding_calls=2)
    model = ProjectModel(budget)
    embedder = ProjectEmbedder(budget)
    search = R24Search(LocalSearch(cache=approved.cache, embedder=embedder.embed_texts))
    options = ConsultOptions(
        strategy="R24",
        max_model_calls=3,
        max_search_calls=2,
        evidence_limit=12,
    )
    return _Runtime(kb=approved.kb, model=model, search=search, options=options)


def _span_offsets(root_question: str, assigned_question: str) -> list[tuple[int, int, str]]:
    """원문에 한 번만 나타나는 정확한 연속 구절만 offset으로 인정한다."""
    if not root_question or not assigned_question:
        raise ValueError("assigned_wood_request_spans_required")
    start = root_question.find(assigned_question)
    if start < 0 or root_question.find(assigned_question, start + 1) >= 0:
        raise ValueError("assigned_wood_request_source_spans_required")
    end = start + len(assigned_question)
    return [(start, end, root_question[start:end])]


def _request_for_task(task: Task):
    from app.agent.v3.specialists.mokgong.engine.schemas import ConsultationState
    from app.agent.v3.specialists.mokgong.engine.stateful_requirements import (
        valid_context_conditions,
    )
    from app.agent.v3.specialists.mokgong.engine.subordinate import (
        WoodAssignedRequest,
        WoodContext,
        WoodRequestSpan,
    )
    from app.agent.v3.trades import BY_CODE, mention_spans, trades_in

    if task.slot and task.value:
        # 슬롯 답변은 기존 Task.search_text 규칙대로 원 질문과 답을 함께 보낸다.
        root_question = task.search_text
        assigned_question = task.search_text
        spans = _span_offsets(root_question, assigned_question)
    elif task.source_question is not None and task.source_spans is not None:
        root_question = task.source_question
        spans = list(task.source_spans)
        assigned_question = "\n".join(quote for _, _, quote in spans)
    else:
        root_question = task.asked or task.text
        assigned_question = task.search_text
        spans = _span_offsets(root_question, assigned_question)
    raw_context = getattr(task, "wood_context", None)
    if raw_context is None:
        raw_context = getattr(task.ctx, "wood_context", None)
    if raw_context is None:
        context = WoodContext()
    elif isinstance(raw_context, WoodContext):
        context = raw_context.model_copy(deep=True)
    else:
        context = WoodContext.model_validate(raw_context)

    # Multi-trade routing keeps only the wood request spans. Retain the other
    # mentioned trade as context for a sequence question without assigning it
    # as a second wood request.
    if "order" in topics.goals(root_question):
        other_codes = [code for code in trades_in(root_question) if code != "mokgong"]
        assigned_ranges = [(start, end) for start, end, _ in spans]
        contextual_trades = [
            BY_CODE[code].ko
            for start, end, code in mention_spans(root_question, other_codes)
            if not any(a <= start and end <= b for a, b in assigned_ranges)
        ]
        if contextual_trades:
            condition = f"함께 언급된 공종 문맥: {', '.join(contextual_trades)}"
            if valid_context_conditions([condition]):
                context.context_conditions = list(
                    dict.fromkeys([*context.context_conditions, condition])
                )

    raw_state = getattr(task, "wood_state", None)
    if raw_state is None:
        raw_state = getattr(task.ctx, "wood_state", None)
    if raw_state is None:
        state = ConsultationState()
    elif isinstance(raw_state, ConsultationState):
        state = raw_state.model_copy(deep=True)
    else:
        state = ConsultationState.model_validate(raw_state)

    return WoodAssignedRequest(
        assigned_trade="mokgong",
        root_question=root_question,
        request_spans=[
            WoodRequestSpan(start_offset=start, end_offset=end, quote=quote)
            for start, end, quote in spans
        ],
        context=context,
        state=state,
    )


def _public_part(output) -> Part:
    """하위 상담의 공개 문장·근거 번호·출처·안내를 Part에 그대로 옮긴다."""
    part = Part(route="trade", trade="mokgong")
    paragraphs = [line for line in output.answer.split("\n\n") if line.strip()]
    if output.status == "failed":
        part.unknown = list(
            dict.fromkeys(
                [*(paragraphs or ["설명을 만들지 못했어요"]), *getattr(output, "notices", ())]
            )
        )
        return part
    if output.status == "no_evidence":
        part.unknown = list(
            dict.fromkeys(
                [
                    *(paragraphs or ["승인된 근거를 확인하지 못했습니다."]),
                    *getattr(output, "notices", ()),
                ]
            )
        )
        return part

    source_numbers = {source.id: index + 1 for index, source in enumerate(output.sources)}
    claim_lines: list[str] = []
    claim_sentences: list[Sentence] = []
    used_ids: list[str] = []
    for claim in output.claims:
        evidence_ids = list(dict.fromkeys(claim.evidence_ids))
        if not evidence_ids or any(
            evidence_id not in source_numbers for evidence_id in evidence_ids
        ):
            raise ValueError("wood_public_claim_citation_mapping_invalid")
        refs = ", ".join(str(source_numbers[evidence_id]) for evidence_id in evidence_ids)
        line = f"{claim.text} [근거 {refs}]"
        if line not in claim_lines:
            claim_lines.append(line)
            claim_sentences.append(Sentence(text=line, cites=evidence_ids))
        used_ids.extend(evidence_ids)

    if paragraphs[: len(claim_lines)] != claim_lines:
        raise ValueError("wood_public_answer_claim_order_mismatch")
    notice_lines = list(
        dict.fromkeys(
            [
                *paragraphs[len(claim_lines) :],
                *(getattr(output, "notices", ()) or ()),
            ]
        )
    )
    sentences = [*claim_sentences, *(Sentence(text=line) for line in notice_lines)]
    if not sentences:
        part.unknown = ["설명을 만들지 못했어요"]
        return part

    source_rows = [
        {
            "ref": source.id,
            "title": source.title,
            "kind": source.source_type,
            "publisher": source.authority,
            "stable_rid": source.stable_rid,
            "edition": source.edition,
            "section": source.section,
            "authority": source.authority,
            "applicability": source.applicability,
        }
        for source in output.sources
    ]
    part.sections.append(
        Section(
            title="[목공]",
            sentences=sentences,
            source="llm",
            route="trade",
            trade="mokgong",
            sources=source_rows,
        )
    )
    part.used_chunks.extend(dict.fromkeys(used_ids))
    return part


async def _run_assigned(request) -> Part:
    from app.agent.v3.specialists.mokgong.engine.subordinate import (
        consult_assigned_wood,
        prepare_assigned_wood,
    )

    runtime = _build_runtime()
    prepared = await prepare_assigned_wood(
        request,
        model=runtime.model,
        options=runtime.options,
    )
    output = await consult_assigned_wood(
        prepared,
        kb=runtime.kb,
        model=runtime.model,
        search=runtime.search,
        options=runtime.options,
    )
    return _public_part(output)


def _common_answer_approved(part: Part, kb: KB, question: str) -> bool:
    """Accept only current reviewed cards or exact-manifest direct extracts."""
    if part.used_cards:
        _, excluded = bm25.policy_of(question)
        for tag in part.used_cards:
            card_id = tag.removeprefix("card:").split("@", 1)[0]
            card = kb.cards.by_id.get(card_id)
            card_trade = getattr(card, "trade", None) if card is not None else None
            if (
                card is None
                or (card_trade and card_trade not in {"mokgong", "common"})
                or card.verified.status not in {"author_checked", "ok"}
                or (card.review_by is not None and card.review_by < date.today())
            ):
                return False
            refs = list(card.cites())
            if not refs or any(
                ref not in kb.ix.by_ref or kb.ix.by_ref[ref].doc.kind in excluded for ref in refs
            ):
                return False
        return True

    if not part.used_chunks:
        return False
    detected = set(topics.topics(question))
    goal = topics.main_goal(question, tuple(detected))
    try:
        return all(
            (item := kb.ix.by_ref.get(ref)) is not None
            and source_policy.extract_allowed(item, question, detected, goal)
            for ref in part.used_chunks
        )
    except FileNotFoundError:
        return False


def run(task: Task, kb: KB, run_common: Callable[[Task, KB], Part]) -> Part:
    """Use reviewed common answers first; fall back to the pinned local corpus."""
    if not task.trades or task.trades[0] != "mokgong":
        return run_common(task, kb)
    if {"price", "period"}.intersection(task.policy):
        return run_common(task, kb)

    from app.config import settings

    if task.ctx.mode != "llm" or not settings.llm_live:
        return run_common(task, kb)

    try:
        request = _request_for_task(task)
    except Exception as exc:  # noqa: BLE001
        if "assigned_question_not_wood_scope" in str(exc):
            return run_common(task, kb)
        logger.warning("목공 요청 구간 구성 실패: %s", type(exc).__name__)
        return Part(route="trade", trade="mokgong", unknown=["설명을 만들지 못했어요"])

    common = run_common(task, kb)
    if _common_answer_approved(common, kb, request.assigned_question):
        return common

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "mokgong live run must be called outside the event loop; "
            "offload the synchronous trade call with asyncio.to_thread"
        )

    try:
        return asyncio.run(_run_assigned(request))
    except Exception as exc:  # noqa: BLE001
        logger.warning("목공 하위 상담 실패: %s", type(exc).__name__)
        return Part(route="trade", trade="mokgong", unknown=["설명을 만들지 못했어요"])
