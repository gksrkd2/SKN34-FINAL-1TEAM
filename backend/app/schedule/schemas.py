import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.project.schemas import ProjectCheckOut, ProjectListItem
from app.quote.schemas import BudgetOut, QuoteBriefOut, QuoteFileOut
from app.schedule.models import (
    CREW_MAX,
    EXTRA_AMOUNT_MAX,
    EXTRA_PHOTOS_MAX,
    PROGRESS_PHOTOS_MAX,
    WISH_MAX,
)
from app.vendor.schemas import ContactOut
from app.visit.schemas import (
    CompareOut,
    StateTagOut,
    VendorNextOut,
    VendorVisitDetailOut,
    VisitNextOut,
    VisitStatus,
)

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
# 공사 날짜 상태: 아직 안 냄 · 냄(수락 기다림) · 다른 날짜 요청 열림 · 수락함 · 다시 고름
# 수락한 뒤 날짜 바꾸기: 고객이 바꾸기 요청(change_requested) · 새 날짜 수락 기다림(change_proposed)
DatesState = Literal[
    "waiting", "proposed", "requested", "scheduled", "change_requested", "change_proposed", "closed"
]
# 공정표 칸: 확정(수락한 날짜) · 수락 전(낸 날짜) · 예상(날짜 없는 공정 · 건조 · 청소)
BlockState = Literal["confirmed", "pending", "expected"]


class PlanBlockOut(BaseModel):
    trade: str | None
    kind: str
    label: str
    start: date
    end: date
    days: int
    crew: int | None
    man_day: Decimal | None
    state: BlockState = "expected"
    deal_id: uuid.UUID | None = None
    vendor_name: str | None = None


class PlanDayOut(BaseModel):
    day: date
    trade: str | None
    kind: str
    names: list[str]
    holiday: str | None
    state: BlockState = "expected"


class PlanOut(BaseModel):
    project_id: uuid.UUID
    kind: str
    version: int
    project_rev: int
    start: date
    end: date
    work_days: int
    weekend_work: bool
    computed_at: datetime
    blocks: list[PlanBlockOut]
    days: list[PlanDayOut]
    changes: list["PlanChangeOut"] = Field(
        default=[], description="확정 공정표: 수락 기다리는 새 날짜마다 바꾸면 어떻게 되는지"
    )
    extras: list["TradeExtrasOut"] = Field(
        default=[], description="확정 공정표: 공정마다 업체가 알린 추가 금액 (확정 금액과 따로)"
    )
    deals: list["DealOut"] = Field(
        default=[], description="확정 공정표: 공정마다 공사 상태 · 끝낸 날 · 연락처 기한 · 남은 일"
    )


class PlanRedo(BaseModel):
    """날짜 바꿔 보기: 시작일 · 주말에도 공사"""

    start: date
    weekend_work: bool = False


class ConfirmIn(BaseModel):
    seen_ver: int = Field(ge=1, description="비교 화면을 연 때의 본 버전 (seen_ver 그대로)")


class ProgressOut(BaseModel):
    """공사 진행 기록 한 번 (사진: GET /projects/{id}/deals/{did}/photos/{file_id})"""

    id: uuid.UUID
    day: date
    note: str | None
    photos: list[uuid.UUID]
    at: datetime


class ProgressIn(BaseModel):
    """업체가 공사하는 동안 진행 사진 올리기 (POST /files kind=work_photo). 금액 · 날짜는 바꾸지 않는다."""

    note: Annotated[
        str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ] = Field(default=None, description="한 줄 (예: 거실 초배 끝, 내일 정배)")
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=PROGRESS_PHOTOS_MAX)
    client_key: uuid.UUID | None = Field(
        default=None, description="같은 기록 두 번 막는 키 (같은 키면 200 그대로)"
    )

    @model_validator(mode="after")
    def _distinct(self):
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("같은 사진을 두 번 붙였어요.")
        return self


