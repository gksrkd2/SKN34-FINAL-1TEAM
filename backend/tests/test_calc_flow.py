"""전체 흐름(재재 '전체' 탭) 판정 (계산 엔진, 오늘 인자)."""

from datetime import UTC, date, datetime

from app.calc.progress import TradeFacts, check_days, flow, progress

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)


def facts(trade: str, **over) -> TradeFacts:
    base = {
        "trade": trade,
        "created_on": date(2026, 12, 1),
        "standard_on": date(2026, 12, 1),
        "asked": 0,
        "asked_on": None,
        "quotes": 0,
        "waiting": 0,
        "quoted_on": None,
    }
    return TradeFacts(**{**base, **over})


def asked(trade: str, **over) -> TradeFacts:
    return facts(trade, asked=2, asked_on=date(2026, 12, 2), waiting=2, **over)


def dealt(trade: str, status: str, **over) -> TradeFacts:
    base = {
        "asked": 2,
        "asked_on": date(2026, 12, 2),
        "quotes": 2,
        "quoted_on": date(2026, 12, 4),
        "deal_status": status,
        "deal_on": date(2026, 12, 5),
    }
    return facts(trade, **{**base, **over})


def run(*fs: TradeFacts, today: date = TODAY):
    return flow([(f, progress(f, today, NOW)) for f in fs], today)


def kinds(evs) -> list[tuple]:
    return [(e.kind, e.trade) for e in evs]


def test_just_standard_once_for_two_trades():
    assert kinds(run(facts("mokgong"), facts("dobae"))) == [("standard", None)]


def test_back_trade_ahead_says_order():
    out = run(facts("mokgong"), asked("dobae"))
    assert kinds(out) == [("standard", None), ("asked", "dobae"), ("order", "dobae")]
    assert out[-1].prev == "mokgong" and out[-1].on is None


def test_front_waiting_quotes_suggests_back_vendors():
    out = run(asked("mokgong"), facts("dobae"))
    assert kinds(out)[-1] == ("together", "dobae")
    assert out[1].count == 2


def test_front_dates_hand_off_end_day():
    mok = dealt(
        "mokgong",
        "scheduled",
        accepted_on=date(2026, 12, 6),
        start=date(2026, 12, 8),
        end=date(2026, 12, 10),
    )
    out = run(mok, asked("dobae"), today=date(2026, 12, 7))
    h = next(e for e in out if e.kind == "handoff_dates")
    assert (h.trade, h.prev, h.on, h.day) == (
        "dobae",
        "mokgong",
        date(2026, 12, 6),
        date(2026, 12, 10),
    )
    assert "started" not in [e.kind for e in out]  # 시작 전
    assert "order" not in [e.kind for e in out]  # 앞 공정 날짜가 정해지면 순서 말은 없다
    started = run(mok, asked("dobae"), today=date(2026, 12, 8))
    assert ("started", "mokgong") in kinds(started)


def test_front_done_then_back_turn_then_all_done():
    mok = dealt(
        "mokgong",
        "done",
        accepted_on=date(2026, 12, 6),
        start=date(2026, 12, 8),
        end=date(2026, 12, 10),
        work_done_on=date(2026, 12, 10),
    )
    out = run(mok, asked("dobae"))
    tail = [e for e in out if e.on == date(2026, 12, 10)]
    assert kinds(tail) == [("done", "mokgong"), ("handoff_done", "dobae")]
    assert "handoff_dates" not in [e.kind for e in out]  # 끝났으면 끝나는 날 말은 빼요
    dob = dealt(
        "dobae",
        "done",
        accepted_on=date(2026, 12, 11),
        start=date(2026, 12, 14),
        end=date(2026, 12, 15),
        work_done_on=date(2026, 12, 15),
    )
    out = run(mok, dob)
    assert "handoff_done" not in [e.kind for e in out]  # 뒤 공정도 끝났으면 '차례' 말은 없다
    assert out[-1].kind == "all_done" and out[-1].on == date(2026, 12, 15)


