"""Single-pass R24 retrieval, generation and independent verification."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from pydantic import BaseModel

from . import (
    generation,
    question_plan,
    search_pipeline,
    state_transitions,
    stateful_requirements,
    understanding,
    validation,
)
from .schemas import (
    ConsultInput,
    ConsultOptions,
    ConsultOutput,
    EvidenceMatch,
    GenerationDraft,
    ModelPort,
    QuestionPlan,
    SearchPort,
    Trace,
    VerificationReport,
)


@dataclass
class _Run:
    options: ConsultOptions
    trace: Trace
    model: ModelPort
    searcher: SearchPort
    kb: object
    mode: str = "hybrid"
    search_left: int = field(init=False)

    def __post_init__(self) -> None:
        self.search_left = self.options.max_search_calls

    async def call(self, schema: type[BaseModel], messages: list[tuple[str, str]]):
        if self.trace.model_calls >= self.options.max_model_calls:
            self.trace.api_failed = True
            self.trace.errors.append("model:budget_exhausted")
            return None
        self.trace.model_calls += 1
        try:
            return await self.model.structured(schema, messages)
        except Exception as exc:  # noqa: BLE001
            self.trace.api_failed = True
            self.trace.errors.append(f"model:{type(exc).__name__}")
            return None

    async def search(self, plan: QuestionPlan) -> tuple[list[EvidenceMatch], set[str]]:
        if self.search_left <= 0:
            self.trace.warnings.append("search_budget_exhausted")
            return [], {item.id for item in plan.subquestions}
        self.search_left -= 1
        self.trace.search_calls += 1
        try:
            result = await self.searcher.search(
                self.kb,
                generation.search_plan(plan),
                mode=self.mode,
                limit=self.options.evidence_limit,
            )
        except Exception as exc:  # noqa: BLE001
            self.trace.api_failed = True
            self.trace.errors.append(f"search:{type(exc).__name__}")
            return [], {item.id for item in plan.subquestions}

        self.trace.dense_used = self.trace.dense_used or result.dense_used
        self.trace.reranker_used = self.trace.reranker_used or result.reranker_used
        self.trace.warnings.extend(result.warnings[:30])
        if "query_embedding_failed_bm25_fallback" in result.warnings:
            self.trace.api_failed = True
            self.trace.errors.append("search:query_embedding_failed")
        if result.mode != self.mode:
            self.trace.warnings.append("search_mode_changed")
        matches, issues = validation.canonical_matches(
            result, self.kb, plan, self.options.evidence_limit
        )
        self.trace.validation_issues.extend(issues)
        supported = {sub_id for match in matches for sub_id in match.subquestion_ids}
        requested = {item.id for item in plan.subquestions}
        missing = (requested - supported) | (set(result.unresolved_subquestions) & requested)
        return matches, missing


def _final_missing(requested: set[str], covered: set[str], verifier_missing: set[str]) -> set[str]:
    """Keep verifier-declared partial requirements unresolved when another claim survives."""
    return (requested - covered) | (verifier_missing & requested)


def _requirement_coverage_status(requirement_id: str, missing: set[str], claims) -> str:
    if requirement_id not in missing:
        return "answered"
    if any(claim.subquestion_id == requirement_id for claim in claims):
        return "partial"
    return "no_evidence"


async def consult(
    request: ConsultInput,
    *,
    kb,
    model: ModelPort,
    search: SearchPort,
    options: ConsultOptions | None = None,
    analysis=None,
    analysis_failed: bool = False,
    pre_model_calls: int = 0,
) -> ConsultOutput:
    """Run one scoped retrieval, one answer and one independent verification."""
    started = time.monotonic()
    options = options or ConsultOptions(strategy="R24", max_model_calls=3, max_search_calls=2)
    trace = Trace(strategy="R24", path="r24_single_review")
    trace.model_calls = pre_model_calls
    run = _Run(options, trace, model, search, kb)

    scoped = stateful_requirements.prepare_request(request)
    deterministic = understanding.deterministic_plan(scoped)
    frame = question_plan.build_question_frame(request, scoped, deterministic, analysis)
    plan = question_plan.project_r15_plan(frame)
    state, transition_issues = state_transitions.apply_transition(
        request,
        scoped,
        plan,
        question_plan.project_directives(frame),
    )
    trace.requirement_analysis_fallback = frame.analysis_fallback
    trace.requirement_analysis_rejected_count = frame.analysis_rejected_count
    trace.validation_issues.extend(transition_issues)
    if analysis_failed:
        trace.warnings.append("requirement_analysis_failed_deterministic_fallback")
    elif analysis is None:
        trace.warnings.append("deterministic_requirement_analysis_fallback")

    matches = await search_pipeline.retrieve(run, plan)
    requested = {item.id for item in plan.subquestions}
    missing = set(requested)
    claims = []
    sources = []
    clarification = ""

    if matches and not any(error.startswith("search:") for error in trace.errors):
        draft = await run.call(
            GenerationDraft,
            generation.answer_messages(scoped, plan, state, matches),
        )
        if draft is not None:
            draft = generation.resolve_draft(draft, matches)
            report = await run.call(
                VerificationReport,
                generation.verification_messages(scoped, plan, state, matches, draft),
            )
            if report is not None:
                checked = validation.validate(
                    draft,
                    plan,
                    matches,
                    state,
                    scoped.question,
                    report=report,
                    require_review=True,
                )
                claims = checked.claims
                missing = set(checked.missing)
                trace.validation_issues.extend(checked.issues)
                clarification = validation.clarification(
                    draft,
                    plan,
                    missing,
                    report=report,
                    conditional=any(claim.status == "conditional" for claim in claims),
                )
                sources = validation.sources_for(claims, matches)
            else:
                trace.warnings.append("verification_unavailable")
        else:
            trace.warnings.append("generation_unavailable")
    elif not matches:
        trace.warnings.append("no_approved_evidence")

    covered = {claim.subquestion_id for claim in claims}
    missing = _final_missing(requested, covered, missing)
    state = state.model_copy(
        update={
            "active_subquestions": sorted(requested),
            "unresolved": sorted(missing),
            "relevant_evidence_ids": sorted({source.id for source in sources}),
            "pending_question": scoped.question if missing else None,
        }
    )
    trace.evidence_ids = [source.id for source in sources]
    trace.requirement_coverage = [
        {
            "requirement_id": item.id,
            "text": item.text,
            "status": _requirement_coverage_status(item.id, missing, claims),
            "evidence_ids": sorted(
                {
                    evidence_id
                    for claim in claims
                    if claim.subquestion_id == item.id
                    for evidence_id in claim.evidence_ids
                }
            ),
        }
        for item in plan.subquestions
    ]

    notices = validation.safety_notices(plan.risk_flags)
    if not claims and not trace.api_failed:
        trace.warnings.append("no_validated_claims")
    answer = "\n\n".join(claim.text for claim in claims)
    if not answer:
        answer = "승인된 근거를 확인하지 못해 답변을 확정하지 못했습니다."
    trace.warnings = list(dict.fromkeys(trace.warnings))
    trace.validation_issues = list(dict.fromkeys(trace.validation_issues))
    trace.elapsed_ms = round((time.monotonic() - started) * 1000, 2)

    return ConsultOutput(
        answer=answer,
        claims=claims,
        clarification=clarification,
        sources=sources,
        next_state=state,
        trace=trace,
        notices=notices,
        display_order=[("claim", index) for index in range(len(claims))]
        + [("notice", index) for index in range(len(notices))],
    )