class DealOut(BaseModel):
    """업체 확정 한 건 (고객 쪽)"""

    id: uuid.UUID
    trade: str
    status: str
    vendor_id: uuid.UUID | None
    vendor_name: str
    owner_name: str | None = Field(description="업체 대표 이름 (연락처가 보일 때만)")
    visit_id: uuid.UUID
    quote: QuoteBriefOut = Field(description="확정한 견적서 버전 (바꾸지 않는다)")
    confirmed_at: datetime
    dates_due_at: datetime = Field(description="업체가 공사 날짜를 낼 기한")
    overdue: bool = Field(
        description="기한 지남: 날짜를 아직 안 냈거나 다른 날짜 요청에 답하지 않음 (상태가 아님)"
    )
    start_date: date | None
    end_date: date | None
    work_done_on: date | None = Field(description="업체가 마지막으로 '공사 끝냈어요'를 올린 날")
    contact_until: date | None = Field(
        description="서로 연락처가 보이는 마지막 날 (끝냈다고 올린 날 + 1년)"
    )
    fixing_note: str | None = Field(description="남은 일 (고객이 적은 글, 남은 일 상태일 때)")
    # ---- v3 (C35 · C38 · C39, 1단계에서 채움) ----
    work_days: list[date] = Field(default=[], description="수락한 공사 날 (하나씩)")
    done_note: str | None = Field(default=None, description="업체 '남길 말' (V13)")
    done_posted_at: datetime | None = Field(default=None, description="'공사 끝냈어요'를 올린 때")
    auto_done_at: datetime | None = Field(
        default=None, description="고객이 확인하지 않으면 자동으로 끝나는 때 (올린 때 + 7일, D24)"
    )
    done_remind_at: datetime | None = Field(
        default=None, description="자동으로 끝나기 전에 한 번 알리는 때 (올린 때 + 4일, D24 · C38)"
    )
    review_open: bool = Field(default=False, description="리뷰를 쓸 수 있음 (끝남 + 아직 안 씀)")
    review_id: uuid.UUID | None = Field(default=None, description="쓴 리뷰")
    thread_id: uuid.UUID | None = Field(default=None, description="이 업체와의 채팅")
    done_photos: list[uuid.UUID] = Field(
        default=[],
        description="'공사 끝냈어요' 사진 (GET /projects/{id}/deals/{did}/photos/{file_id}, C38)",
    )
    progress: list[ProgressOut] = Field(default=[], description="공사 진행 기록 (새것부터)")
    grand_total: int | None = Field(
        default=None,
        description="공사 금액: 확정 금액 + 승인한 추가 금액 (부가세 포함, 계산 엔진, C37 · C38)",
    )


class ConfirmOut(BaseModel):
    deal: DealOut
    closed: list[uuid.UUID] = Field(description="같은 공정에서 닫힌 다른 요청")
    quote_expired: bool = Field(
        description="확정한 견적서의 유효기간이 지났는지 (막지 않고 알린다)"
    )


class CompareDealOut(CompareOut):
    deal: DealOut | None = Field(description="그 공정의 업체 확정 (없으면 비어 있다)")


class InboxRowOut(BaseModel):
    """업체 작업함 한 줄 (V03 · D04). 고객 이름 · 휴대폰 · 주소 · 아파트 · 동호수 칸은 없다(B3: 집은
    구 · 동까지만). 공사 탭은 확정 정보가 더 들어 있다."""

    id: uuid.UUID
    received_at: datetime
    code: str = Field(description="요청 번호")
    trade: str
    grade: str | None = Field(description="도배 유형 (economy · basic)")
    region: str
    area_name: str
    pyeong: Decimal | None = Field(description="표준견적서에 저장한 평 (공급 기준)")
    status: str
    new: bool = Field(description="아직 열어 보지 않은 새 요청")
    share_contact: bool = Field(description="고객이 연락처를 보냈는지 (연락처는 요청 자세히에서만)")
    closed_at: datetime | None
    decline_code: str | None
    close_reason: str | None
    waiting_days: int | None = Field(description="견적서를 보낸 뒤 기다린 날 (서울 날짜)")
    area_label: str | None = Field(
        default=None, description="노원구 상계동 · 공급 69.4㎡ (calc.visit_view.area_label)"
    )
    home: str | None = Field(default=None, description="아파트 · 도배 전체 · 빈 집")
    wish_start: date | None = None
    wish_end: date | None = None
    work_wish_on: date | None = Field(default=None, description="공사 시작 희망일 (L04)")
    estimate_total: int | None = None
    budget_won: int | None = Field(default=None, description="고객 예산 (D03 B)")
    state: StateTagOut | None = Field(default=None, description="상태 아이콘 + 글자 (N4 C)")
    next: VendorNextOut | None = Field(default=None, description="다음 할 일 · 기한")
    attempt: int | None = None
    deal_id: uuid.UUID | None = None
    deal_status: str | None = None
    confirmed_at: datetime | None = None
    dates_due_at: datetime | None = None
    overdue: bool = False
    start_date: date | None = None
    end_date: date | None = None
    dates_state: DatesState | None = None
    proposed_start: date | None = Field(default=None, description="수락 기다리는 날짜")
    proposed_end: date | None = None
    proposed_days: int | None = Field(default=None, description="날짜를 낸 뒤 지난 날 (공사 탭)")
    wish_dates: list[date] = Field(default=[], description="다른 날짜 요청: 고객이 고른 시작일")
    request_due_at: datetime | None = Field(default=None, description="다른 날짜 요청에 답할 기한")
    extras_pending: int = Field(default=0, description="고객 확인을 기다리는 추가 금액 수")
    work_done_on: date | None = None
    contact_until: date | None = Field(default=None, description="고객 연락처가 보이는 마지막 날")
    fixing_note: str | None = Field(default=None, description="고객이 알린 남은 일")
    # ---- v3 공사 탭 카드 (V03 덧붙인 그림 · D25 A) ----
    work_days: list[date] = Field(default=[], description="수락한 공사 날 (하나씩)")
    deal_total: int | None = Field(
        default=None, description="확정 금액 (확정한 견적서, 부가세 포함)"
    )


