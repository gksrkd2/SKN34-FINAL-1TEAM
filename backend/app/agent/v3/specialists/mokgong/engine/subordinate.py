"""Validate assigned wood scope and project verified claims into the Part contract."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import topics
from . import generation, relation_requirements, workflow
from .schemas import (
    Claim,
    ConfirmedFact,
    ConsultInput,
    ConsultOptions,
    HistoryMessage,
)
from .state import ConsultationState, subject_families
from .stateful_requirements import R14Analysis, prepare_request
from .understanding import deterministic_plan

_WOOD_SCOPE = re.compile(
    r"목공|문짝|문틀|문선|몰딩|걸레받이|마루|장판|바닥재|도배|벽지|천장|목재|합판|석고보드|"
    r"붙박이장|싱크대|가구|수납장|타일|욕실|주방|실측|철거|목수|목공사"
)
_EXPLICIT_WOOD = re.compile(r"목공|목수|내장\s*공")
_FOLLOWUP = re.compile(r"^\s*(?:그(?:럼|거|것|걸|런|렇게)|그러면|아까|앞서|방금|네[,. ]|아니[,. ])")
_NON_WOOD_ONLY = frozenset({"asbestos", "sprinkler"})


def _has_wood_subject(question: str) -> bool:
    detected = set(topics.topics(question))
    wood_topics = detected - topics.CONTEXT_TOPICS - _NON_WOOD_ONLY
    return bool(_EXPLICIT_WOOD.search(question) or _WOOD_SCOPE.search(question) or wood_topics)


def _is_wood_scope(
    question: str,
    state: ConsultationState,
    history: list[HistoryMessage],
) -> bool:
    detected = set(topics.topics(question))
    if _has_wood_subject(question):
        return True
    if detected or not _FOLLOWUP.search(question):
        return False
    active = subject_families(state.current_subjects)
    allowed = set(topics.BY_TOPIC) - topics.CONTEXT_TOPICS - _NON_WOOD_ONLY
    if active & allowed:
        return True
    latest_user = next((item for item in reversed(history) if item.role == "user"), None)
    return bool(latest_user and _has_wood_subject(latest_user.text))


class WoodRequestSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_range(self):
        if self.end_offset <= self.start_offset or self.end_offset - self.start_offset != len(
            self.quote
        ):
            raise ValueError("invalid_assigned_request_span")
        return self


class WoodContext(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    history: list[HistoryMessage] = Field(default_factory=list)
    readonly_facts: list[ConfirmedFact] = Field(default_factory=list)
    context_conditions: list[str] = Field(default_factory=list)


class WoodAssignedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    assigned_trade: Literal["mokgong"] = "mokgong"
    root_question: str = Field(min_length=1)
    assigned_question: str = Field(default="", max_length=4000)
    request_spans: list[WoodRequestSpan] = Field(default_factory=list)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, gt=0)
    context: WoodContext = Field(default_factory=WoodContext)
    state: ConsultationState = Field(default_factory=ConsultationState)

    @model_validator(mode="after")
    def validate_assignment(self):
        spans = list(self.request_spans)
        if not spans:
            if not self.assigned_question or self.start_offset is None or self.end_offset is None:
                raise ValueError("assigned_wood_request_spans_required")
            spans = [
                WoodRequestSpan(
                    start_offset=self.start_offset,
                    end_offset=self.end_offset,
                    quote=self.assigned_question,
                )
            ]
        previous_end = -1
        for span in spans:
            if (
                span.start_offset < previous_end
                or span.end_offset > len(self.root_question)
                or self.root_question[span.start_offset : span.end_offset] != span.quote
            ):
                raise ValueError("assigned_request_span_mismatch")
            previous_end = span.end_offset
        joined = "\n".join(span.quote for span in spans)
        if len(joined) > 4000 or (self.assigned_question and self.assigned_question != joined):
            raise ValueError("assigned_wood_request_spans_invalid")
        self.request_spans = spans
        self.assigned_question = joined
        self.start_offset = spans[0].start_offset
        self.end_offset = spans[-1].end_offset
        if not _is_wood_scope(joined, self.state, self.context.history):
            raise ValueError("assigned_question_not_wood_scope")
        return self


class WoodSourceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    stable_rid: str
    source_sha: str
    doc_id: str
    title: str
    edition: str = ""
    section: str = ""
    source_type: str = ""
    authority: str = ""
    applicability: str = ""
    related_refs: list[str] = Field(default_factory=list)


class WoodSubordinateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["complete", "partial", "needs_input", "no_evidence", "failed"]
    answer: str
    claims: list[Claim] = Field(default_factory=list)
    sources: list[WoodSourceCitation] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    clarification: str = ""
    state_proposal: ConsultationState | None = None
    trace: dict[str, object] = Field(default_factory=dict)


@dataclass(frozen=True)
class PreparedWoodConsultation:
    assigned: WoodAssignedRequest
    request: ConsultInput
    request_sha256: str
    analysis: R14Analysis | None
    analysis_sha256: str
    analysis_failed: bool
    model_calls: int


def _request_fingerprint(request: WoodAssignedRequest) -> str:
    raw = json.dumps(request.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _analysis_fingerprint(analysis: R14Analysis | None) -> str:
    if analysis is None:
        return ""
    raw = json.dumps(analysis.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe(value: str) -> str:
    value = generation._mask_data(value)
    return re.sub(r"https?://\S+|www\.\S+", "", value).strip()


async def prepare_assigned_wood(
    request: WoodAssignedRequest,
    *,
    model=None,
    options: ConsultOptions | None = None,
) -> PreparedWoodConsultation:
    """Validate scope and run one optional requirement-analysis pass."""
    assigned = WoodAssignedRequest.model_validate(request, strict=True)
    consultation = ConsultInput(
        question=assigned.assigned_question,
        history=assigned.context.history,
        state=assigned.state,
        readonly_facts=assigned.context.readonly_facts,
        context_conditions=assigned.context.context_conditions,
    )
    scoped = prepare_request(consultation)
    deterministic = deterministic_plan(scoped)
    analysis = None
    analysis_failed = False
    model_calls = 0
    if model is not None and options is not None and options.max_model_calls > 0:
        model_calls = 1
        try:
            analysis = await model.structured(
                R14Analysis,
                relation_requirements.analysis_messages(consultation, scoped, deterministic),
            )
            analysis_failed = analysis is None
        except Exception:  # noqa: BLE001
            analysis_failed = True
    return PreparedWoodConsultation(
        assigned=assigned,
        request=consultation,
        request_sha256=_request_fingerprint(assigned),
        analysis=analysis,
        analysis_sha256=_analysis_fingerprint(analysis),
        analysis_failed=analysis_failed,
        model_calls=model_calls,
    )


async def consult_assigned_wood(
    prepared: PreparedWoodConsultation,
    *,
    kb,
    model,
    search,
    options: ConsultOptions | None = None,
) -> WoodSubordinateOutput:
    if (
        _request_fingerprint(prepared.assigned) != prepared.request_sha256
        or _analysis_fingerprint(prepared.analysis) != prepared.analysis_sha256
    ):
        return WoodSubordinateOutput(
            status="failed",
            answer="요청 범위 검증에 실패해 답변을 확정하지 못했습니다.",
            trace={"error": "assigned_request_changed_after_validation"},
        )
    selected = options or ConsultOptions(
        strategy="R24",
        max_model_calls=3,
        max_search_calls=2,
        evidence_limit=12,
    )
    selected = selected.model_copy(
        update={"strategy": "R24", "max_model_calls": 3, "max_search_calls": 2}
    )
    result = await workflow.consult(
        prepared.request,
        kb=kb,
        model=model,
        search=search,
        options=selected,
        analysis=prepared.analysis,
        analysis_failed=prepared.analysis_failed,
        pre_model_calls=prepared.model_calls,
    )
    return _public_output(result)


def _public_output(output) -> WoodSubordinateOutput:
    trace = output.trace
    sources_by_id = {source.id: source for source in output.sources}
    claims: list[Claim] = []
    for claim in output.claims:
        if claim.evidence_ids and all(item in sources_by_id for item in claim.evidence_ids):
            claims.append(claim.model_copy(update={"text": _safe(claim.text)}))

    used_ids = list(dict.fromkeys(item for claim in claims for item in claim.evidence_ids))
    citations = [
        WoodSourceCitation(
            id=sources_by_id[item].id,
            stable_rid=str(getattr(sources_by_id[item], "stable_rid", "") or ""),
            source_sha=str(getattr(sources_by_id[item], "source_sha", "") or ""),
            doc_id=str(getattr(sources_by_id[item], "doc_id", "") or ""),
            title=_safe(str(getattr(sources_by_id[item], "title", "") or "")),
            edition=_safe(str(getattr(sources_by_id[item], "edition", "") or "")),
            section=_safe(str(getattr(sources_by_id[item], "section", "") or "")),
            source_type=str(getattr(sources_by_id[item], "source_type", "") or ""),
            authority=str(getattr(sources_by_id[item], "authority", "") or ""),
            applicability=_safe(str(getattr(sources_by_id[item], "applicability", "") or "")),
            related_refs=list(getattr(sources_by_id[item], "related_refs", None) or []),
        )
        for item in used_ids
    ]
    citation_numbers = {source.id: index + 1 for index, source in enumerate(citations)}

    if trace.api_failed:
        status: Literal["complete", "partial", "needs_input", "no_evidence", "failed"] = "failed"
    elif not claims:
        status = "no_evidence"
    elif output.next_state.unresolved:
        status = "partial"
    else:
        status = "complete"

    lines: list[str] = []
    if status == "failed":
        lines.append("상담 처리 중 오류가 발생해 답변을 확정하지 못했습니다.")
    elif not claims:
        lines.append("승인된 근거를 확인하지 못해 답변을 확정하지 못했습니다.")
    for claim in claims:
        refs = ", ".join(str(citation_numbers[item]) for item in claim.evidence_ids)
        lines.append(f"{claim.text} [근거 {refs}]")

    partial_rows = [row for row in trace.requirement_coverage if row.get("status") == "partial"]
    if partial_rows:
        lines.append("확인된 내용 외의 나머지 요청 사항은 근거가 부족해 확정할 수 없습니다.")

    missing_rows = [
        row
        for row in trace.requirement_coverage
        if row.get("status") == "no_evidence" and row.get("text")
    ]
    for row in missing_rows:
        lines.append(
            f"요청하신 내용은 승인된 근거를 확인하지 못했습니다: {_safe(str(row['text']))}"
        )
    clarification = _safe(output.clarification)
    notices = [_safe(item) for item in output.notices if _safe(item)]

    trace_data = {
        "path": trace.path,
        "strategy": trace.strategy,
        "model_calls": trace.model_calls,
        "search_calls": trace.search_calls,
        "warnings": list(trace.warnings),
        "validation_issues": list(trace.validation_issues),
        "requirement_coverage": list(trace.requirement_coverage),
        "evidence_ids": list(trace.evidence_ids),
        "source_provenance": [
            {
                "id": source.id,
                "stable_rid": source.stable_rid,
                "source_sha": source.source_sha,
                "doc_id": source.doc_id,
            }
            for source in citations
        ],
        "errors": list(trace.errors),
        "api_failed": trace.api_failed,
        "elapsed_ms": trace.elapsed_ms,
    }
    return WoodSubordinateOutput(
        status=status,
        answer="\n\n".join(lines),
        claims=claims,
        sources=citations,
        notices=notices,
        clarification=clarification,
        state_proposal=None if status == "failed" else output.next_state,
        trace=trace_data,
    )