def test_work_done_waits_check():
    dob = dealt("dobae", "checking", accepted_on=date(2026, 12, 6), start=date(2026, 12, 8),
                end=date(2026, 12, 9), work_done_on=date(2026, 12, 9))  # fmt: skip
    out = run(dob)
    assert kinds(out)[-1] == ("work_done", "dobae")
    assert "all_done" not in [e.kind for e in out]


def test_past_is_by_date():
    mok = dealt("mokgong", "confirmed", asked_on=date(2026, 12, 3), quoted_on=date(2026, 12, 6),
                deal_on=date(2026, 12, 7))  # fmt: skip
    dob = asked("dobae", quotes=1, quoted_on=date(2026, 12, 4))
    days = [e.on for e in run(mok, dob) if e.on]
    assert days == sorted(days)
    assert kinds(run(mok, dob))[1:3] == [("asked", "dobae"), ("asked", "mokgong")]


def test_one_trade_never_goes_backwards():
    """날짜가 거꾸로 적혀도(시작일이 확정보다 앞) 한 공정 안 순서는 요청 → … → 시작"""
    mok = dealt("mokgong", "scheduled", accepted_on=date(2026, 12, 6), start=date(2026, 12, 3),
                end=date(2026, 12, 9))  # fmt: skip
    out = run(mok, facts("dobae"))
    mine = [e.kind for e in out if e.trade == "mokgong"]
    assert mine == ["asked", "quoted", "deal", "dates", "started"]
    assert next(e for e in out if e.kind == "started").on == date(2026, 12, 3)  # 보이는 날은 그대로
    assert out[0].kind == "standard"


def test_three_trades_hand_off_in_order():
    """공정이 셋(목공 → 마루 → 도배)이어도 붙어 있는 두 공정끼리만 넘겨줘요"""
    mok = dealt("mokgong", "done", accepted_on=date(2026, 12, 6), start=date(2026, 12, 8),
                end=date(2026, 12, 9), work_done_on=date(2026, 12, 9))  # fmt: skip
    flo = dealt("floor", "scheduled", accepted_on=date(2026, 12, 10), start=date(2026, 12, 14),
                end=date(2026, 12, 15))  # fmt: skip
    out = run(mok, flo, facts("dobae"), today=date(2026, 12, 11))
    hand = [(e.kind, e.prev, e.trade) for e in out if e.kind.startswith("handoff")]
    assert hand == [("handoff_done", "mokgong", "floor"), ("handoff_dates", "floor", "dobae")]
    assert next(e for e in out if e.kind == "handoff_dates").day == date(2026, 12, 15)


def test_both_dated_says_next_start_not_later():
    """두 공정 날짜를 다 정하면 '그 뒤로 잡아요' 대신 뒤 공정 시작일, 뒤 공정 수락 뒤에 세워요"""
    mok = dealt("mokgong", "scheduled", accepted_on=date(2026, 12, 6), start=date(2026, 12, 8),
                end=date(2026, 12, 10))  # fmt: skip
    dob = dealt("dobae", "scheduled", accepted_on=date(2026, 12, 7), start=date(2026, 12, 11),
                end=date(2026, 12, 14))  # fmt: skip
    out = run(mok, dob, today=date(2026, 12, 7))
    h = next(e for e in out if e.kind == "handoff_dates")
    assert (h.day, h.next_day, h.on) == (date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 7))
    assert [e.kind for e in out].index("handoff_dates") > [(e.kind, e.trade) for e in out].index(
        ("dates", "dobae")
    )


def test_back_dated_first_asks_front_to_finish_before():
    """뒤 공정 날짜만 먼저 정했으면 '순서' 말 대신 그 시작 전에 앞 공정을 끝내라는 말"""
    dob = dealt("dobae", "scheduled", accepted_on=date(2026, 12, 6), start=date(2026, 12, 15),
                end=date(2026, 12, 16))  # fmt: skip
    out = run(dealt("mokgong", "confirmed"), dob)
    now = [e for e in out if e.on is None]
    assert [(e.kind, e.prev, e.trade, e.day) for e in now] == [
        ("before_dates", "mokgong", "dobae", date(2026, 12, 15))
    ]


