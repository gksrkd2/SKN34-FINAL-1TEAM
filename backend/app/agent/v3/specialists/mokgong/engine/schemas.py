"""목공 상담의 독립 데이터 및 외부 경계 계약."""

from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HistoryMessage(StrictModel):
    role: Literal["user", "assistant"]
    text: str


class ConfirmedFact(StrictModel):
    subject: str
    key: str
    value: str
    source: Literal["user", "readonly"]
    turn: int
    quote: str


class FactUpdate(StrictModel):
    subject: str
    key: str
    value: str
    action: Literal["set", "remove", "uncertain", "conditional"]
    quote: str


class StateRequest(StrictModel):
    subject: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=500)
    status: Literal["active", "cancelled", "corrected", "completed", "inactive"]
    quote: str = Field(min_length=1, max_length=500)
    turn: int = Field(ge=1)


class ConsultationState(StrictModel):
    current_subjects: list[str] = Field(default_factory=list)
    confirmed_facts: list[ConfirmedFact] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    pending_question: str = ""
    active_subquestions: list[str] = Field(default_factory=list)
    relevant_evidence_ids: list[str] = Field(default_factory=list)
    revision: int = 0
    request_records: list[StateRequest] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class ConsultInput(StrictModel):
    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list)
    state: ConsultationState = Field(default_factory=ConsultationState)
    readonly_facts: list[ConfirmedFact] = Field(default_factory=list)
    # 상위에서 원문 위치를 검증한 비요청 관찰·조건. 현재 문의나 확정 사실 아님.
    context_conditions: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class Subquestion(StrictModel):
    id: str
    text: str
    subject: str
    intent: str
    queries: list[str]


class QuestionPlan(StrictModel):
    subjects: list[str]
    operation: str
    intents: list[str]
    subquestions: list[Subquestion]
    explicit_conditions: list[str]
    unknown_conditions: list[str]
    risk_flags: list[str]
    queries: list[str]
    requested_scope: str
    decision_impact: str
    fact_updates: list[FactUpdate]
    topic_shift: bool


class EvidenceItem(StrictModel):
    id: str
    stable_rid: str
    source_sha: str
    doc_id: str
    title: str
    edition: str = ""
    section: str = ""
    original_excerpt: str = ""
    reviewed_claim: str = ""
    source_type: Literal["original", "reviewed_claim", "background"]
    authority: str = ""
    applicability: str = ""
    exclusions: list[str] = Field(default_factory=list)
    parent_context: str = ""
    related_refs: list[str] = Field(default_factory=list)
    risk_class: str = ""
    review_status: str = ""
    search_text: str = ""


class EvidenceMatch(StrictModel):
    evidence: EvidenceItem
    subquestion_ids: list[str]
    score: float
    support: Literal["direct", "conditional", "background"]


class SearchResult(StrictModel):
    matches: list[EvidenceMatch]
    unresolved_subquestions: list[str] = Field(default_factory=list)
    mode: str
    dense_used: bool = False
    reranker_used: bool = False
    warnings: list[str] = Field(default_factory=list)


class Claim(StrictModel):
    subquestion_id: str
    text: str
    evidence_ids: list[str]
    applicability: str
    status: Literal["answered", "conditional", "needs_input", "no_evidence"]


class GenerationDraft(StrictModel):
    claims: list[Claim]
    clarification: str


class ClaimReview(StrictModel):
    claim_index: int
    supported: bool
    applicable: bool
    safe: bool
    issue: str


class VerificationReport(StrictModel):
    reviews: list[ClaimReview]
    missing_subquestion_ids: list[str]
    safety_complete: bool
    clarification_necessary: bool


class ConsultOptions(StrictModel):
    strategy: Literal[
        "B1",
        "B2",
        "B3",
        "B4",
        "B5",
        "oracle",
        "R12",
        "R13",
        "R14",
        "R15",
        "R16",
        "R17",
        "R18",
        "R19",
        "R20",
        "R21",
        "R22",
        "R23",
        "R24",
        "R25",
        "R26",
        "R27",
    ] = "B5"
    max_model_calls: int = Field(default=5, ge=1, le=5)
    max_search_calls: int = Field(default=2, ge=1, le=2)
    evidence_limit: int = Field(default=12, ge=1, le=30)
    # 직접 생성 기준선과 같은 검색에 의미 검증을 더한 구성을 분리해 비교한다.
    verification_mode: Literal["default", "direct", "always", "selective"] = "default"


class Trace(StrictModel):
    strategy: str
    path: str = ""
    review_outcome: Literal["not_run", "approved", "rejected", "invalid"] = "not_run"
    r27_generation_outcome: Literal["not_run", "review_required", "no_evidence", "invalid"] = (
        "not_run"
    )
    model_calls: int = 0
    search_calls: int = 0
    dense_used: bool = False
    reranker_used: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    validation_issues: list[str] = Field(default_factory=list)
    requirement_coverage: list[dict] = Field(default_factory=list)
    requirement_analysis_fallback: bool = False
    requirement_analysis_rejected_count: int = 0
    api_failed: bool = False
    elapsed_ms: float = 0


class ConsultOutput(StrictModel):
    answer: str
    claims: list[Claim]
    clarification: str
    sources: list[EvidenceItem]
    next_state: ConsultationState
    trace: Trace
    # 표시 전용 구조. 기술 주장과 인용은 claims/sources만 사용한다.
    notices: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    display_order: list[tuple[Literal["claim", "notice"], int]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


T = TypeVar("T", bound=BaseModel)


class ModelPort(Protocol):
    async def structured(self, schema: type[T], messages: list[tuple[str, str]]) -> T: ...


class KnowledgeIndex(Protocol):
    """독립 색인의 근거 식별 조회 경계."""

    def get(self, evidence_id: str) -> EvidenceItem | None: ...


class SearchPort(Protocol):
    async def search(
        self,
        kb: KnowledgeIndex,
        plan: QuestionPlan,
        *,
        mode: Literal["bm25", "hybrid", "rerank", "oracle"],
        limit: int,
    ) -> SearchResult: ...
