"""고정 시스템 지침과 상담 데이터를 분리해서 모델 경계에 전달."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from app.agent.v3 import check

from .schemas import (
    ConsultationState,
    ConsultInput,
    EvidenceMatch,
    GenerationDraft,
    QuestionPlan,
)

_PROMPTS = Path(__file__).parent / "prompts"


@cache
def prompt(name: str) -> str:
    return (_PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def _mask_data(value):
    if isinstance(value, str):
        return check.mask(value)
    if isinstance(value, list):
        return [_mask_data(x) for x in value]
    if isinstance(value, dict):
        return {k: _mask_data(v) for k, v in value.items()}
    return value


def messages(name: str, payload: dict) -> list[tuple[str, str]]:
    # 사용자·자료 문자열을 system 메시지에 연결하지 않는다.
    return [
        ("system", prompt(name)),
        ("user", json.dumps(_mask_data(payload), ensure_ascii=False)),
    ]


def search_plan(plan: QuestionPlan) -> QuestionPlan:
    """질의 임베딩 경로에도 개인정보를 보내지 않는다. 실제 원문은 상태 검증에 유지."""
    data = _mask_data(plan.model_dump(exclude={"fact_updates"}))
    data["fact_updates"] = []
    # 전문 요구 계획의 하위 타입과 원문 anchor를 검색 경계에서도 보존한다.
    return type(plan).model_validate(data, strict=True)


def understanding_messages(request: ConsultInput, base: QuestionPlan) -> list[tuple[str, str]]:
    return messages(
        "understand",
        {
            "question": request.question,
            "history": [m.model_dump() for m in request.history[-12:]],
            "state": request.state.model_dump(),
            "readonly_facts": [f.model_dump() for f in request.readonly_facts],
            "baseline_plan": base.model_dump(),
        },
    )


def evidence_aliases(matches: list[EvidenceMatch]) -> dict[str, str]:
    """모델 경계에서만 짧은 식별자를 사용한다. 원본 identity는 내부에 유지."""
    return {m.evidence.id: f"E{i}" for i, m in enumerate(matches, 1)}


def resolve_draft(draft: GenerationDraft, matches: list[EvidenceMatch]) -> GenerationDraft:
    by_alias = {alias: rid for rid, alias in evidence_aliases(matches).items()}
    return draft.model_copy(
        update={
            "claims": [
                claim.model_copy(
                    update={
                        "evidence_ids": [
                            by_alias.get(ref, "unrecognized_model_evidence_id")
                            for ref in claim.evidence_ids
                        ]
                    }
                )
                for claim in draft.claims
            ]
        }
    )


def _draft_data(draft: GenerationDraft | None, matches: list[EvidenceMatch]) -> dict | None:
    if draft is None:
        return None
    aliases = evidence_aliases(matches)
    data = draft.model_dump()
    for claim in data["claims"]:
        claim["evidence_ids"] = [
            aliases.get(ref, "unavailable_evidence_id") for ref in claim["evidence_ids"]
        ]
    return data


def _evidence_data(matches: list[EvidenceMatch]) -> list[dict]:
    # reviewed_claim는 검토된 주장만 전달. 검토되지 않은 원문은 우회 인용하지 않는다.
    data = []
    aliases = evidence_aliases(matches)
    for m in matches:
        item = m.evidence.model_dump()
        # 출처 해시/내부 행 키는 모델이 복사할 필요가 없다. 인용은 E번호만 허용.
        for key in ("search_text", "source_sha", "stable_rid", "doc_id", "related_refs"):
            item.pop(key, None)
        item["id"] = aliases[m.evidence.id]
        if m.evidence.source_type == "reviewed_claim":
            item["original_excerpt"] = ""
            item["parent_context"] = ""
        data.append(
            {
                "evidence": item,
                "subquestion_ids": m.subquestion_ids,
                "support": m.support,
            }
        )
    return data


def answer_messages(
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    *,
    repair: list[str] | None = None,
    prior: GenerationDraft | None = None,
) -> list[tuple[str, str]]:
    # 이 상태의 가정은 참고용이며 확정 조건으로 전달하지 않는다.
    facts = state.confirmed_facts
    result = messages(
        "answer",
        {
            "question": request.question,
            "plan": plan.model_dump(exclude={"fact_updates"}),
            "confirmed_facts": [f.model_dump() for f in facts],
            "user_constraints": state.constraints,
            "user_preferences": state.preferences,
            "assumptions_not_confirmed": state.assumptions,
            "evidence": _evidence_data(matches),
            "repair_issues": repair or [],
            "previous_draft": _draft_data(prior, matches),
        },
    )
    return result


def verification_messages(
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    *,
    safety_notices: list[str] | None = None,
) -> list[tuple[str, str]]:
    result = messages(
        "verify",
        {
            "question": request.question,
            "plan": plan.model_dump(exclude={"fact_updates"}),
            "confirmed_facts": [f.model_dump() for f in state.confirmed_facts],
            "user_constraints": state.constraints,
            "user_preferences": state.preferences,
            "evidence": _evidence_data(matches),
            "draft": _draft_data(draft, matches),
            "fixed_safety_notices": safety_notices or [],
        },
    )
    return result
