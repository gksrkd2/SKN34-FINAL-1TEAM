"""유효 상태와 근거 후보가 있는 설명만 같은 모델로 한 번 생성한다."""

import json
from dataclasses import replace
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.agent import llm, usage_diagnostics
from app.agent.v3 import check
from app.knowledge import bm25, extract, search_diagnostics

from .question import AnswerPoint, Conditions


class AnswerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_points: list[AnswerPoint] = Field(default_factory=list, max_length=8)


@cache
def _prompt() -> str:
    return Path(__file__).with_name("generation_prompt_v1.md").read_text(encoding="utf-8")


async def generate_answer(
    question: str, conditions: Conditions, candidates: list[dict], *, waiting: bool = False
) -> Conditions:
    flags, _ = bm25.policy_of(question)
    if conditions.price_requested is False:
        flags = [flag for flag in flags if flag != "price"]
    candidates = [
        candidate
        for candidate in candidates
        if candidate.get("ref")
        and candidate.get("text")
        and extract.display_of(candidate.get("source_type", "")) != "none"
    ]
    needed = (
        bool(conditions.answer_items)
        and conditions.request_scope not in {"outside", "unclear"}
        and (not conditions.requested_trades or "dobae" in conditions.requested_trades)
        and (not conditions.requested_routes or "trade" in conditions.requested_routes)
        and not conditions.price_requested
        and not flags
        and not waiting
        and not conditions.needs_clarification
        and not conditions.scope_needs_confirmation
        and not conditions.surface_needs_confirmation
        and not conditions.inspection_location
        and not conditions.duration_only
        and not conditions.definition_only
        and not conditions.inquiry_draft
        and not conditions.inspection_draft
        and not (conditions.comparison and conditions.comparison.needs_confirmation)
    )
    eligible = needed and bool(candidates)
    search_diagnostics.record_decision(
        "dobae_generation",
        {
            "requested": eligible,
            "candidate_count": len(candidates),
            "requested_count": len(conditions.answer_items),
        },
    )
    if not eligible:
        search_diagnostics.record_decision(
            "dobae_selection_summary",
            {
                "candidate_count": len(candidates),
                "requested_count": len(conditions.answer_items),
                "point_count": 0,
                "reason": "no_candidates" if not candidates else "generation_skipped",
            },
        )
        return replace(conditions, generation_skipped=not needed)
    # 과거 대화와 철회된 관찰을 다시 읽혀 현재 사실로 되살리지 않는다.
    facts = [
        observation.model_dump()
        for observation in conditions.observations
        if observation.operation == "set" and observation.value != "uncertain"
    ]
    payload = {
        "응답 목적": conditions.request_purpose,
        "요구 항목": conditions.answer_items,
        "현재 고객 사실": facts,
        "검색 조건": [condition.model_dump() for condition in conditions.search_conditions],
        "비교": conditions.comparison.model_dump() if conditions.comparison else None,
        "검색 근거 후보": candidates,
    }
    try:
        with usage_diagnostics.stage("dobae_generation"):
            parsed = await llm.structured(
                "trade",
                AnswerOutput,
                [
                    ("system", _prompt()),
                    ("user", check.mask(json.dumps(payload, ensure_ascii=False))),
                ],
            )
    except llm.LLMError as error:
        search_diagnostics.record_decision(
            "dobae_generation_failure", {"reason": usage_diagnostics.failure_reason(error)}
        )
        return replace(conditions, generation_failed=True)
    points = []
    for index, point in enumerate(parsed.answer_points):
        reason = "selected"
        if point.item not in conditions.answer_items:
            reason = "unrequested_item"
        elif not all(
            any(
                candidate["ref"] == evidence.ref
                and evidence.quote.strip()
                and evidence.quote.strip() in candidate["text"]
                for candidate in candidates
            )
            for evidence in point.evidence
        ):
            reason = "not_offered"
        else:
            points.append(point)
        search_diagnostics.record_decision(
            "dobae_selection",
            {
                "point_index": index,
                "item_index": conditions.answer_items.index(point.item)
                if point.item in conditions.answer_items
                else None,
                "reason": reason,
                "refs": [
                    e.ref
                    for e in point.evidence
                    if any(candidate["ref"] == e.ref for candidate in candidates)
                ],
            },
        )
    search_diagnostics.record_decision(
        "dobae_selection_summary",
        {
            "candidate_count": len(candidates),
            "requested_count": len(conditions.answer_items),
            "point_count": len(points),
            "reason": "model_unselected" if not parsed.answer_points else "reviewed",
        },
    )
    return replace(conditions, answer_points=tuple(points))
