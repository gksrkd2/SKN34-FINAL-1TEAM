"""v3 에이전트 입출력 모양 (agents.md 4절).

금액 · 수량 · 날짜는 에이전트가 만들지 않는다. 화면에 숫자가 필요하면 CalcBox로 계산 엔진 결과를 옮겨 담고
(`ref`로 어느 값인지 가리킨다), 답 글에는 그 숫자를 쓰지 않는다.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def _known_trade(code: str) -> str:
    from app.agent.v3.trades import BY_CODE

    if code not in BY_CODE:
        raise ValueError("등록된 공종 코드가 아닙니다")
    return code


TradeCode = Annotated[str, AfterValidator(_known_trade)]
Route = Literal[
    "guide", "trade", "quote_explanation", "schedule", "multi", "out_of_scope", "ask_back"
]
PolicyFlag = Literal[
    "price", "period", "vendor_reco", "brand_reco", "defect_judgement", "legal_case", "diy",
    "safety", "my_house",
]  # fmt: skip
GateSource = Literal["button", "waiting", "rule", "model"]
View = Literal[
    "home", "start", "standard", "standard_guest", "vendors", "vendor", "visits", "visit_request",
    "pick", "quotes", "plan", "schedule", "thread",
]  # fmt: skip
Stage = Literal["info", "standard", "vendors", "visit", "after_visit", "construction", "done"]
LineState = Literal["included", "bundled", "separate", "optional", "after_visit", "excluded"]
SectionSource = Literal["card", "extract", "llm", "template", "calc"]
Mode = Literal["free", "llm"]

TEXT_MAX = 1000  # 질문 길이 (agents.md 8절)


class TurnContext(BaseModel):
    """서버가 로그인 세션으로 정한 값. LLM 출력 · 도구 인자로 바꾸지 않는다."""

    model_config = ConfigDict(frozen=True)

    user_id: uuid.UUID
    chat_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None  # 가이드는 프로젝트 없이도 돈다
    view: View | None = None
    mode: Mode = "free"
    today: date


# ---- 코드가 먼저 읽어 넘기는 프로젝트 사실 (숫자는 모두 계산 엔진 결과 그대로) ----
class StandardLineFact(BaseModel):
    key: str
    name: str
    state: LineState
    qty: float | None = None
    unit: str = ""
    unit_price: int | None = None
    amount: int | None = None
    trade: TradeCode = "dobae"


class StandardFacts(BaseModel):
    total: int
    supply: int
    vat: int
    lines: list[StandardLineFact] = []
    days: int | None = None  # 계산 엔진 공정 일수(있을 때만)
    # 계산 기준: market = 업체 견적서 중앙값(시장 단가, 전체 도배), public = 공공 기준 단가(그 밖)
    basis: Literal["market", "public"] = "public"


class FloorQuoteFact(BaseModel):
    """바닥재 하나로 집 전체를 깔 때의 시장 단가 견적(강마루 · 장판 두께 셋). 계산 엔진 값 그대로."""

    key: str  # kang · sheet22 · sheet32 · sheet50
    name: str
    total: int  # 부가세 포함
    note: str = ""
    lines: list[StandardLineFact] = []


class PlanBlockFact(BaseModel):
    trade: TradeCode
    ko: str
    start: date
    end: date


class PlanFacts(BaseModel):
    kind: Literal["expected", "final"] = "expected"
    start: date
    end: date
    work_days: int
    blocks: list[PlanBlockFact] = []


class VisitRecommendFact(BaseModel):
    vendor: str
    day: date
    half: Literal["am", "pm"] | None = None
    basis: str  # 계산 엔진이 쓴 산식 글 (예: "1.4(월) − 20일 = 12.15(화)")


class VendorRangeFact(BaseModel):
    vendor: str
    start: date
    end: date


class VisitDraftFacts(BaseModel):
    """실측 일정 초안 재료. 기간 · 추천일은 계산 엔진이 만든다(dev-04)."""

    wish_start: date | None = None
    wish_end: date | None = None
    basis_start: date | None = None  # 공사 시작 희망일
    formula: str = ""  # 예: "공사 시작 희망일 − 28일 ~ − 14일"
    vendors: list[str] = []  # 담은 업체(화면 이름)
    ranges: list[VendorRangeFact] = []  # 업체가 답한 기간
    recommend: VisitRecommendFact | None = None
    blocked: list[str] = []  # holiday · past_date · vendor_range · slot_taken


class EstimateLineGap(BaseModel):
    key: str
    name: str
    diff: int  # 업체 단가 줄 금액 − 비교 대상 (계산 엔진)


class EstimateFacts(BaseModel):
    vendor: str
    total: int
    vs_standard: int | None = None
    lines: list[EstimateLineGap] = []
    separate: list[str] = []  # 따로 받는 줄 이름


class ProjectFacts(BaseModel):
    """에이전트에 넘기는 프로젝트 칸. 동 · 호 · 연락처는 넣지 않는다."""

    stage: Stage = "info"
    area_m2: float | None = None
    area_basis: Literal["supply", "exclusive"] | None = None
    trades: list[TradeCode] = []
    grade: Literal["economy", "basic"] | None = None
    living: Literal["living", "vacant"] | None = None
    start_wish: date | None = None
    standard: StandardFacts | None = None
    plan: PlanFacts | None = None
    visit_draft: VisitDraftFacts | None = None
    estimates: list[EstimateFacts] = []
    floor: list[FloorQuoteFact] = []  # 바닥 참고 금액(면적을 알 때)
    brief: dict[str, str] = {}  # 지금까지 모은 조건(도배 · 목공 브리프 칸)


# ---- 관문 ----
class Choice(BaseModel):
    """되묻기 · 다음 할 일 버튼. 누르면 route · trade가 같이 와서 다시 분류하지 않는다."""

    text: str
    route: Route | None = None
    trade: TradeCode | None = None
    slot: str | None = None
    value: str | None = None
    action: str | None = None  # 화면 이동: standard · plan · vendors · visits_new · start · login


class GateResult(BaseModel):
    route: Route
    trades: list[TradeCode] = []
    policy: list[PolicyFlag] = []
    confidence: float = Field(default=0.0, ge=0, le=1)
    source: GateSource = "rule"
    label: str | None = None  # 분류기 라벨(평가 · 기록용)
    candidates: list[Choice] = []  # ask_back일 때 버튼 2~3개


class Button(BaseModel):
    """화면 버튼으로 온 요청. 관문을 건너뛴다(source=button)."""

    route: Route
    trade: TradeCode | None = None
    slot: str | None = None
    value: str | None = None


# ---- 답 ----
class Sentence(BaseModel):
    text: str
    cites: list[str] = []  # K#### 조각 · card:<id>@<판>


class Section(BaseModel):
    """담당 하나가 낸 묶음. 오케스트레이터는 이것을 다시 쓰지 않고 이어 붙인다."""

    title: str = ""
    sentences: list[Sentence] = []
    caution: Sentence | None = None
    tip: Sentence | None = None
    source: SectionSource = "template"
    route: Route = "guide"
    trade: TradeCode | None = None
    sources: list[dict] = []  # 인용 조각 출처 {ref, title, kind_ko, publisher} (원문 없음)


class CalcBox(BaseModel):
    """'믿집 계산' 상자. 값은 계산 엔진 결과를 옮긴 것이고 글로 쓰지 않는다."""

    label: str
    ref: str  # 예: standard.lines.demolish · standard.total · plan.range · visit_draft.recommend
    qty: float | None = None
    unit: str = ""
    unit_price: int | None = None
    amount: int | None = None
    in_total: bool = True
    note: str = ""  # 계산 엔진이 준 산식 글(날짜 산식 등)


class DraftCard(BaseModel):
    """실측 일정 요청 초안. 보내기는 고객이 요청서 API로 한다(AI는 보내지 않는다)."""

    wish_start: date | None = None
    wish_end: date | None = None
    vendors: list[str] = []
    formula: str = ""
    recommend: VisitRecommendFact | None = None


class TableRow(BaseModel):
    cells: list[str]
    cites: list[str] = []


class CompareTable(BaseModel):
    """검증된 카드의 비교표를 옮긴 것(AI가 만든 표가 아님). 출처는 제목만."""

    cols: list[str]
    rows: list[TableRow]
    sources: list[str] = []


class UiCard(BaseModel):
    kind: Literal[
        "calc", "visit_draft", "open_calendar", "grade_preview", "faq", "choices", "next_step",
        "compare", "house",
    ]  # fmt: skip
    title: str = ""
    text: str = ""
    choices: list[Choice] = []
    calc: list[CalcBox] = []
    draft: DraftCard | None = None
    table: CompareTable | None = None


class AskSlot(BaseModel):
    trade: TradeCode
    slot: str
    question: str
    options: list[str]


class Trace(BaseModel):
    """화면에 안 보이는 평가 · 기록용 흔적."""

    route: Route = "guide"
    source: GateSource = "rule"
    confidence: float = 0.0
    trades: list[TradeCode] = []
    policy: list[PolicyFlag] = []
    mode: Mode = "free"
    cards: list[str] = []  # id@판
    chunks: list[str] = []
    prompts: list[str] = []
    card_set: str = ""
    parts: list[str] = []  # 오케스트레이터가 나눈 조각 담당
    failed_parts: int = 0
    dropped: list[str] = []  # 출력 검사가 뺀 이유(문장 원문 없음)


class AgentAnswer(BaseModel):
    lead: str = ""  # 결론 한 줄(굵게, 담당이 만든 첫 문장을 올림 · house.shape)
    sections: list[Section] = []
    calc: list[CalcBox] = []
    cards: list[UiCard] = []
    ask: AskSlot | None = None
    unknown: list[str] = []
    suggest: list[str] = []
    failed: bool = False
    vendor: list[str] = []  # 업체에 이렇게 요청해 보세요(정해 둔 부탁 2줄 · house.shape)
    trace: Trace = Trace()

    def plain(self) -> str:
        """대화 표에 남길 글: 묶음 제목 · 문장만 잇는다(카드 · 상자는 뺀다)."""
        out: list[str] = [self.lead] if self.lead else []
        for s in self.sections:
            if s.title:
                out.append(s.title)
            out.extend(x.text for x in s.sentences)
            if s.caution:
                out.append(s.caution.text)
        out.extend(self.unknown)
        out.extend(f"업체에: {v}" for v in self.vendor)
        return "\n".join(x for x in out if x)


class OrderPair(BaseModel):
    """이번 세부 작업에 적용되는 일반 순서 쌍과 현재 원문 근거."""

    model_config = ConfigDict(extra="forbid")
    before: TradeCode
    after: TradeCode
    quote: str


class RequestRouting(BaseModel):
    """공통 의미 확인의 내부 계약. 등록 공종과 원문 근거를 서버에서 검증한다."""

    model_config = ConfigDict(extra="forbid")
    scope: Literal["construction", "outside", "unclear"]
    requested_trades: list[TradeCode] = []
    routes: list[Literal["guide", "trade", "quote_explanation", "schedule"]] = []
    calc_requested_trades: list[TradeCode] = []
    price_requested: bool | None = None
    order_requested: bool | None = None
    order_pairs: list[OrderPair] = []
    quote: str
    confidence: float = Field(ge=0, le=1)
