import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user, require_role
from app.auth.models import User
from app.db import get_session
from app.schedule import service
from app.schedule.models import CREW_MAX, EXTRA_AMOUNT_MAX
from app.schedule.schemas import (
    AcceptIn,
    AckIn,
    AnswerIn,
    CheckIn,
    CompareDealOut,
    ConfirmIn,
    ConfirmOut,
    DateRequestIn,
    DatesIn,
    DealOut,
    DocsOut,
    DoneIn,
    ExtraIn,
    ExtraPreviewOut,
    FinalQuoteIn,
    FinalQuoteOut,
    FinalQuotesOut,
    InboxPageOut,
    JobOut,
    LogItemOut,
    MyProjectOut,
    OverviewOut,
    PlanOut,
    PlanRedo,
    PreviewOut,
    ProgressIn,
    ScheduleOut,
    TradeExtrasOut,
)
from app.shared.clock import today_seoul
from app.vendor.deps import approved_vendor
from app.visit.schemas import InboxSummaryOut, ReselectOut

router = APIRouter(tags=["공정표 · 업체 확정"])
customer_only = require_role("customer")
Trade = Literal["dobae", "mokgong", "floor", "tile"]
ICS = {200: {"content": {"text/calendar": {"schema": {"type": "string"}}}}}
PHOTO = {200: {"content": {"image/*": {"schema": {"type": "string", "format": "binary"}}}}}


async def schedule_session(s: AsyncSession = Depends(get_session)) -> AsyncIterator[AsyncSession]:
    """요청 세션 + commit 뒤 화면 신호: service가 남긴 신호(service.LATER)를 엔드포인트가 끝나면
    응답 전에 보낸다(scope="function"). 오류로 끝나면 버린다."""
    try:
        yield s
    except Exception:
        service.drop_later(s)
        raise
    await service.flush_later(s)


Session = Depends(schedule_session, scope="function")


@router.get(
    "/projects/{project_id}/plan",
    response_model=PlanOut,
    summary="공정표: 공사 날짜를 수락했으면 확정 공정표, 아니면 예상 공정표 (만든 사람 · 관리자)",
)
async def plan(
    project_id: uuid.UUID,
    kind: Literal["expected", "final"] | None = None,
    user: User = Depends(current_user),
    s: AsyncSession = Session,
) -> PlanOut:
    return await service.plan_for(s, user, project_id, today_seoul(), kind)


@router.post(
    "/projects/{project_id}/plan",
    response_model=PlanOut,
    summary="예상 공정표 다시 계산 (시작일 · 주말 공사)",
)
async def redo_plan(
    project_id: uuid.UUID,
    data: PlanRedo,
    user: User = Depends(current_user),
    s: AsyncSession = Session,
) -> PlanOut:
    return await service.redo(s, user, project_id, data, today_seoul())


