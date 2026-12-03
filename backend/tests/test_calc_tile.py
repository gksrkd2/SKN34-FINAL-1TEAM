"""타일 계산 엔진. DB · HTTP 없이 순수 함수만 본다."""

from decimal import Decimal

import pytest

from app.calc import tile
from app.refprice.book import TILE_2026H2
from tests.calc_checks import check_quote

P = TILE_2026H2


def q(**kw) -> tile.TileQuote:
    base = {
        "area_m2": Decimal("84.9"),
        "area_basis": "supply",
        "items": tile.ITEMS,
        "occupied": False,
    }
    return tile.quote(tile.TileInput(**(base | kw)), P)


def test_lay_prices_are_standard_labor_times_h2_wages():
    # 타일공 294,379 · 보통인부 172,698 (공구손료 3%) + 줄눈공 212,390, 2026 하반기
    assert P.lay == {"floor": 37_933, "wall": 52_718}


def test_three_spots_32_pyeong_supply():
    r = q()
    # 공급 84.9 ÷ 1.2 = 전용 70.8 → 현관 3% · 주방 벽 5% · 베란다 8%
    assert r.areas == {
        "entry": Decimal("2.1"),
        "kitchen_wall": Decimal("3.5"),
        "balcony": Decimal("5.7"),
    }
    a = {ln.key: ln.amount for ln in r.lines}
    assert a["entry"] == 79_659 and a["entry_mat"] == 55_000  # 2.1 × 37,933 · 2.2 × 25,000
    assert a["kitchen_wall"] == 184_513  # 3.5 × 52,718 (벽 단가)
    assert r.subtotal == 762_090 and r.total == 838_299
    check_quote(r)


@pytest.mark.parametrize("items", [("entry",), ("kitchen_wall",), ("balcony", "entry")])
def test_each_spot_keeps_quote_rules(items):
    for occupied in (False, True):
        r = q(items=items, occupied=occupied)
        check_quote(r)
        later = {ln.key for ln in r.lines if ln.state == "after_visit"}
        want = {"remove_tile", "waste"} | ({"moving"} if occupied else set())
        assert later == want | ({"waterproof"} if "balcony" in items else set())
        # 줄 순서는 고른 순서가 아니라 현관 → 주방 벽 → 베란다
        keys = [ln.key for ln in r.lines if ln.state == "included"]
        assert keys == [k for it in tile.ITEMS if it in items for k in (it, f"{it}_mat")]


def test_bad_input():
    with pytest.raises(ValueError):
        q(items=())
    with pytest.raises(ValueError):
        q(items=("bath",))
    with pytest.raises(ValueError):
        q(area_m2=Decimal(0))