# ---- 12/1 재재 먼저 말하기: 업체가 낸 날짜 · 잡힌 실측 · 공사 날짜와 날짜 체크 ----


def test_offered_visit_date_is_said_with_check():
    f = asked("dobae", offer_vendor="결도배", offer_from=date(2026, 12, 22),
              offer_to=date(2026, 12, 23), offer_on=date(2026, 12, 3))  # fmt: skip
    e = next(x for x in run(f) if x.kind == "visit_offered")
    assert (e.trade, e.on, e.day, e.next_day, e.who, e.check) == (
        "dobae", date(2026, 12, 3), date(2026, 12, 22), date(2026, 12, 23), "결도배", "ok"
    )  # fmt: skip


def test_proposed_work_dates_overlapping_other_trade_are_flagged():
    mok = dealt("mokgong", "scheduled", accepted_on=date(2026, 12, 6),
                start=date(2026, 12, 21), end=date(2026, 12, 23))  # fmt: skip
    dob = dealt("dobae", "confirmed", proposed=True, proposed_on=date(2026, 12, 7),
                proposed_start=date(2026, 12, 22), proposed_end=date(2026, 12, 24))  # fmt: skip
    e = next(x for x in run(mok, dob) if x.kind == "dates_proposed")
    assert (e.trade, e.check, e.against) == ("dobae", "overlap", "mokgong")


def test_check_days_order_holiday_and_ok():
    mok = dealt("mokgong", "scheduled", start=date(2026, 12, 21), end=date(2026, 12, 23))
    dob = dealt("dobae", "confirmed")
    # 뒤 공정(도배)이 앞 공정(목공) 공사 전에 끝나면 순서가 어긋나요
    assert check_days("dobae", date(2026, 12, 18), date(2026, 12, 19), [mok, dob], frozenset(),
                      work=True) == ("order", "mokgong")  # fmt: skip
    xmas = frozenset({date(2026, 12, 25)})
    assert check_days("dobae", date(2026, 12, 24), date(2026, 12, 26), [mok, dob], xmas,
                      work=True) == ("holiday", None)  # fmt: skip
    assert check_days("dobae", date(2026, 12, 28), date(2026, 12, 29), [mok, dob], xmas,
                      work=True) == ("ok", None)  # fmt: skip


def test_visit_overlaps_other_trade_visit_same_half():
    """멘토 12/1: 12일 오후 목공 실측이 잡혔는데 도배 실측도 12일 오후면 겹침(반나절이 다르면 괜찮음)"""
    mok = asked("mokgong", booked_vendor="곧은선목공", booked_day=date(2026, 12, 12),
                booked_half="pm", booked_on=date(2026, 12, 2))  # fmt: skip
    dob = asked("dobae", booked_vendor="달빛도배", booked_day=date(2026, 12, 12),
                booked_half="pm", booked_on=date(2026, 12, 3))  # fmt: skip
    evs = {(x.kind, x.trade): x for x in run(mok, dob)}
    e = evs[("visit_booked", "dobae")]
    assert (e.check, e.against) == ("visit_overlap", "mokgong")
    d12 = date(2026, 12, 12)
    assert check_days("dobae", d12, d12, [mok, dob], frozenset(), work=False, half="am") == (
        "ok",
        None,
    )
    # 업체가 보낸 날 범위(반나절 모름)에 다른 공정 실측 날이 들어 있으면 겹침
    assert check_days("dobae", date(2026, 12, 11), date(2026, 12, 13), [mok, dob], frozenset(),
                      work=False) == ("visit_overlap", "mokgong")  # fmt: skip


def test_booked_visit_is_said_once_while_booked():
    f = asked("mokgong", booked_vendor="나무결목공", booked_day=date(2026, 12, 10),
              booked_half="am", booked_on=date(2026, 12, 4))  # fmt: skip
    evs = [x for x in run(f) if x.kind == "visit_booked"]
    assert [(e.day, e.half, e.who) for e in evs] == [(date(2026, 12, 10), "am", "나무결목공")]
