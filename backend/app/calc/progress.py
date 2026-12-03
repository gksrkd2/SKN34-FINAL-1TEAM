"""공정마다 진행 단계 · 지금 할 일 판정 (순수 함수, 오늘 · 지금 시각은 인자로).

단계 8개(재재 보드와 같은 칸, #203): 집 → 견적(표준견적서) → 업체(고르기 · 요청) → 실측(견적서 옴) →
비교(업체 확정) → 일정(공사 날짜 수락) → 공사(끝냄 확인 전) → 완료. 공정마다 따로 센다(공정끼리 합치지 않는다).
지금 할 일은 고객이 누를 일이 있는 것부터(TODO_RANK 순) 한 줄을 고른다.
"""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args

StepState = Literal["done", "now", "todo"]
STEPS = ("house", "standard", "pick", "visit", "compare", "dates", "work", "done")
# 고객이 먼저 해야 할 일 → 기다리는 일 순서. 프로젝트의 '지금 할 일'은 공정 중 가장 앞선 것
TODO_RANK = (
    "check",  # 업체가 끝냈다고 알림 → 확인하기
    "dates_received",  # 업체가 공사 날짜를 냄 → 날짜 확인하기
    "dates_change",  # 수락한 날짜를 바꾸자고 함 → 확인하기
    "extra",  # 추가 금액 → 확인하기
    "quotes_arrived",  # 실측 견적서가 모두 옴 → 비교하기
    "quotes_partial",  # 일부만 옴 → 비교하기
    "dates_overdue",  # 업체가 기한까지 날짜를 안 냄 → 확인하기
    "pick",  # 업체 고르기
    "visit_requested",  # 실측 요청함 → 연락처 보기
    "before_work",  # 공사 전 (체크 목록)
    "dates_waiting",  # 업체가 날짜를 정하는 중
    "dates_requested",  # 다른 날짜를 요청함 · 업체 답 기다림
    "working",  # 공사 중
    "fixing",  # 남은 일을 업체가 하는 중
    "done",  # 끝남
)
Phase = Literal["estimate", "progress", "work", "done"]


@dataclass(frozen=True)
class TradeFacts:
    trade: str
    created_on: date
    standard_on: date | None
    asked: int  # 이번 고르기에서 요청한 업체 수 (다시 고르기로 닫힌 것은 빼고)
    asked_on: date | None
    quotes: int  # 견적서를 받은 요청 수 (비교에 들어가는 것)
    waiting: int  # 견적서를 기다리는 요청 수
    quoted_on: date | None  # 마지막으로 견적서를 받은 날
    deal_status: str | None = None  # confirmed · scheduled · checking · fixing · done
    deal_on: date | None = None
    dates_due_at: datetime | None = None  # 업체가 처음 날짜를 낼 기한
    proposed: bool = False  # 수락 기다리는 날짜가 있음
    proposed_on: date | None = None
    request_open: bool = False  # 고객이 낸 다른 날짜 · 바꾸기 요청이 열림
    accepted_on: date | None = None
    start: date | None = None
    end: date | None = None
    work_done_on: date | None = None
    extras_pending: int = 0
    # 12/1 재재 먼저 말하기: 업체가 낸 실측 날짜(고객이 고를 차례) · 잡힌 실측 · 수락 기다리는 공사 날짜
    offer_vendor: str | None = None
    offer_from: date | None = None
    offer_to: date | None = None
    offer_on: date | None = None
    booked_vendor: str | None = None
    booked_day: date | None = None
    booked_half: str | None = None
    booked_on: date | None = None
    proposed_start: date | None = None
    proposed_end: date | None = None
    # 12/2 6B: 업체 쪽에서 닫힌 요청(no_show · reply · declined), 살아 있는 요청이 없을 때만
    lost_vendor: str | None = None
    lost_kind: str | None = None
    lost_on: date | None = None


@dataclass(frozen=True)
class StepView:
    key: str
    state: StepState
    on: date | None  # 끝난 날 · 지금 단계가 시작된 날
    count: int | None = None  # 요청한 곳 · 받은 견적서 수


@dataclass(frozen=True)
class Progress:
    trade: str
    steps: tuple[StepView, ...]
    current: int  # 지금 단계 번호 1~8 (다 마쳤으면 8)
    phase: Phase
    todo: str
    overdue: bool  # 기한 지남 (상태가 아님)


AFTER_DATES = ("scheduled", "checking", "fixing", "done")


