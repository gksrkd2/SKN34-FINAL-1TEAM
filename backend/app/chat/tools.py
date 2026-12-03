"""AI 칸 도구: 기능 service 공개 함수로 프로젝트 사실(ProjectFacts)을 읽어 에이전트에 넘긴다.

- 에이전트(app.agent)는 기능 service를 import하지 않는다. 여기(chat)가 읽어서 넘긴다.
- 숫자 · 날짜는 계산 엔진이 이미 만든 값만 옮긴다(표준견적서 · 공정표 · 실측 초안). 여기서 계산하지 않는다.
- 남의 프로젝트는 기능 service가 404로 막는다(project.service.get_for). 동 · 호 · 연락처는 옮기지 않는다.
- 부르는 함수는 B1a 계약(docs/v3/contract.md 5장)만: project.get_for · quote.standard_for(+ market_of) · schedule.plan_for ·
  schedule.overview_for · visit.vendors_for · visit.draft_for · visit.pick_view(날짜 고르기 화면, context.ids의 실측 id).
  1단계 함수가 아직 없거나 그 칸이 비면 그 사실을 비운다
  (답은 '계산 없음' 정해 둔 글로). 업체끼리 줄 차이는 계산 엔진 함수가 생기기 전까지 넘기지 않는다(여기서 빼기 계산 안 함).
"""

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.v3.schemas import (
    EstimateFacts,
    FloorQuoteFact,
    PlanBlockFact,
    PlanFacts,
    ProjectFacts,
    StandardFacts,
    StandardLineFact,
    VendorRangeFact,
    VisitDraftFacts,
    VisitRecommendFact,
)
from app.agent.v3.templates import md
from app.auth.models import User
from app.calc import market_quote
from app.calc.common import sum_won
from app.shared.clock import now_utc
from app.shared.errors import AppError

STATES = {"included", "bundled", "separate", "optional", "after_visit", "excluded"}
TRADES = {"dobae", "mokgong", "floor", "tile"}
# overview_for phase → 에이전트 단계(다음 할 일 버튼)
PHASE = {"estimate": "standard", "progress": "visit", "work": "construction", "done": "done"}


class WorkTool(StrEnum):
    """업무 도구 이름. 조회·초안과 사용자 제출을 잇는 실행은 후속에 연결한다."""

    FORM = "form"  # 화면에 채울 값과 빠진 항목
    VISIT_SCHEDULE = "visit_schedule"  # 실측 가능 기간과 반나절
    VENDOR_QUOTE = "vendor_quote"  # 실측 견적서 입력 초안과 비교
    PROJECT_PROGRESS = "project_progress"  # 공사 일정·추가 금액·완료 안내


async def project_facts(
    s: AsyncSession, user: User, project_id: uuid.UUID, today: date, ids: Sequence[str] = ()
) -> ProjectFacts:
    """프로젝트 사실. 남의 것 · 없는 것은 404(AppError)를 그대로 올린다.
    ids(보던 실측 id)가 있으면 업체가 답한 기간 · 추천 반나절도 옮긴다(날짜 고르기 화면)."""
    from app.project import service as project_service

    p = await project_service.get_for(s, user, project_id)
    trades = [
        t for t in ("dobae", "mokgong", "floor", "tile") if getattr(p.trades, t, None) is not None
    ]
    dobae = getattr(p.trades, "dobae", None)
    facts = ProjectFacts(
        stage="visit" if getattr(p, "locked", False) else "standard",
        area_m2=float(p.size.m2) if p.size.m2 is not None else None,
        area_basis=p.size.basis,
        trades=trades,  # type: ignore[arg-type]
        grade=getattr(dobae, "grade", None),
        living="living" if getattr(p, "occupied", False) else "vacant",
        start_wish=p.when.start if p.when else None,
    )
    facts.standard = await _standard(s, user, project_id)
    facts.floor = floor_facts(p.size.m2, p.size.basis)
    facts.plan = await _plan(s, user, project_id, today)
    facts.visit_draft = await _visit_draft(s, user, project_id, today)
    picked = await _visit_pick(s, user, project_id, ids)
    if picked is not None:
        d = facts.visit_draft or VisitDraftFacts()
        d.ranges, d.recommend = picked[0], picked[1]
        d.basis_start = d.basis_start or picked[2]
        facts.visit_draft = d
    facts.estimates = await _estimates(s, user, project_id)
    stage = await _stage(s, user, project_id, today)
    if stage:
        facts.stage = stage  # type: ignore[assignment]
    return facts


