"""표준견적서 비교 기준(2026-11-26 팀 결정): 업체 견적서 235건 시장 단가 견적 금액.

가견적 · 실측 견적서 · 업체 목록이 '표준견적서보다 몇 %'를 말할 때, 화면이 보여 주는 표준견적서(시장 단가)와
같은 금액을 기준으로 써요. 공공 기준 표준견적서(calc.dobae · mokgong)는 가견적 수량을 세는 데만 남아요.
부분 공사(2026-11-30)도 시장 단가예요: 집 전체 견적에 고른 공간 몫(평면도 20곳 공간 몫 표) · 면 몫을 곱해요.
"""

from decimal import Decimal

from app.calc import market_quote
from app.calc.space_share import SPACE_SHARE_2026_11, rooms_in, share_of
from app.refprice import floor_book, market_book
from app.refprice.book import MOKGONG_2026H2

BOOK = market_quote.Book(
    market_book.VERSION,
    market_book.QUOTES,
    {**market_book.ITEMS, **floor_book.ITEMS},
    {**market_book.COEF, **floor_book.COEF},
)

# 고객이 고른 목공 할 곳 → 시장 단가 목공 선택 항목(몰딩 · 걸레받이는 기본 줄에 늘 있어요)
MOK_OPTIONS = {"door": "doors", "flatten": "board"}


def mok_options(items: list[str] | None) -> frozenset[str] | None:
    """고른 목공 할 곳 → 켤 선택 항목. 모르면(None) 235건에서 흔한 것"""
    if items is None:
        return None
    return frozenset(MOK_OPTIONS[x] for x in items if x in MOK_OPTIONS)


def mok_base(items: list[str] | None) -> dict[str, bool]:
    """고른 목공 할 곳 → 몰딩 · 걸레받이 줄을 넣을지. 모르면(None) 둘 다"""
    if items is None:
        return {"molding": True, "skirting": True}
    return {"molding": "molding" in items, "skirting": "base" in items}


# 시장 단가 견적(235건)으로 셀 수 있는 공정. 새 공정은 시장 단가 자료가 생기면 여기에 더해요
MARKET_TRADES = ("dobae", "mokgong")
# 마루(강마루): 바닥 참고 금액(floor_book)과 같은 시장 단가 계산
# 데코타일은 시장 실견적이 없어 기존 표준견적서 금액을 써요
FLOOR_MARKET: dict[str, market_quote.Floor] = {"floor": "kang"}


def partial_input(
    dobae_scope: str | None,
    dobae_spaces: list[str] | tuple[str, ...] = (),
    dobae_faces: list[str] | tuple[str, ...] = (),
    mok_scope: str | None = None,
    mok_spaces: list[str] | tuple[str, ...] = (),
) -> dict:
    """부분 공사 → 시장 단가 견적 입력(고른 공간 몫 · 도배 면 · 목공 방문 수). 전체 공사면 빈 dict"""
    out: dict = {}
    if (dobae_scope or "full") == "partial" and dobae_spaces:
        out["dobae_share"] = share_of(dobae_spaces, SPACE_SHARE_2026_11)
        out["dobae_faces"] = frozenset(dobae_faces) or market_quote.FULL_FACES
    if (mok_scope or "full") == "partial" and mok_spaces:
        out["mok_share"] = share_of(mok_spaces, SPACE_SHARE_2026_11)
        out["mok_doors"] = rooms_in(mok_spaces)
    return out


_DOBAE_PART = ("dobae_share", "dobae_faces")
_MOK_PART = ("mok_share", "mok_doors")


def trade_input(
    trade: str, grade: str | None, mok_items: list[str] | None, part: dict | None = None
) -> dict:
    """그 공정 하나만 하는 시장 단가 견적의 공정 입력(가견적 % 기준 · 공정 탭 표준견적서가 같은 값).
    part는 partial_input 결과(부분 공사면 그 공정 몫만 넣어요)"""
    if trade in FLOOR_MARKET:
        return {"dobae": False, "mokgong": False, "floor": FLOOR_MARKET[trade]}
    mok = trade == "mokgong"
    keys = _MOK_PART if mok else _DOBAE_PART
    return {
        "dobae": trade == "dobae",
        "mokgong": mok,
        "wallpaper": "hapji" if grade == "economy" else "silk",
        "options": mok_options(mok_items) if mok else None,
        **(mok_base(mok_items) if mok else {}),
        **{k: v for k, v in (part or {}).items() if k in keys},
    }


def screen_market(
    trades: set[str], dobae_scope: str | None = None, mokgong_scope: str | None = None
) -> bool:
    """화면 표준견적서가 시장 단가 견적인지(quote.service market_of · market_parts_of와 같은 조건).
    시장 단가가 있는 공정이 하나라도 있으면 시장 단가예요(2026-12-01, 목공 · 마루만 하는 공사도).
    부분 공사도 공간 몫으로 세서 시장 단가(2026-11-30). 화면 · 가견적 · 견적서 '표준견적서보다 몇 %'는 같은 금액을 봐요"""
    return any(t in MARKET_TRADES or t in FLOOR_MARKET for t in trades)


def basis_total(
    trade: str,
    area_m2: Decimal | str,
    area_basis: str,
    grade: str | None,
    scope: str | None,
    mok_items: list[str] | None = None,
    part: dict | None = None,
    deco: bool = False,
) -> int | None:
    """그 공정 하나의 시장 단가 견적 합계(부가세 포함). 시장 단가가 없는 공정이면 None.
    목공은 고른 목공 할 곳(mok_items)만 선택 항목으로 켜요. 부분 공사는 part(공간 몫)로 세요.
    마루가 데코타일이면(deco) None"""
    if deco or (trade not in MARKET_TRADES and trade not in FLOOR_MARKET):
        return None
    return _quote(trade, area_m2, area_basis, grade, mok_items, part).total


def _quote(
    trade: str,
    area_m2: Decimal | str,
    area_basis: str,
    grade: str | None,
    mok_items: list[str] | None,
    part: dict | None,
) -> market_quote.Quote:
    k = MOKGONG_2026H2.supply_per_exclusive if area_basis == "exclusive" else None
    py = market_quote.pyeong_from_m2(Decimal(str(area_m2)), k)
    rooms, baths = market_quote.default_rooms(py)
    inp = market_quote.Input(py, rooms, baths, **trade_input(trade, grade, mok_items, part))
    return market_quote.build(inp, BOOK)


def item_code(item: str) -> str:
    """시장 단가 품목 → 업체 v3 단가 줄 코드('312-basic' → '312')"""
    return item.split("-", 1)[0]


def mok_quantities(
    area_m2: Decimal | str,
    area_basis: str,
    mok_items: list[str] | None,
    part: dict | None = None,
) -> dict[str, Decimal]:
    """목공 가견적 v3 수량: 표준견적서(시장 단가 견적)와 같은 계산의 목공 줄 수량을 품목 코드별로.
    고르지 않은 할 곳의 줄은 없어요(업체 단가 x 이 수량 = 목공 가견적)"""
    q = _quote("mokgong", area_m2, area_basis, None, mok_items, part)
    out: dict[str, Decimal] = {}
    for t in q.trades:
        for ln in t.lines:
            code = item_code(ln.item)
            out[code] = out.get(code, Decimal(0)) + ln.qty
    return out