def _todo(f: TradeFacts, today: date, overdue: bool) -> str:
    st = f.deal_status
    if st is None:
        if f.quotes:
            return "quotes_partial" if f.waiting else "quotes_arrived"
        return "visit_requested" if f.asked else "pick"
    if st == "confirmed":
        if f.proposed and not f.request_open:
            return "dates_received"
        if f.request_open:
            return "dates_requested"
        return "dates_overdue" if overdue else "dates_waiting"
    if st == "checking":
        return "check"
    if st == "done":
        return "done"
    if f.extras_pending:
        return "extra"
    if st == "scheduled" and f.proposed and not f.request_open:
        return "dates_change"
    if st == "fixing":
        return "fixing"
    if st == "scheduled" and f.request_open:
        return "dates_requested"
    return "before_work" if f.start is not None and today < f.start else "working"


def progress(f: TradeFacts, today: date, now: datetime) -> Progress:
    """한 공정의 단계 · 지금 할 일. now는 기한(시각)과 견줄 때만 쓴다."""
    if now.tzinfo is None:
        raise ValueError("지금 시각은 시간대가 있어야 해요")
    st = f.deal_status
    dealt = st is not None
    accepted = st in AFTER_DATES
    overdue = (
        st == "confirmed"
        and not f.proposed
        and not f.request_open
        and f.dates_due_at is not None
        and now > f.dates_due_at
    )
    done = {
        "house": True,
        "standard": f.standard_on is not None,
        "pick": f.asked > 0 or dealt,
        "visit": f.quotes > 0 or dealt,
        "compare": dealt,
        # 일정: 날짜를 수락하고 공사 시작일이 왔을 때 끝(그 전에는 공사 신고 · 보양 같은 준비 칸, 보드와 같아요)
        "dates": accepted
        and (f.start is None or today >= f.start or st in ("checking", "fixing", "done")),
        "work": st in ("checking", "fixing", "done"),
        "done": st == "done",
    }
    on = {
        "house": f.created_on,
        "standard": f.standard_on,
        "pick": f.asked_on,
        "visit": f.quoted_on,
        "compare": f.deal_on,
        "dates": f.accepted_on if accepted else f.proposed_on,
        "work": f.work_done_on if st in ("checking", "fixing", "done") else f.start,
        "done": None,
    }
    count = {"pick": f.asked, "visit": f.quotes}
    first = next((i for i, k in enumerate(STEPS) if not done[k]), len(STEPS) - 1)
    steps = tuple(
        StepView(
            k,
            "done" if done[k] else ("now" if i == first else "todo"),
            on[k] if done[k] or i == first else None,
            count.get(k),
        )
        for i, k in enumerate(STEPS)
    )
    if st == "done":
        phase: Phase = "done"
    elif accepted:
        phase = "work"
    elif f.asked or dealt:
        phase = "progress"
    else:
        phase = "estimate"
    return Progress(f.trade, steps, first + 1, phase, _todo(f, today, overdue), overdue)


def project_phase(items: Sequence[Progress]) -> Phase:
    """프로젝트 전체: 모두 끝났으면 끝남, 모두 공사 날짜를 수락했으면 공사, 요청이 없으면 견적만."""
    phases = {p.phase for p in items}
    if not items or phases == {"estimate"}:
        return "estimate"
    if phases == {"done"}:
        return "done"
    if phases <= {"work", "done"}:
        return "work"
    return "progress"


def first_todo(items: Sequence[Progress]) -> Progress | None:
    """프로젝트의 '지금 할 일': 공정 중 TODO_RANK가 가장 앞선 것 (같으면 앞 공정)"""
    if not items:
        return None
    return min(items, key=lambda p: TODO_RANK.index(p.todo))


# ---- 전체 흐름(재재 '전체' 탭): 공정마다 지난 일 + 공정끼리 넘겨주는 말 ----
FlowKind = Literal[
    "standard",  # 표준견적서를 받음 (공사 하나에 한 번)
    "asked",  # 그 공정 업체에 실측 요청
    "visit_offered",  # 업체가 실측 날짜를 보냄 → 고객이 고를 차례 (12/1)
    "visit_booked",  # 실측 날이 잡힘 (12/1)
    "visit_lost",  # 업체가 안 옴 · 기한까지 답 없음 · 못 받음 → 새 업체 (12/2 6B)
    "quoted",  # 실측 견적서를 받음
    "deal",  # 업체 확정
    "dates_proposed",  # 업체가 공사 날짜를 올림 → 날짜 체크 결과와 함께 (12/1)
    "dates",  # 공사 날짜 수락
    "started",  # 공사 시작
    "work_done",  # 업체가 공사를 끝냈다고 알림 (끝 확인 전)
    "done",  # 그 공정 공사 끝
    "handoff_dates",  # 앞 공정 끝나는 날이 정해짐 → 뒤 공정은 그 뒤로
    "handoff_done",  # 앞 공정이 끝남 → 이제 뒤 공정 차례
    "all_done",  # 모든 공정 끝
    "order",  # 지금: 뒤 공정이 앞 공정보다 앞서 감
    "before_dates",  # 지금: 뒤 공정 날짜가 먼저 정해짐 → 앞 공정은 그 시작 전에 끝내야 함
    "together",  # 지금: 앞 공정 실측을 기다리는 동안 뒤 공정 업체도 담기
]