class InboxPageOut(BaseModel):
    items: list[InboxRowOut]
    next_before: datetime | None


# ---- 공사 날짜 ----


class ProposalOut(BaseModel):
    """업체가 낸 공사 날짜"""

    id: uuid.UUID
    start: date
    end: date
    workdays: int = Field(description="낸 날짜 안의 일하는 날 (믿집 계산)")
    crew: int
    method: Literal["app", "call"]
    call_on: date | None = Field(description="통화로 정했으면 통화한 날")
    kind: str
    reason: str | None
    status: str
    request_id: uuid.UUID | None = Field(description="답한 다른 날짜 요청")
    changed: bool = Field(description="앞서 낸 날짜를 바꿔 다시 냈는지 ('날짜가 바뀌었어요')")
    created_at: datetime
    decided_at: datetime | None
    days: list[date] = Field(default=[], description="v3: 업체가 하나씩 고른 공사 날 (V11)")


class DateRequestOut(BaseModel):
    id: uuid.UUID
    wish_dates: list[date] = Field(description="시작해도 되는 날")
    reason: str | None
    due_at: datetime = Field(description="업체가 새 날짜를 낼 기한 (요청 다음 날 18:00)")
    overdue: bool
    status: str
    created_at: datetime


class OtherTradeOut(BaseModel):
    """이 집 다른 공정의 확정 날짜 (겹침 확인용)"""

    trade: str
    vendor_name: str
    start: date
    end: date


class StartOptionOut(BaseModel):
    start: date
    end: date = Field(description="같은 일하는 날 수로 끝나는 날 (믿집 계산)")


class StepNeedOut(BaseModel):
    name: str
    half_days: int


class NeedOut(BaseModel):
    """하루 인원으로 센 필요한 기간: 품 ÷ 인원을 반나절로 올리고 준비 · 마감을 더해 하루로 올림"""

    man_day: Decimal
    crew: int
    days: int
    steps: list[StepNeedOut]


class FitOut(BaseModel):
    """날짜가 다른 공정과 겹치는지 · 겹치지 않는 자리"""

    conflicts: list[OtherTradeOut] = Field(description="겹치는 다른 공정 (있으면 수락할 수 없다)")
    start_from: date | None = Field(description="앞 공정이 끝난 다음 일하는 날")
    end_by: date | None = Field(description="뒤 공정 시작 전 마지막 일하는 날")


class TradeDatesOut(BaseModel):
    """한 공정의 공사 날짜 (고객 쪽)"""

    deal: DealOut
    dates_state: DatesState
    proposal: ProposalOut | None = Field(description="수락 기다리는 날짜")
    request: DateRequestOut | None = Field(description="열린 다른 날짜 요청")
    requests_left: int = Field(description="다른 날짜 요청 남은 수 (2번까지)")
    fit: FitOut | None = Field(description="수락 기다리는 날짜가 다른 공정과 맞는지")
    proposal_days: list[date] = Field(
        default=[], description="수락 기다리는 날짜의 일하는 날 (믿집 계산, 한 번에 보기 막대)"
    )
    fit_pending: FitOut | None = Field(
        default=None,
        description="다른 공정이 낸(수락 전) 날짜까지 같이 볼 때 겹침 (한 번에 수락 전 확인)",
    )
    start_options: list[StartOptionOut] = Field(
        description="다른 날짜 요청 후보: 겹치지 않는 첫날부터, 같은 기간으로 끝나는 날"
    )
    extras: "TradeExtrasOut"


class HolidayOut(BaseModel):
    day: date
    name: str