async def _stage(s: AsyncSession, user: User, project_id: uuid.UUID, today: date) -> str | None:
    from app.schedule import service as schedule_service

    try:
        o = await schedule_service.overview_for(s, user, project_id, today)
    except AppError:
        return None
    return PHASE.get(getattr(o, "phase", ""))


async def _estimates(s: AsyncSession, user: User, project_id: uuid.UUID) -> list[EstimateFacts]:
    """담은 업체(없으면 이 구 업체 앞 3곳)의 가견적 합계. 합계 · 표준 대비 %는 계산 엔진 값 그대로."""
    from app.visit import service as visit_service

    try:
        lst = await visit_service.vendors_for(s, user, project_id, "dobae")
    except AppError:
        return []
    cards = [*lst.local, *lst.nearby]
    picked = [c for c in cards if c.shortlisted] or cards[:3]
    return [
        EstimateFacts(
            vendor=c.name,
            total=c.estimate_total,
            vs_standard=None if c.vs_standard_pct is None else int(c.vs_standard_pct),
        )
        for c in picked[:3]
        if c.estimate_total is not None
    ]


async def _standard(s: AsyncSession, user: User, project_id: uuid.UUID) -> StandardFacts | None:
    from app.quote import service as quote_service

    try:
        st = await quote_service.standard_for(s, user, project_id)
    except AppError:
        return None
    # 화면 공정별 시장 견적(/v2/projects/{id}/market-quotes)과 같은 함수 · 같은 합계(도배 · 목공 · 마루)
    parts = await quote_service.market_parts_for(s, user, project_id)
    if parts:
        return parts_facts([q for _, q, _ in parts])
    lines = [
        StandardLineFact(
            key=ln.key,
            name=ln.name,
            state=ln.state,  # type: ignore[arg-type]
            qty=float(ln.qty) if ln.qty is not None else None,
            unit=ln.unit,
            unit_price=ln.unit_price,
            amount=ln.amount,
            trade=t.trade,  # type: ignore[arg-type]
        )
        for t in st.trades
        if t.trade in TRADES
        for ln in t.lines
        if ln.state in STATES
    ]
    return StandardFacts(total=st.total, supply=st.supply, vat=st.vat, lines=lines)


def floor_facts(area_m2: Decimal | None, area_basis: str | None) -> list[FloorQuoteFact]:
    """면적을 알면 바닥재 참고 금액(계산 엔진 값 그대로). 공사에 바닥을 안 골랐어도 상담에 써요.
    공사에 마루를 골랐으면 에이전트는 표준견적서의 마루 줄을 먼저 써요(floor.price.estimate)."""
    from app.quote import service as quote_service

    if area_m2 is None or area_m2 <= 0:
        return []
    return [
        FloorQuoteFact(
            key=key,
            name=name,
            total=q.total,
            note=f"집 전체 바닥(욕실 · 현관 · 발코니 빼고) · {note} · 부가세 포함 · 시장 단가 참고 금액",
            lines=[
                StandardLineFact(
                    key=ln.item,
                    name=ln.name,
                    state="included",
                    qty=float(ln.qty),
                    unit=ln.unit,
                    unit_price=ln.unit_price,
                    amount=ln.amount,
                    trade="floor",
                )
                for ln in q.trades[0].lines
            ],
        )
        for key, name, q, note in quote_service.floor_quotes(area_m2, area_basis or "supply")
    ]


def parts_facts(quotes: Sequence[market_quote.Quote]) -> StandardFacts:
    """공정별 시장 단가 견적 → 표준견적서 사실. 공정마다 줄 · 간접비 · 단수 정리를 그 공정에 달고,
    공급가 · 부가세 · 합계는 공정별 값을 더한다(화면 합계와 같음)."""
    lines = [ln for q in quotes for ln in market_facts(q).lines]
    return StandardFacts(
        total=sum_won(q.total for q in quotes),
        supply=sum_won(q.supply for q in quotes),
        vat=sum_won(q.vat for q in quotes),
        lines=lines,
        basis="market",
    )