@dataclass(frozen=True)
class FlowEvent:
    kind: FlowKind
    trade: str | None  # 이 말이 가리키는 공정 (넘겨주는 말은 뒤 공정)
    on: date | None  # 지난 일은 그날, '지금' 말은 None
    prev: str | None = None  # 넘겨주는 말 · 순서 말의 앞 공정
    count: int | None = None  # 요청한 곳 · 받은 견적서 수
    day: date | None = (
        None  # 앞 공정이 끝나는 날 (handoff_dates) · 뒤 공정이 시작하는 날 (before_dates)
    )
    next_day: date | None = None  # handoff_dates: 뒤 공정 날짜도 정했으면 그 시작일
    who: str | None = None  # 업체 이름 (날짜를 낸 곳)
    half: str | None = None  # 잡힌 실측 반나절
    check: str | None = None  # 날짜 체크: ok · overlap · visit_overlap · order · holiday
    against: str | None = None  # 체크에 걸린 다른 공정
    reason: str | None = None  # visit_lost: no_show · reply · declined


DONE_LIKE = ("checking", "fixing", "done")

DateCheck = Literal["ok", "overlap", "visit_overlap", "order", "holiday"]


def check_days(
    trade: str,
    start: date,
    end: date,
    items: Sequence[TradeFacts],
    off: frozenset[date],
    *,
    work: bool,
    half: str | None = None,
) -> tuple[DateCheck, str | None]:
    """재재 날짜 체크(12/1). items는 공사 순서(앞 → 뒤). work=True면 공사 날짜, False면 실측 날.
    공사 날짜: 정해진 다른 공정 공사와 겹침 → 앞 공정이 끝나기 전 시작 · 뒤 공정 시작 뒤에 끝남 → 공휴일.
    실측 날: 그날 다른 공정 공사가 있으면 겹침 → 같은 날 · 같은 반나절에 다른 공정 실측이 잡혀 있으면
    visit_overlap(half가 없으면 그날 아무 반나절) → 공휴일. 문제없으면 ok."""
    order = [f.trade for f in items]
    for f in items:
        if f.trade == trade or f.deal_status not in AFTER_DATES or not (f.start and f.end):
            continue
        if start <= f.end and f.start <= end:
            return "overlap", f.trade
    if not work:
        for f in items:
            if f.trade == trade or f.booked_day is None or not (start <= f.booked_day <= end):
                continue
            if half is None or f.booked_half is None or f.booked_half == half:
                return "visit_overlap", f.trade
    if work and trade in order:
        i = order.index(trade)
        for f in items:
            if f.trade == trade or f.deal_status not in AFTER_DATES or not (f.start and f.end):
                continue
            j = order.index(f.trade)
            if (j < i and start <= f.end) or (j > i and end >= f.start):
                return "order", f.trade
    if any(start <= d <= end for d in off):
        return "holiday", None
    return "ok", None


def _offered(f: TradeFacts, facts: Sequence[TradeFacts], off: frozenset[date]):
    if not (f.offer_on and f.offer_from):
        return None
    to = f.offer_to or f.offer_from
    chk, other = check_days(f.trade, f.offer_from, to, facts, off, work=False)
    return FlowEvent(
        "visit_offered", f.trade, f.offer_on, day=f.offer_from, next_day=to,
        who=f.offer_vendor, check=chk, against=other,
    )  # fmt: skip


def _booked(f: TradeFacts, facts: Sequence[TradeFacts], off: frozenset[date]):
    if not (f.booked_on and f.booked_day):
        return None
    chk, other = check_days(
        f.trade, f.booked_day, f.booked_day, facts, off, work=False, half=f.booked_half
    )
    return FlowEvent(
        "visit_booked", f.trade, f.booked_on, day=f.booked_day, who=f.booked_vendor,
        half=f.booked_half, check=chk, against=other,
    )  # fmt: skip


def _proposed(f: TradeFacts, facts: Sequence[TradeFacts], off: frozenset[date]):
    if not (f.proposed and f.proposed_on and f.proposed_start and f.proposed_end):
        return None
    chk, other = check_days(f.trade, f.proposed_start, f.proposed_end, facts, off, work=True)
    return FlowEvent(
        "dates_proposed", f.trade, f.proposed_on, day=f.proposed_start,
        next_day=f.proposed_end, check=chk, against=other,
    )  # fmt: skip