class ScheduleOut(BaseModel):
    project_id: uuid.UUID
    weekend_work: bool = Field(description="주말에도 공사 (아니면 토 · 일은 쉬는 날)")
    holidays: list[HolidayOut] = Field(description="오늘부터 180일 안의 공휴일")
    final_version: int = Field(
        description="확정 공정표 최신 버전 (없으면 0). 수락할 때 그대로 보낸다"
    )
    trades: list[TradeDatesOut] = Field(description="목공 → 도배 순, 확정한 공정만")
    request_due_preview: datetime | None = Field(
        default=None,
        description="지금 다른 날짜를 요청하면 업체가 새 날짜를 올릴 기한 (요청 + 48시간, 계산 엔진, C52)",
    )


class JobOut(BaseModel):
    """업체 공사 날짜 내기 화면"""

    deal_id: uuid.UUID
    trade: str
    status: str
    confirmed_at: datetime
    dates_due_at: datetime
    overdue: bool
    start_date: date | None = Field(description="수락한 공사 날짜")
    end_date: date | None
    visit: VendorVisitDetailOut = Field(
        description="집 · 요청 (고객 이름 · 연락처 · 주소는 없다, 채팅으로, B3)"
    )
    quote: QuoteBriefOut = Field(description="확정한 견적서 버전")
    plan_version: int = Field(description="지금 예상 공정표 버전")
    plan_start: date | None = Field(description="예상 공정표의 이 공정 시작일")
    plan_end: date | None
    need: NeedOut = Field(description="믿집 가정 인원으로 센 필요한 기간")
    others: list[OtherTradeOut]
    weekend_work: bool
    holidays: list[HolidayOut]
    dates_state: DatesState
    proposal: ProposalOut | None
    request: DateRequestOut | None
    requests_left: int
    request_options: list[StartOptionOut] = Field(
        description="수락한 날짜 바꾸기 요청: 고객이 고른 시작일마다 같은 기간으로 끝나는 날"
    )
    extras: "TradeExtrasOut"
    accepted_crew: int | None = Field(description="수락한 날짜의 하루 작업 인원")
    work_done_on: date | None
    contact_until: date | None
    fixing_note: str | None
    can_finish: bool = Field(
        description="'공사 끝냈어요'를 누를 수 있는지 (마지막 공사일부터, 공사 중 · 남은 일일 때)"
    )
    checks: list[ProjectCheckOut] = Field(
        default=[], description="고객이 켠 공사 전 준비 체크 (업체는 보기만)"
    )
    # ---- v3 (V11 · V13 · V23, 1단계에서 채움) ----
    work_days: list[date] = Field(default=[], description="수락한 공사 날 (하나씩)")
    done_note: str | None = None
    done_posted_at: datetime | None = None
    auto_done_at: datetime | None = Field(default=None, description="자동으로 끝나는 때 (D24)")
    done_photos: list[uuid.UUID] = Field(default=[], description="공사 끝 사진")
    progress: list[ProgressOut] = Field(default=[], description="공사 진행 기록 (새것부터)")
    thread_id: uuid.UUID | None = Field(default=None, description="이 고객과의 채팅")
    # ---- v3 공사 화면 (B3) ----
    grand_total: int | None = Field(
        default=None,
        description="공사 금액: 확정 금액 + 승인한 추가 금액 (부가세 포함, 계산 엔진)",
    )
    day_no: int | None = Field(
        default=None,
        description="오늘이 공사 몇째 날인지 (1부터, 공사 날 목록 기준). 오늘이 공사 날이 아니면 비어 있다",
    )


class AcceptIn(BaseModel):
    seen_version: int = Field(
        ge=0, description="화면이 본 확정 공정표 버전 (없으면 0). 그사이 바뀌었으면 409"
    )


class DatesIn(BaseModel):
    """업체가 공사 날짜 내기 (수락 전에는 다시 낼 수 있다). v3는 날을 하나씩(days) 낸다(V11)."""

    start: date | None = Field(default=None, description="옛 길: 시작일 (days가 없으면 필수)")
    end: date | None = Field(default=None, description="옛 길: 끝나는 날 (days가 없으면 필수)")
    days: list[date] | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="v3: 공사 날 목록 (날 수 = 견적서 공사 기간 · 공휴일 · 겹침은 계산 엔진, 422)",
    )
    crew: int = Field(ge=1, le=CREW_MAX, description="하루 작업 인원")
    method: Literal["app", "call"] = Field(
        default="app", description="믿집에서 내기 · 고객과 통화로 정함"
    )
    kind: Literal["initial", "change"] = Field(
        default="initial",
        description="처음 내기 · 다시 내기(initial) 또는 수락한 날짜 바꾸기(change)",
    )
    call_on: date | None = Field(default=None, description="통화로 정했으면 통화한 날 (필수)")
    reason: Reason | None = Field(
        default=None, description="수락한 날짜를 바꿀 때 이유 (고객 요청에 답할 때는 없어도 된다)"
    )
    request_id: uuid.UUID | None = Field(
        default=None, description="화면이 본 열린 요청 (그사이 바뀌었으면 409)"
    )

    @model_validator(mode="after")
    def _when(self) -> "DatesIn":
        if self.days is None and (self.start is None or self.end is None):
            raise ValueError("공사 날짜를 골라 주세요.")
        if self.days is not None and len(set(self.days)) != len(self.days):
            raise ValueError("같은 날을 두 번 골랐어요.")
        return self


