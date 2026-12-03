"""공사 순서 목공 → 마루 → 도배 · 마루는 다른 공사와 같은 날 안 됨(12/2 피드백, #286). 계산 엔진만."""

from datetime import date

from app.calc.progress import check_days
from app.calc.schedule import Dated, order_conflicts
from tests.test_calc_flow import dealt

ORDER = ("mokgong", "tile", "floor", "dobae")
MOK = dealt("mokgong", "scheduled", start=date(2026, 12, 14), end=date(2026, 12, 16))
DOB = dealt("dobae", "scheduled", start=date(2026, 12, 21), end=date(2026, 12, 22))
FLO = dealt("floor", "confirmed")


def test_floor_on_last_mokgong_day_overlaps():
    """시안 F07: 마루 12/16 ~ 17이 목공 끝나는 날(12/16)과 겹침"""
    got = check_days(
        "floor", date(2026, 12, 16), date(2026, 12, 17), [MOK, FLO, DOB], frozenset(), work=True
    )
    assert got == ("overlap", "mokgong")


def test_floor_between_mokgong_and_dobae_is_ok():
    got = check_days(
        "floor", date(2026, 12, 17), date(2026, 12, 18), [MOK, FLO, DOB], frozenset(), work=True
    )
    assert got == ("ok", None)


def test_floor_after_dobae_breaks_order():
    """마루가 도배 뒤로 가면 겹치지 않아도 순서가 어긋나요(알리기만)"""
    got = check_days(
        "floor", date(2026, 12, 23), date(2026, 12, 24), [MOK, FLO, DOB], frozenset(), work=True
    )
    assert got == ("order", "dobae")


def test_floor_touching_dobae_start_overlaps():
    got = check_days(
        "floor", date(2026, 12, 20), date(2026, 12, 21), [MOK, FLO, DOB], frozenset(), work=True
    )
    assert got == ("overlap", "dobae")


def test_order_conflicts_three_trades():
    ok = [
        Dated("mokgong", date(2026, 12, 14), date(2026, 12, 16)),
        Dated("floor", date(2026, 12, 17), date(2026, 12, 18)),
        Dated("dobae", date(2026, 12, 21), date(2026, 12, 22)),
    ]
    assert order_conflicts(ok, ORDER) == []
    bad = [ok[0], Dated("floor", date(2026, 12, 16), date(2026, 12, 17)), ok[2]]
    assert order_conflicts(bad, ORDER) == [("mokgong", "floor")]
