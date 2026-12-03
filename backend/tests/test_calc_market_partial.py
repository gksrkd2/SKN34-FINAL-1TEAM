"""시장 단가 견적의 부분 공사(B안, 2026-11-30): 집 전체 견적 × 고른 공간 몫 · 면 몫.
면적에 따라 느는 줄만 줄고, 운송비 · 최소 1품은 그대로예요. DB 없이 순수 함수만 봐요."""

from decimal import Decimal

import pytest

from app.calc import market_quote as mq
from app.refprice.market_basis import BOOK

PY = Decimal("25.7")
R, B = mq.default_rooms(PY)


def q(**kw) -> mq.Quote:
    return mq.build(mq.Input(PY, R, B, **kw), BOOK)


def qty(x: mq.Quote, item: str) -> Decimal:
    return next(ln.qty for ln in x.trades[0].lines if ln.item == item)


def test_whole_share_equals_full_house():
    assert q(mokgong=False, dobae_share=Decimal(1)).total == q(mokgong=False).total


def test_dobae_share_scales_area_lines_and_keeps_fixed_costs():
    full, part = q(mokgong=False), q(mokgong=False, dobae_share=Decimal("0.21"))
    assert part.total < full.total
    assert qty(part, "1208") == qty(full, "1208") == 1  # 운송비 1대는 그대로
    assert qty(part, "1206") >= 1  # 품은 최소 1품
    assert qty(part, "1201") == Decimal("5.4")  # 25.7평 × 21% = 5.4평
    # 금액이 몫보다 덜 줄어요(고정비 · 최소 품)
    assert part.total > full.total * Decimal("0.21")


def test_wall_only_takes_out_ceiling_share():
    both = q(mokgong=False, dobae_share=Decimal("0.4"))
    wall = q(mokgong=False, dobae_share=Decimal("0.4"), dobae_faces=frozenset({"wall"}))
    ceil = q(mokgong=False, dobae_share=Decimal("0.4"), dobae_faces=frozenset({"ceiling"}))
    assert ceil.total < wall.total < both.total


def test_mokgong_share_and_chosen_doors():
    full = q(dobae=False, options=frozenset({"doors"}))
    part = q(dobae=False, options=frozenset({"doors"}), mok_share=Decimal("0.3"), mok_doors=1)
    assert part.total < full.total and part.doors == 1
    assert qty(part, "1302") < qty(full, "1302")  # 몰딩 길이도 몫만큼
    none = q(dobae=False, options=frozenset({"doors"}), mok_share=Decimal("0.3"), mok_doors=0)
    assert all(ln.group != "doors" for ln in none.trades[0].lines)  # 방이 없으면 방문 줄 없음


@pytest.mark.parametrize("bad", [Decimal(0), Decimal("1.2")])
def test_bad_share(bad):
    with pytest.raises(ValueError):
        q(mokgong=False, dobae_share=bad)