class PreviewOut(BaseModel):
    """낼 날짜 미리 계산: 일하는 날 · 필요한 기간 · 겹침"""

    workdays: int
    need: NeedOut
    short: bool = Field(description="일하는 날이 필요한 기간보다 적음 (막지 않고 알린다)")
    fit: FitOut


class DateRequestIn(BaseModel):
    """고객의 다른 날짜 요청 (2번까지)"""

    wish_dates: list[date] = Field(min_length=1, max_length=WISH_MAX)
    reason: Reason | None = None

    @model_validator(mode="after")
    def _distinct(self):
        if len(set(self.wish_dates)) != len(self.wish_dates):
            raise ValueError("같은 날을 두 번 골랐어요.")
        return self


class PlanChangeOut(BaseModel):
    """수락한 날짜를 바꾸는 새 날짜: 지금 → 새 날짜, 바꾸면 건조 · 청소도 같이 밀린 공정표"""

    trade: str
    deal_id: uuid.UUID
    vendor_name: str
    current_start: date
    current_end: date
    proposal: ProposalOut
    fit: FitOut
    start: date
    end: date
    work_days: int
    blocks: list[PlanBlockOut]
    days: list[PlanDayOut]


# ---- 공사 중 추가 금액 ----


class ExtraIn(BaseModel):
    """업체가 추가 금액 알리기. 한 번 올리면 고치지 않는다(잘못 올렸으면 새로 올린다)."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] = (
        Field(description="한 일")
    )
    reason: Reason = Field(description="이유 (고객에게 보여요)")
    entered_amount: int = Field(ge=0, le=EXTRA_AMOUNT_MAX, description="업체가 적은 금액 (원)")
    vat_mode: Literal["included", "excluded", "exempt"] = Field(
        default="excluded", description="부가세 빼고 적은 금액이 기본 (면세 업체는 면세만)"
    )
    client_key: uuid.UUID | None = Field(
        default=None, description="v3: 같은 줄 두 번 막는 키 (같은 키면 200 같은 줄)"
    )
    replaces: uuid.UUID | None = Field(
        default=None, description="v3: 고칠 앞 판 id (새 판이 되고 앞 판은 superseded, D23)"
    )
    file_ids: list[uuid.UUID] = Field(
        default=[],
        max_length=EXTRA_PHOTOS_MAX,
        description="공사 사진 (POST /files kind=work_photo)",
    )

    @model_validator(mode="after")
    def _distinct(self):
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("같은 사진을 두 번 붙였어요.")
        return self


class AckIn(BaseModel):
    """옛 길(/ack). v3 화면은 AnswerIn(/answer)을 쓴다."""

    ack: Literal["ok", "talk"] = Field(description="확인했어요 · 업체와 이야기할게요")


class AnswerIn(BaseModel):
    """v3 추가 금액 답 (C37, D23): 승인 · 거절 · 채팅으로 묻기. 최신 판에만."""

    answer: Literal["approve", "reject", "ask"]


class MoneyOut(BaseModel):
    supply: int
    vat: int
    total: int = Field(description="부가세 포함")


class ExtraPhotoOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    content_type: str
    size: int


class ExtraOut(BaseModel):
    id: uuid.UUID
    title: str
    reason: str
    vat_mode: str
    entered_amount: int
    supply: int
    vat: int
    total: int = Field(description="고객에게 보이는 금액 (부가세 포함, 믿집 계산)")
    ack: Literal["pending", "ok", "talk"] = Field(
        description="옛 화면 값: 확인 기다림 · 확인했어요 · 업체와 이야기 중"
    )
    acked_at: datetime | None
    created_at: datetime
    photos: list[ExtraPhotoOut]
    # ---- v3 (D23) ----
    answer: Literal["pending", "approved", "rejected", "asked"] = Field(
        default="pending", description="v3 답: 기다림 · 승인 · 거절 · 채팅으로 물음"
    )
    group_id: uuid.UUID | None = Field(default=None, description="판 묶음 (첫 판 id)")
    version: int = Field(default=1, description="판 번호")
    superseded: bool = Field(default=False, description="새 판이 나와 지난 판")
    after_total: int | None = Field(
        default=None,
        description="승인하면 공사 금액 (공사 금액 + 이 금액, 계산 엔진, C37). 답을 기다리거나 "
        "물어본 최신 판만",
    )


class TradeExtrasOut(BaseModel):
    """한 공정의 추가 금액. 합계는 계산 엔진이 더한다."""

    trade: str
    deal_id: uuid.UUID
    vendor_name: str
    items: list[ExtraOut] = Field(description="올린 순")
    ok: MoneyOut = Field(description="고객이 확인한 것")
    pending: MoneyOut = Field(description="확인을 기다리는 것")
    talk: MoneyOut = Field(description="업체와 이야기 중인 것")
    deal_total: int | None = Field(
        default=None, description="확정 금액 (확정한 견적서, 부가세 포함)"
    )
    grand_total: int | None = Field(
        default=None, description="공사 금액: 확정 금액 + 승인한 추가 금액 (부가세 포함)"
    )


class ExtraPreviewOut(MoneyOut):
    """추가 금액 보내기 전 미리 보기 (계산 엔진, B3): 간이 업체는 부가세 0, 면세 업체는 면세만."""

    tax_kind: Literal["general", "simplified", "exempt"] = Field(
        description="업체 과세 유형 (일반 · 간이 · 면세)"
    )
    grand_total: int | None = Field(description="지금 공사 금액 (확정 금액 + 승인한 추가 금액)")
    after_total: int | None = Field(description="이 금액을 고객이 승인하면 공사 금액")


PlanOut.model_rebuild()
TradeDatesOut.model_rebuild()
JobOut.model_rebuild()


class DoneIn(BaseModel):
    """v3 '공사 끝냈어요' (V13): 끝낸 날 · 남길 말 · 사진(POST /files kind=done_photo)"""

    done_on: date | None = Field(default=None, description="비우면 오늘")
    note: Reason | None = Field(default=None, description="남길 말 (고객에게 보여요)")
    photo_file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)


class CheckIn(BaseModel):
    """고객이 공사 끝남 확인: 끝났어요(done) 또는 남은 일이 있어요(fixing, 남은 일 필수)"""

    result: Literal["done", "fixing"]
    note: Reason | None = Field(default=None, description="남은 일 (fixing일 때 필수)")


# ---- 내 공사 한눈에 · 목록 · 서류 ----


class StepOut(BaseModel):
    key: Literal["house", "standard", "pick", "visit", "compare", "dates", "work", "done"]
    label: str
    state: Literal["done", "now", "todo"]
    on: date | None = Field(description="끝난 날 · 지금 단계가 시작된 날 (서울)")
    count: int | None = Field(description="업체: 요청한 곳 · 실측: 받은 견적서 수")


class TodoOut(BaseModel):
    """지금 할 일 한 줄과 버튼 (판 문구)"""

    code: str
    trade: str | None
    text: str
    action: str = Field(description="버튼 글자")
    link: str = Field(description="버튼이 가는 화면")
    days: list[date] = Field(
        default=[],
        description="할 일 아래에 보일 날 (C43): 공사 날짜 확인 · 바꾸기는 업체가 낸 날, 공사 전 · "
        "공사 중은 수락한 공사 날, 다른 날짜 요청은 고른 날",
    )


class NextOut(BaseModel):
    kind: Literal["dates_due", "request_due", "start", "end"] = Field(
        description="업체가 날짜를 낼 기한 · 다른 날짜 요청 답 기한 · 공사 시작 · 공사 끝"
    )
    trade: str
    day: date
    at: datetime | None = Field(description="기한이면 그 시각")


class TradeProgressOut(BaseModel):
    trade: str
    vendor_name: str | None = Field(description="확정한 업체")
    deal_id: uuid.UUID | None
    deal_status: str | None
    phase: Literal["estimate", "progress", "work", "done"]
    current: int = Field(description="지금 단계 번호, 1부터 (1~8, 다 마치면 8)")
    steps: list[StepOut]
    todo: TodoOut
    overdue: bool
    start_date: date | None = Field(description="수락한 공사 날짜")
    end_date: date | None
    proposed_start: date | None = Field(description="수락 기다리는 날짜")
    proposed_end: date | None
    next: NextOut | None


class TradeMoneyOut(BaseModel):
    trade: str
    total: int = Field(description="부가세 포함")
    source: Literal["deal", "standard"] = Field(description="확정 견적서 · 표준견적서")
    standard: int | None = Field(
        default=None,
        description="그 공정 표준견적서(부가세 포함, 화면 표준견적서와 같은 값). 확정해도 그대로 둔다",
    )


class MoneySumOut(BaseModel):
    """낼 금액: 확정한 공정은 확정 견적서, 아니면 표준견적서 (계산 엔진이 더함, 추가 금액은 빼고)"""

    total: int
    by_trade: list[TradeMoneyOut]
    all_confirmed: bool
    standard_total: int | None = Field(
        default=None,
        description="공정별 표준견적서 합계(계산 엔진이 더함). 전체 탭 · 공정 탭 표준견적서 금액",
    )
    budget: BudgetOut | None = Field(description="넣은 예산과 견줌 (예산을 안 넣었으면 비어 있다)")


class PeriodOut(BaseModel):
    kind: Literal["expected", "final"]
    start: date
    end: date
    work_days: int


class VendorContactOut(BaseModel):
    trade: str
    vendor_name: str
    contact: ContactOut
    contact_until: date | None = Field(description="연락처가 보이는 마지막 날 (공사 끝낸 뒤)")


class OverviewOut(BaseModel):
    """한 공사 화면 (WProjectB)"""

    project_id: uuid.UUID
    code: str
    region: str
    sgg: str
    pyeong: Decimal | None
    phase: Literal["estimate", "progress", "work", "done"]
    todo: TodoOut | None = Field(description="맨 위 지금 할 일 (공정 중 가장 먼저 할 것)")
    next: NextOut | None = Field(description="가장 가까운 다음 날짜")
    trades: list[TradeProgressOut] = Field(description="목공 → 도배 순")
    money: MoneySumOut
    period: PeriodOut
    contacts: list[VendorContactOut]
    checks: list[ProjectCheckOut]
    # ---- v3 요약 탭 (C43, 1단계에서 채움) ----
    after_steps: list["AfterStepOut"] = Field(default=[], description="실측 뒤 작은 단계 5칸")
    vendors: list["VendorStepOut"] = Field(default=[], description="업체별 요약 + 기한")
    flow: list["FlowLineOut"] = Field(
        default=[],
        description="재재 '전체' 탭: 지난 일(날짜순) + 공정끼리 넘겨주는 말 + 지금 말(맨 뒤)",
    )


class FlowLineOut(BaseModel):
    """전체 흐름 한 줄 (판 문구). 날짜가 없으면 '지금' 말이다"""

    kind: str
    trade: str | None = Field(description="이 말이 가리키는 공정 (넘겨주는 말은 뒤 공정)")
    prev: str | None = Field(default=None, description="넘겨주는 말 · 순서 말의 앞 공정")
    on: date | None
    text: str
    check: str | None = Field(
        default=None,
        description="재재 날짜 체크(12/1): ok · overlap · visit_overlap · order · holiday",
    )
    who: str | None = Field(
        default=None, description="이 말을 만든 업체 이름(업체 대화 열기 단추, 12/1). 없으면 None"
    )


class VendorStepOut(BaseModel):
    """v3 업체별 요약 한 줄 (C42 · C43): 날짜 고를 차례 · 답 기다림 + 기한"""

    visit_id: uuid.UUID
    vendor_id: uuid.UUID | None
    vendor_name: str
    trade: str
    status: VisitStatus
    next: VisitNextOut
    total: int | None = Field(
        default=None, description="받은 실측 견적서 금액 (확정이면 확정 금액, 부가세 포함, C43)"
    )


class AfterStepOut(BaseModel):
    """v3 실측 뒤 작은 단계 5칸 (C43): 견적서 비교 · 업체 확정 · 공사 날짜 · 공사 · 끝 확인"""

    key: Literal["quote", "confirm", "dates", "work", "check"]
    label: str
    state: Literal["done", "now", "todo"]


class LogItemOut(BaseModel):
    """기록 탭 한 줄 (C63 · I2 · V23). 글은 화면이 code · 날로 만든다."""

    at: datetime
    actor: Literal["customer", "vendor", "mijip"]
    vendor_name: str | None
    trade: str | None
    code: str = Field(description="visit_events · deal_events 코드 (asked · answered · booked …)")
    day: date | None
    half: Literal["am", "pm"] | None
    day_to: date | None
    amount: int | None = Field(description="금액이 있는 기록 (견적서 · 추가 금액, 부가세 포함)")
    half_to: Literal["am", "pm"] | None = Field(
        default=None, description="두 번째 반나절 (제안 반나절 둘: '12.16 오후 · 12.17 오전', C63)"
    )
    days: list[date] = Field(
        default=[], description="날 목록 (업체가 낸 공사 날 · 고객이 고른 날: '1.4(월) · 1.5(화)')"
    )


class TradeStepOut(BaseModel):
    """공정 하나의 지금 단계 (재재 보드 8칸: 집 · 견적 · 업체 · 실측 · 비교 · 일정 · 공사 · 완료)"""

    trade: str
    current: int = Field(description="1~8 (다 마치면 8)")
    label: str = Field(description="지금 칸 이름")
    todo: "TodoOut | None" = Field(default=None, description="그 공정의 지금 할 일 (공정 탭)")


class MyProjectOut(ProjectListItem):
    """내 공사 목록 한 줄 (WMy)"""

    phase: Literal["estimate", "progress", "work", "done"]
    current: int = Field(
        description="지금 할 일이 있는 공정의 단계 번호, 1부터 (1~8, 다 마치면 8). 없으면 가장 늦은 공정"
    )
    trade_steps: list["TradeStepOut"] = Field(default=[], description="공정마다 지금 단계 (#203)")
    todo: TodoOut | None
    next: NextOut | None
    updated_at: datetime = Field(description="바뀐 날 (목록은 최근 순)")
    grades: dict[str, str | None] = Field(description="공정마다 도배 유형")
    # ---- v3 (C40 · C42, 1단계에서 채움) ----
    emd: str | None = Field(default=None, description="읍면동")
    vendors: list[VendorStepOut] = Field(default=[], description="업체별 요약 + 기한")


class StandardDocOut(BaseModel):
    trade: str
    version: int
    total: int
    computed_at: datetime
    latest: bool
    link: str


class PlanDocOut(BaseModel):
    kind: Literal["expected", "final"]
    version: int
    start: date
    end: date
    created_at: datetime
    latest: bool
    link: str


class QuoteVersionDocOut(BaseModel):
    id: uuid.UUID
    code: str
    version: int
    sent_at: datetime
    total: int | None
    confirmed: bool = Field(description="고객이 확정한 버전")
    files: list[QuoteFileOut]
    file_links: list[str] = Field(description="files와 같은 순서의 파일 주소")


class QuoteDocOut(BaseModel):
    visit_id: uuid.UUID
    trade: str
    vendor_name: str
    status: str
    close_reason: str | None
    closed: bool = Field(description="닫힘 · 기록 (다시 확정할 수 없다)")
    versions: list[QuoteVersionDocOut]


class DocsOut(BaseModel):
    """서류 모음 (WDocs)"""

    project_id: uuid.UUID
    code: str
    region: str
    standard: list[StandardDocOut]
    standard_total: int = Field(description="최신 표준견적서 공정 합계 (부가세 포함)")
    plans: list[PlanDocOut]
    quotes: list[QuoteDocOut]
    extras: list["TradeExtrasOut"]


DocsOut.model_rebuild()
OverviewOut.model_rebuild()


# ---- 최종견적서(12/2 #286) ----


class FinalQuoteIn(BaseModel):
    """업체가 올리는 최종견적서: 자기 양식 파일 + 낼 금액 · 부가세 방식 · 끝난 날(공급가 · 합계는 믿집 계산)"""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    entered_amount: int = Field(
        ge=0, le=1_000_000_000, description="최종견적서에 적은 낼 금액 그대로"
    )
    vat_mode: Literal["included", "excluded", "exempt"]
    done_on: date = Field(description="공사 끝난 날")
    note: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
        | None
    ) = None

    @model_validator(mode="after")
    def _files_once(self) -> "FinalQuoteIn":
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("같은 파일은 한 번만 붙여 주세요.")
        return self


class FinalQuoteOut(BaseModel):
    id: uuid.UUID
    deal_id: uuid.UUID
    version: int
    entered_amount: int
    vat_mode: str
    supply: int
    vat: int
    total: int = Field(description="고객이 낼 최종 금액 (부가세 포함, 믿집 계산)")
    done_on: date
    note: str | None
    sent_at: datetime
    files: list[QuoteFileOut]


class FinalQuoteRowOut(BaseModel):
    deal_id: uuid.UUID
    trade: str
    vendor_name: str
    confirmed_total: int | None = Field(description="확정한 실측 견적서 합계 (부가세 포함)")
    final: FinalQuoteOut | None = Field(description="가장 최근 최종견적서 (아직이면 비움)")
    change: int | None = Field(description="최종 − 확정 (믿집 계산, 늘면 +)")


class FinalQuotesOut(BaseModel):
    rows: list[FinalQuoteRowOut]
    confirmed_total: int = Field(description="확정한 실측 견적서 합계의 합")
    final_total: int | None = Field(description="모든 공정에 최종견적서가 왔을 때 최종 합계의 합")