def flow(
    items: Sequence[tuple[TradeFacts, Progress]], today: date, off: frozenset[date] = frozenset()
) -> tuple[FlowEvent, ...]:
    """공정 순서(앞 → 뒤)로 받은 (사실, 판정)으로 전체 흐름을 만든다.

    지난 일은 날짜순(같은 날이면 일 순서 · 공정 순서), '지금' 말(순서 · 같이 담기)은 맨 뒤.
    한 공정 안에서는 앞 일보다 먼저 서지 않는다(날짜가 거꾸로 적혀도 요청 → 견적서 → 확정 → 날짜 → 시작 → 끝).
    공정끼리 견주는 말은 붙어 있는 두 공정(앞 → 뒤)만 본다.
    """
    rank = {k: i for i, k in enumerate(get_args(FlowKind))}
    pos = {f.trade: i for i, (f, _) in enumerate(items)}
    past: list[tuple[date, FlowEvent]] = []  # (줄 세울 날, 일)
    std = [f.standard_on for f, _ in items if f.standard_on]
    first = min(std) if std else date.min
    if std:
        past.append((first, FlowEvent("standard", None, first)))
    last: dict[str, date] = {}  # 공정마다 지금까지 줄 세운 날
    facts = [f for f, _ in items]
    for f, _ in items:
        st = f.deal_status
        mine = [
            FlowEvent("asked", f.trade, f.asked_on, count=f.asked)
            if f.asked and f.asked_on
            else None,
            _booked(f, facts, off),
            _offered(f, facts, off),
            FlowEvent("visit_lost", f.trade, f.lost_on, who=f.lost_vendor, reason=f.lost_kind)
            if f.lost_on and f.deal_status is None
            else None,
            FlowEvent("quoted", f.trade, f.quoted_on, count=f.quotes)
            if f.quotes and f.quoted_on
            else None,
            FlowEvent("deal", f.trade, f.deal_on) if st and f.deal_on else None,
            _proposed(f, facts, off),
            FlowEvent("dates", f.trade, f.accepted_on, day=f.end)
            if st in AFTER_DATES and f.accepted_on
            else None,
            FlowEvent("started", f.trade, f.start)
            if st in AFTER_DATES and f.start and today >= f.start
            else None,
            FlowEvent("done" if st == "done" else "work_done", f.trade, f.work_done_on)
            if st in DONE_LIKE and f.work_done_on
            else None,
        ]
        floor = first
        for e in mine:
            if e is not None and e.on is not None:
                floor = max(floor, e.on)
                past.append((floor, e))
        last[f.trade] = floor
    now: list[FlowEvent] = []
    for (a, pa), (b, pb) in itertools.pairwise(items):
        a_dates = a.deal_status in AFTER_DATES
        b_start = b.start if b.deal_status in AFTER_DATES else None
        if a.deal_status == "done" and a.work_done_on:
            if b.deal_status != "done":
                e = FlowEvent("handoff_done", b.trade, a.work_done_on, prev=a.trade)
                past.append((max(a.work_done_on, last[a.trade]), e))
        elif a_dates and a.accepted_on and a.end:
            # 뒤 공정 날짜도 정했으면 '그 뒤로 잡아요'가 아니라 이어지는 날을 알리고, 그 수락 뒤에 세운다
            on = max(a.accepted_on, b.accepted_on) if b_start and b.accepted_on else a.accepted_on
            e = FlowEvent("handoff_dates", b.trade, on, prev=a.trade, day=a.end, next_day=b_start)
            past.append((max(on, last[a.trade], last[b.trade] if b_start else on), e))
        if not a_dates and b_start:
            now.append(FlowEvent("before_dates", b.trade, None, prev=a.trade, day=b_start))
        elif not a_dates and pb.current > pa.current:
            now.append(FlowEvent("order", b.trade, None, prev=a.trade))
        elif a.asked and a.deal_status is None and not b.asked and b.deal_status is None:
            now.append(FlowEvent("together", b.trade, None, prev=a.trade))
    if len(items) > 1 and all(f.deal_status == "done" for f, _ in items):
        ends = [f.work_done_on for f, _ in items if f.work_done_on]
        past.append((max(last.values()), FlowEvent("all_done", None, max(ends) if ends else None)))
    past.sort(key=lambda x: (x[0], rank[x[1].kind], pos.get(x[1].trade or "", -1)))
    return (*(e for _, e in past), *now)