@router.post(
    "/projects/{project_id}/quotes/{visit_id}/confirm",
    response_model=ConfirmOut,
    summary="업체 확정 (본 버전 seen_ver일 때만, 같은 공정의 다른 요청은 닫힘)",
)
async def confirm(
    project_id: uuid.UUID,
    visit_id: uuid.UUID,
    data: ConfirmIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> ConfirmOut:
    return await service.confirm(s, user, project_id, visit_id, data, today_seoul())


@router.post(
    "/projects/{project_id}/deals/{deal_id}/reselect",
    response_model=ReselectOut,
    summary="다시 고르기 (공사 날짜 수락 전만): 확정을 풀고 이 공정의 요청을 모두 닫는다",
)
async def reselect(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> ReselectOut:
    return await service.reselect(s, user, project_id, deal_id)


@router.get(
    "/projects/{project_id}/deals",
    response_model=list[DealOut],
    summary="이 집 업체 확정 (공정마다, 다시 고르기 한 것은 빼고)",
)
async def deals(
    project_id: uuid.UUID,
    trade: Trade | None = None,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> list[DealOut]:
    return await service.deals_for(s, user, project_id, trade, today_seoul())


@router.get(
    "/projects/{project_id}/quotes",
    response_model=CompareDealOut,
    summary="실측 견적 비교 · 표준견적서와 업체가 보낸 견적서 · 확정 (한 공정)",
)
async def compare_quotes(
    project_id: uuid.UUID,
    trade: Trade,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> CompareDealOut:
    return await service.compare(s, user, project_id, trade, today_seoul())


@router.get(
    "/vendor/visits",
    response_model=InboxPageOut,
    summary="업체 작업함 · 할 일 · 기다림 · 일정 · 공사 · 끝남 (끝남은 before 커서로 limit씩)",
)
async def vendor_inbox(
    tab: Literal["todo", "waiting", "sched", "jobs", "done"] = "todo",
    sort: Annotated[
        Literal["due", "new"] | None, Query(description="v3: 기한 가까운 순 · 새 요청 순")
    ] = None,
    before: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> InboxPageOut:
    return await service.vendor_inbox(s, vendor, tab, today_seoul(), before, limit, sort)


@router.get("/vendor/visits/summary", response_model=InboxSummaryOut, summary="업체 작업함 탭별 수")
async def vendor_inbox_summary(
    vendor: User = Depends(approved_vendor), s: AsyncSession = Session
) -> InboxSummaryOut:
    return await service.vendor_summary(s, vendor)


# ---- 공사 날짜 ----


@router.get(
    "/projects/{project_id}/schedule",
    response_model=ScheduleOut,
    summary="공사 날짜: 공정마다 낸 날짜 · 다른 날짜 요청 · 겹침 · 요청 후보",
)
async def schedule(
    project_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> ScheduleOut:
    return await service.schedule_for(s, user, project_id, today_seoul())


@router.post(
    "/projects/{project_id}/deals/{deal_id}/dates/{proposal_id}/accept",
    response_model=ScheduleOut,
    summary="낸 공사 날짜 · 새 날짜 수락 → 확정 공정표 새 버전 (겹침 · 다시 냄 · 공정표 바뀜은 409)",
)
async def accept_dates(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    proposal_id: uuid.UUID,
    data: AcceptIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> ScheduleOut:
    return await service.accept_dates(
        s, user, project_id, deal_id, proposal_id, data, today_seoul()
    )


@router.post(
    "/projects/{project_id}/deals/{deal_id}/date-requests",
    status_code=201,
    response_model=ScheduleOut,
    summary="다른 공사 날짜 요청 (2번까지, 업체는 다음 날 18:00까지 다시 낸다)",
)
async def request_dates(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    data: DateRequestIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> ScheduleOut:
    return await service.request_dates(s, user, project_id, deal_id, data, today_seoul())


@router.get(
    "/vendor/jobs/{deal_id}", response_model=JobOut, summary="공사 날짜 내기 화면 (내 공사만)"
)
async def job(
    deal_id: uuid.UUID,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> JobOut:
    return await service.job_for(s, vendor, deal_id, today_seoul())


@router.get(
    "/vendor/jobs/{deal_id}/dates/preview",
    response_model=PreviewOut,
    summary="낼 날짜 미리 계산: 일하는 날 · 그 인원의 필요한 기간 · 겹침 (저장하지 않음)",
)
async def preview_dates(
    deal_id: uuid.UUID,
    start: date,
    end: date,
    crew: Annotated[int, Query(ge=1, le=CREW_MAX)],
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> PreviewOut:
    return await service.preview_dates(s, vendor, deal_id, start, end, crew, today_seoul())


@router.post(
    "/vendor/jobs/{deal_id}/dates",
    response_model=JobOut,
    summary="공사 날짜 내기 · 다시 내기 (고객이 수락하기 전까지). v3는 날 목록(days, V11)",
)
async def propose_dates(
    deal_id: uuid.UUID,
    data: DatesIn,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> JobOut:
    return await service.propose_dates(s, vendor, deal_id, data, today_seoul())


# ---- 공사 중 추가 금액 ----


@router.post(
    "/vendor/jobs/{deal_id}/extras",
    status_code=201,
    response_model=JobOut,
    responses={200: {"model": JobOut, "description": "같은 client_key로 이미 올린 줄 (그대로)"}},
    summary="추가 금액 알리기 · 고친 판 올리기 (공사 날짜 수락 뒤 공사하는 동안, D23)",
)
async def add_extra(
    deal_id: uuid.UUID,
    data: ExtraIn,
    response: Response,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> JobOut:
    out, created = await service.add_extra(s, vendor, deal_id, data, today_seoul())
    if not created:
        response.status_code = 200
    return out


@router.post(
    "/vendor/jobs/{deal_id}/progress",
    status_code=201,
    response_model=JobOut,
    responses={200: {"model": JobOut, "description": "같은 client_key로 이미 올린 기록 (그대로)"}},
    summary="공사 진행 사진 · 한 줄 올리기 (공사 첫날부터 공사하는 동안, 고객 알림)",
)
async def add_progress(
    deal_id: uuid.UUID,
    data: ProgressIn,
    response: Response,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> JobOut:
    out, created = await service.add_progress(s, vendor, deal_id, data, today_seoul())
    if not created:
        response.status_code = 200
    return out


@router.get(
    "/vendor/jobs/{deal_id}/extras/preview",
    response_model=ExtraPreviewOut,
    summary="추가 금액 보내기 전 미리 보기: 공급가 · 부가세 · 합계 · 승인하면 공사 금액 (저장 안 함)",
)
async def preview_extra(
    deal_id: uuid.UUID,
    entered_amount: Annotated[int, Query(ge=0, le=EXTRA_AMOUNT_MAX, description="적은 금액 (원)")],
    vat_mode: Literal["included", "excluded", "exempt"] = "excluded",
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> ExtraPreviewOut:
    return await service.preview_extra(s, vendor, deal_id, entered_amount, vat_mode)


@router.get(
    "/vendor/jobs/{deal_id}/extras/{extra_id}/files/{file_id}",
    summary="추가 금액 공사 사진 (내 공사만)",
)
async def vendor_extra_photo(
    deal_id: uuid.UUID,
    extra_id: uuid.UUID,
    file_id: uuid.UUID,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> Response:
    return await service.vendor_extra_photo(s, vendor, deal_id, extra_id, file_id)


@router.post(
    "/projects/{project_id}/deals/{deal_id}/extras/{extra_id}/ack",
    response_model=TradeExtrasOut,
    summary="추가 금액에 답하기: 확인했어요 · 업체와 이야기할게요 (한 번만)",
)
async def ack_extra(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    extra_id: uuid.UUID,
    data: AckIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> TradeExtrasOut:
    return await service.ack_extra(s, user, project_id, deal_id, extra_id, data)


@router.post(
    "/projects/{project_id}/deals/{deal_id}/extras/{extra_id}/answer",
    response_model=TradeExtrasOut,
    summary="v3 추가 금액 답하기: 승인 · 거절 · 채팅으로 묻기 (최신 판만, D23)",
)
async def answer_extra(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    extra_id: uuid.UUID,
    data: AnswerIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> TradeExtrasOut:
    return await service.answer_extra(s, user, project_id, deal_id, extra_id, data)


@router.get(
    "/projects/{project_id}/deals/{deal_id}/extras/{extra_id}/files/{file_id}",
    summary="추가 금액 공사 사진 (내 집만)",
)
async def customer_extra_photo(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    extra_id: uuid.UUID,
    file_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> Response:
    return await service.customer_extra_photo(s, user, project_id, deal_id, extra_id, file_id)


# ---- 공사 끝냈어요 · 고객 확인 ----


@router.post(
    "/vendor/jobs/{deal_id}/done",
    response_model=JobOut,
    summary="공사 끝냈어요 · 남은 일 다 했어요 (마지막 공사일부터, 남길 말 · 사진, 7일 뒤 자동 끝)",
)
async def finish(
    deal_id: uuid.UUID,
    data: DoneIn | None = None,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> JobOut:
    return await service.finish(s, vendor, deal_id, today_seoul(), data)


@router.get(
    "/projects/{project_id}/deals/{deal_id}/photos/{file_id}",
    response_class=Response,
    responses=PHOTO,
    summary="v3 '공사 끝냈어요' 사진 (내 집 공사만, C38)",
)
async def customer_done_photo(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    file_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> Response:
    return await service.customer_done_photo(s, user, project_id, deal_id, file_id)


@router.get(
    "/vendor/jobs/{deal_id}/photos/{file_id}",
    response_class=Response,
    responses=PHOTO,
    summary="v3 '공사 끝냈어요' 사진 (내 공사만, V13)",
)
async def vendor_done_photo(
    deal_id: uuid.UUID,
    file_id: uuid.UUID,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> Response:
    return await service.vendor_done_photo(s, vendor, deal_id, file_id)


@router.post(
    "/projects/{project_id}/deals/{deal_id}/check",
    response_model=DealOut,
    summary="공사 끝남 확인: 끝났어요 · 남은 일이 있어요 (업체가 끝냈다고 올린 뒤에만)",
)
async def check_work(
    project_id: uuid.UUID,
    deal_id: uuid.UUID,
    data: CheckIn,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> DealOut:
    return await service.check_work(s, user, project_id, deal_id, data, today_seoul())


# ---- 내 공사 한눈에 · 목록 · 서류 ----


@router.get(
    "/projects",
    response_model=list[MyProjectOut],
    summary="내 공사 목록 · 단계 요약 · 지금 할 일 · 다음 날짜 (바뀐 날 최근 순)",
)
async def my_projects(
    user: User = Depends(customer_only), s: AsyncSession = Session
) -> list[MyProjectOut]:
    return await service.my_projects(s, user, today_seoul())


@router.get(
    "/projects/{project_id}/overview",
    response_model=OverviewOut,
    summary="한 공사 화면: 지금 할 일 · 공정별 단계 · 낼 금액 · 공사 기간 · 업체 연락처 · 체크",
)
async def overview(
    project_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> OverviewOut:
    return await service.overview_for(s, user, project_id, today_seoul())


@router.get(
    "/projects/{project_id}/docs",
    response_model=DocsOut,
    summary="서류 모음: 표준견적서 · 공정표 버전 · 받은 실측 견적서 · 확정 견적서 · 추가 금액",
)
async def docs(
    project_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> DocsOut:
    return await service.docs_for(s, user, project_id, today_seoul())


# ---- v3 기록 · 캘린더 ----


@router.get(
    "/projects/{project_id}/log",
    response_model=list[LogItemOut],
    summary="v3 한 공사 기록 탭: 실측 일정 · 견적서 · 공사 이력 (시간 순, C63)",
)
async def project_log(
    project_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> list[LogItemOut]:
    return await service.log_for(s, user, project_id)


@router.get(
    "/projects/{project_id}/plan.ics",
    response_class=Response,
    responses=ICS,
    summary="v3 확정 공정표 공사 날 캘린더 파일 (확정 전 404, I1)",
)
async def plan_ics(
    project_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> Response:
    body = await service.plan_ics(s, user, project_id, today_seoul())
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={"content-disposition": 'attachment; filename="mitjip-plan.ics"'},
    )


@router.get(
    "/vendor/jobs/{deal_id}/log",
    response_model=list[LogItemOut],
    summary="v3 업체 공사 한 건 기록 (V23, 내 요청 · 확정만)",
)
async def job_log(
    deal_id: uuid.UUID,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> list[LogItemOut]:
    return await service.job_log(s, vendor, deal_id)


# ---- 최종견적서(12/2 #286) ----


@router.post(
    "/vendor/deals/{deal_id}/final-quotes",
    response_model=FinalQuoteOut,
    status_code=201,
    summary="최종견적서 올리기: 파일 + 낼 금액 · 부가세 방식 · 끝난 날 (공사 날짜가 정해진 내 확정 건)",
)
async def send_final_quote(
    deal_id: uuid.UUID,
    data: FinalQuoteIn,
    vendor: User = Depends(approved_vendor),
    s: AsyncSession = Session,
) -> FinalQuoteOut:
    return await service.send_final_quote(s, vendor, deal_id, data, today_seoul())


@router.get(
    "/vendor/deals/{deal_id}/final-quotes",
    response_model=list[FinalQuoteOut],
    summary="내가 올린 최종견적서 버전들 (최근 먼저)",
)
async def vendor_final_quotes(
    deal_id: uuid.UUID, vendor: User = Depends(approved_vendor), s: AsyncSession = Session
) -> list[FinalQuoteOut]:
    return await service.vendor_final_quotes(s, vendor, deal_id)


@router.get(
    "/projects/{project_id}/final-quotes",
    response_model=FinalQuotesOut,
    summary="공정별 최종견적서 · 확정 금액 대비 변경 · 합계 (믿집 계산, 내 공사만)",
)
async def final_quotes(
    project_id: uuid.UUID, user: User = Depends(customer_only), s: AsyncSession = Session
) -> FinalQuotesOut:
    return await service.final_quotes_for(s, user, project_id)


@router.get(
    "/projects/{project_id}/final-quotes/{final_id}/files/{file_id}",
    summary="받은 최종견적서 파일 보기 (그 집 고객만)",
)
async def final_quote_file(
    project_id: uuid.UUID,
    final_id: uuid.UUID,
    file_id: uuid.UUID,
    user: User = Depends(customer_only),
    s: AsyncSession = Session,
) -> Response:
    return await service.final_quote_file(s, user, project_id, final_id, file_id)