def market_facts(q: market_quote.Quote) -> StandardFacts:
    """시장 단가 견적 → 표준견적서 사실. 공종 줄 + 양식 요율 + 단수 정리 줄(합이 공급가). 금액은 계산 엔진 값 그대로."""
    lines = [
        StandardLineFact(
            key=f"{t.key}-{ln.item}-{i}",
            name=ln.name,
            state="included",
            qty=float(ln.qty),
            unit=ln.unit,
            unit_price=ln.unit_price,
            amount=ln.amount,
            trade=t.key,
        )
        for t in q.trades
        for i, ln in enumerate(t.lines)
    ]
    trade = q.trades[0].key if q.trades else "dobae"
    lines += [
        StandardLineFact(
            key=f"{trade}-{o.key}", name=o.name, state="included", amount=o.amount, trade=trade
        )
        for o in q.overheads
    ]
    if q.cut:
        lines.append(
            StandardLineFact(
                key=f"{trade}-cut", name="단수 정리", state="included", amount=q.cut, trade=trade
            )
        )
    return StandardFacts(total=q.total, supply=q.supply, vat=q.vat, lines=lines, basis="market")


async def _plan(
    s: AsyncSession, user: User, project_id: uuid.UUID, today: date
) -> PlanFacts | None:
    from app.schedule import service as schedule_service

    try:
        p = await schedule_service.plan_for(s, user, project_id, today)
    except AppError:
        return None
    blocks = [
        PlanBlockFact(trade=b.trade, ko=b.label, start=b.start, end=b.end)  # type: ignore[arg-type]
        for b in p.blocks
        if b.trade in TRADES
    ]
    kind = "final" if p.kind == "final" else "expected"
    return PlanFacts(kind=kind, start=p.start, end=p.end, work_days=p.work_days, blocks=blocks)


async def _visit_draft(
    s: AsyncSession, user: User, project_id: uuid.UUID, today: date
) -> VisitDraftFacts | None:
    """B1a `visit.service.draft_for`(GET /projects/{id}/visits/draft와 같은 값, 1단계)가 생기면 그대로 옮긴다.

    산식 글은 계산 엔진 상수(calc.slots)로 적는다(날짜를 새로 계산하지 않음)."""
    from app.calc import slots
    from app.visit import service as visit_service

    fn = getattr(visit_service, "draft_for", None)
    if fn is None:
        return None
    try:
        d = await fn(s, user, project_id, "dobae", today)
    except AppError:
        return None
    vendors = [getattr(v, "name", "") for v in getattr(d, "vendors", []) or []]
    return VisitDraftFacts(
        wish_start=getattr(d, "wish_start", None),
        wish_end=getattr(d, "wish_end", None),
        basis_start=getattr(d, "basis_start", None),
        formula=f"공사 시작 희망일 − {slots.DRAFT_FROM_DAYS}일 ~ − {slots.DRAFT_TO_DAYS}일",
        vendors=[v for v in vendors if v],
    )


def pick_facts(pick) -> tuple[list[VendorRangeFact], VisitRecommendFact, date | None] | None:
    """날짜 고르기 화면 값(visit.service.pick_view) → 초안 재료. 기간 · 추천일 · 기준 날은 계산 엔진 값 그대로
    옮기고, 산식 글은 그 값과 계산 엔진 상수(calc.slots)로 적기만 한다."""
    from app.calc import slots

    w, rec = getattr(pick, "window", None), getattr(pick, "recommend", None)
    name = getattr(pick, "vendor_name", "") or ""
    if w is None or rec is None or not name:
        return None
    wish = getattr(pick, "work_wish_on", None)
    if rec.basis == "start_minus_20" and wish is not None:
        basis = f"{md(wish)} − {slots.RECOMMEND_BEFORE_DAYS}일 = {md(rec.target)}"
    else:
        basis = "업체가 된다고 한 날 중 가장 이른 반나절"
    return (
        [VendorRangeFact(vendor=name, start=w.start, end=w.end)],
        VisitRecommendFact(vendor=name, day=rec.day, half=rec.half, basis=basis),
        wish,
    )


async def _visit_pick(
    s: AsyncSession, user: User, project_id: uuid.UUID, ids: Sequence[str]
) -> tuple[list[VendorRangeFact], VisitRecommendFact, date | None] | None:
    """보던 실측 하나(앞에서부터)의 업체 기간 · 추천. 실측 id가 아니거나 남의 것이면 건너뛴다(404는 올리지 않음)."""
    from app.visit import service as visit_service

    for raw in ids:
        try:
            vid = uuid.UUID(str(raw))
        except ValueError:
            continue
        try:
            pick = await visit_service.pick_view(s, user, project_id, vid, now_utc())
        except AppError:
            continue
        got = pick_facts(pick)
        if got is not None:
            return got
    return None
