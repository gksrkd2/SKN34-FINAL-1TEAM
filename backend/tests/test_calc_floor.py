"""바닥 계산 엔진. DB · HTTP 없이 순수 함수만 본다."""

from decimal import Decimal

import pytest

from app.calc import floor
from app.calc.schedule import TradePlan, lay_out
from app.refprice.book import FLOOR_2026H2
from tests.calc_checks import check_quote

P = FLOOR_2026H2


def q(**kw) -> floor.FloorQuote:
    base = {
        "area_m2": Decimal("84.9"),
        "area_basis": "supply",
        "kind": "maru",
        "occupied": False,
    }
    return floor.quote(floor.FloorInput(**(base | kw)), P)


def amounts(r: floor.FloorQuote) -> dict[str, int | None]:
    return {ln.key: ln.amount for ln in r.lines}


def test_deco_lay_price_is_standard_labor_times_h2_wages():
    # 데코타일은 모은 견적서에 없어 내장공 258,904 · 보통인부 172,698 (2026 하반기) 표준 품
    assert P.lay == {"deco": 17_263} and "maru" not in P.lay


def test_maru_is_seoul12_market_median():
    r = q()
    # 공급 84.9㎡ = 25.7평 → 까는 양 25.7 × 0.9 = 23.1평, 품 25.7 × 0.048 = 1.23 → 1.5품 (floor_book)
    a = {ln.key: (ln.qty, ln.unit_price, ln.amount, ln.basis) for ln in r.lines}
    assert a["maru"] == (Decimal("23.1"), 120_000, 2_772_000, "market")
    assert a["labor"] == (Decimal("1.5"), 300_000, 450_000, "market")
    assert a["meal"][2] == 22_500 and a["ship"][2] == 30_000
    assert a["protect"][2] is None  # 보양은 업체 서비스(묶음 포함)
    assert r.subtotal == 3_274_500 and r.total == 3_601_950
    check_quote(r)


@pytest.mark.parametrize("kind", floor.KINDS)
def test_every_kind_keeps_quote_rules(kind):
    for occupied in (False, True):
        r = q(kind=kind, occupied=occupied)
        check_quote(r)
        keys = [ln.key for ln in r.lines]
        assert keys[0] == kind
        # 철거 · 수평 보수 · 폐기물은 실측 후, 짐 있는 집만 짐 이동 줄
        later = {ln.key for ln in r.lines if ln.state == "after_visit"}
        assert later == {"remove_floor", "level", "waste"} | ({"moving"} if occupied else set())


def test_exclusive_area_is_converted_for_market_and_not_for_deco():
    assert q(kind="deco", area_m2=Decimal("70.8"), area_basis="exclusive").floor_m2 == Decimal(
        "60.2"
    )
    # 시장 견적은 공급 평형 기준: 전용 70.8 × 1.2 = 공급 85.0㎡ = 25.7평 → 공급 84.9와 같은 금액
    m = q(area_m2=Decimal("70.8"), area_basis="exclusive")
    assert m.subtotal == q().subtotal


def test_maru_waits_a_day_for_glue():
    steps = {s.key: s.half_days for s in q(kind="maru").steps}
    assert steps["cure"] == 2
    assert "cure" not in {s.key for s in q(kind="deco").steps}


def test_bad_input():
    with pytest.raises(ValueError):
        q(area_m2=Decimal(0))
    for bad in ("tile", "laminate"):
        with pytest.raises(ValueError):
            q(kind=bad)


def test_plan_dries_after_floor_that_follows_dobae():
    """도배 뒤에 바닥이 오면 건조는 바닥이 끝난 다음 날부터(바닥 일하는 날을 건조가 덮지 않는다)"""
    from datetime import date

    from app.calc.common import Step

    dobae = TradePlan("dobae", [Step("work", "도배", 4)], 4)
    fl = TradePlan("floor", q().steps, 2)
    plan = lay_out([dobae, fl], date(2026, 12, 7))
    work = {b.trade: b for b in plan.blocks if b.kind == "work"}
    dry = next(b for b in plan.blocks if b.kind == "dry")
    assert work["floor"].start > work["dobae"].end
    assert dry.start > work["floor"].end
    floor_days = [t for t in plan.days if work["floor"].start <= t.day <= work["floor"].end]
    assert all(t.kind in ("work", "off") and t.trade in ("floor", None) for t in floor_days)


def test_maru_line_sources_match_raw_counts():
    """QA #278: 강마루 줄마다 출처 표본 수가 원본 집계(floor_book)와 같아요. 강마루 155건 · 인건비 · 식대 · 운송비 225건"""
    from app.refprice import floor_book

    src = {ln.key: ln.source for ln in q(kind="maru").lines}
    want = {"maru": "1101-kang", "labor": "1109", "meal": "1110", "ship": "1111"}
    for key, item in want.items():
        assert f"{floor_book.ITEMS[item]['n']}건" in src[key], key
    assert "155건" in src["maru"] and all("225건" in src[k] for k in ("labor", "meal", "ship"))
    assert len({src[k] for k in want}) == 4  # 줄마다 따로
