"""바닥(강마루 · 장판) 시장 단가 견적. 단가 · 계수는 실견적 원본 줄에서 다시 세어 맞춰 본다."""

import csv
import statistics
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from app.calc import market_quote as mq
from app.refprice import floor_book, market_book
from app.refprice.market_basis import BOOK

SRC = Path(__file__).resolve().parents[2] / "data/market_quotes/seoul12_2026/floor_lines.csv"


def _q(floor="kang", py=32, **kw):
    kw = {"dobae": False, "mokgong": False, **kw}
    return mq.build(mq.Input(Decimal(str(py)), 3, 2, floor=floor, **kw), BOOK)


def _num(x):
    try:
        return float(x)
    except ValueError:
        return 0.0


def _kind(r):
    if r["종류"] == "kang":
        return "kang"
    t = _num(r["두께T"])
    return "sheet22" if t <= 2.2 else "sheet32" if t <= 3.2 else "sheet50"


def _quotes():
    by = defaultdict(list)
    with SRC.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            by[r["글ID"]].append(r)
    for rows in by.values():
        mat = [r for r in rows if r["분류"] == "mat" and r["고름"] == "chosen"]
        if len(mat) == 1 and mat[0]["종류"] in ("kang", "sheet"):
            labor = [r for r in rows if r["분류"] == "labor" and r["고름"] == "chosen"]
            yield _kind(mat[0]), mat[0], labor[0] if labor else None


def test_book_values_come_from_the_quotes():
    price, ratio, crew, labor = defaultdict(list), defaultdict(list), [], []
    for k, r, w in _quotes():
        price[k].append(_num(r["단가_숫자"]))
        py, qty = _num(r["제목평형"]), _num(r["수량_숫자"])
        if py and qty:
            ratio["바닥_강마루" if k == "kang" else "바닥_장판"].append(qty / py)
        if w:
            labor.append(_num(w["단가_숫자"]))
            if py:
                crew.append(_num(w["수량_숫자"]) / py)
    for k, v in price.items():
        it = floor_book.ITEMS[f"1101-{k}"]
        lo, mid, hi = statistics.quantiles(v, n=4)
        assert (it["p25"], it["price"], it["p75"], it["n"]) == (lo, mid, hi, len(v))
    assert statistics.median(labor) == floor_book.ITEMS["1109"]["price"] == 300000
    assert len(labor) == floor_book.ITEMS["1109"]["n"] == sum(map(len, price.values()))
    for k, v in ratio.items():
        assert abs(statistics.median(v) - floor_book.COEF[k]) < 0.005
    assert abs(statistics.median(crew) - floor_book.COEF["품_바닥"]) < 0.001


def test_kang_lines_and_total():
    q = _q("kang", 32)
    by = {ln.item: ln for ln in q.trades[0].lines}
    assert q.trades[0].key == "floor" and len(q.trades) == 1
    mat = by["1101-kang"]
    assert (mat.qty, mat.unit, mat.unit_price, mat.amount) == (Decimal(29), "평", 120000, 3480000)
    assert "32평 × 0.9 = 29평" in mat.qty_why and "235건 중 155건" in mat.price_why
    assert (by["1109"].qty, by["1109"].amount) == (Decimal("2.0"), 600000)  # 1.536품 → 2품
    assert (by["1110"].amount, by["1111"].amount) == (30000, 30000)
    assert q.net == 4140000
    ovh = sum(mq.won(Decimal(q.net) * r) for _k, _n, r in mq.RATES)
    assert q.supply == (q.net + ovh) // 10000 * 10000 and q.total == q.supply + q.vat
    assert q.vat == q.supply // 10


@pytest.mark.parametrize(
    ("floor", "qty", "price"),
    [("sheet22", 28, 65000), ("sheet32", 28, 95000), ("sheet50", 28, 125000)],
)
def test_sheet_uses_its_own_quantity_and_price(floor, qty, price):
    mat = _q(floor, 32).trades[0].lines[0]
    assert (mat.qty, mat.unit_price, mat.amount) == (Decimal(qty), price, qty * price)


@pytest.mark.parametrize(
    ("py", "crew"), [(8, "1"), (20, "1"), (24, "1.5"), (32, "2.0"), (45, "2.5")]
)
def test_crew_is_half_steps_and_at_least_one(py, crew):
    by = {ln.item: ln for ln in _q(py=py).trades[0].lines}
    assert by["1109"].qty == by["1110"].qty == Decimal(crew)


def test_floor_does_not_change_the_other_trades():
    base = {"dobae": True, "mokgong": True}
    plain = mq.build(mq.Input(Decimal(32), 3, 2), BOOK)
    assert [t.key for t in plain.trades] == ["dobae", "mokgong"]
    both = _q("kang", 32, **base)
    assert [t.lines for t in both.trades[:2]] == [t.lines for t in plain.trades]
    assert both.total == plain.total + _q("kang", 32).total
    assert [o.delta for o in both.options] == [o.delta for o in plain.options]


def test_bad_input():
    with pytest.raises(ValueError, match="바닥재"):
        _q("decotile")
    with pytest.raises(ValueError, match="하나는"):
        _q(None)
    with pytest.raises(ValueError, match="평형"):
        _q("kang", 0)


def test_floor_items_do_not_overwrite_the_market_book():
    assert not set(floor_book.ITEMS) & set(market_book.ITEMS)
    assert not set(floor_book.COEF) & set(market_book.COEF)
    assert not {"1101-wood", "1101-decotile", "1101-ganghwa"} & set(BOOK.items)
