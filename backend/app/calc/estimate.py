"""가견적: 업체가 확인한 단가 × 이 집 표준견적서 수량.

- 수량은 표준견적서 줄 수량을 그대로 쓴다. 합계에 들어가는 줄(포함 · 따로 계산)만 본다.
  실측 후 줄(철거 · 폐기물 · 짐 이동)은 업체 단가를 받지 않으니 처음부터 보지 않는다.
- 업체 단가는 부가세 빼고 적는다. '다른 줄에 포함'(included_in) 줄은 0원이다.
- 업체 단가가 없는 줄은 빼고 missing에 남긴다. 단가를 받는 표준 행이 아닌 줄(짐 있는 집 할증처럼
  수량이 없는 줄)은 left_out에 남긴다.
- 부가세는 공급가에 한 번만 붙인다(common.with_vat). 면세 업체는 0원.
- v3(dobae_v3, 1201~1208, dev-06): 업체 단가 × 계산 엔진 수량(QtyV3: 공급 평 · 벽지 평 · 품).
  받는 법은 단가 · 다른 줄에 포함(0원) · 빼기. 간이 · 면세 업체는 부가세 0(L02).
  표준견적서에 없는 줄(퍼티 · 식대 · 운송비)은 비교 %에서 뺀다.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.calc.common import COUNTED, Money, with_vat, won
from app.calc.dobae import GRADE_PAPER, QtyV3
from app.calc.quote_diff import percent_vs


@dataclass(frozen=True)
class PriceRow:
    """업체가 단가를 넣는 표준 행 (부가세 빼고, 단위당)"""

    key: str
    name: str
    unit: str


QtyKind = Literal["floor_py", "paper_py", "man_day", "one", "item"]
PriceMode = Literal["price", "included", "excluded"]


@dataclass(frozen=True)
class PriceRowV3(PriceRow):
    """v3 단가표 한 줄. code는 화면 표시값(1201 …)이라 바뀌어도 저장 키는 그대로다(dev-06)."""

    code: str = ""
    qty: QtyKind = "one"  # 이 줄 수량 = QtyV3의 어느 값인지
    grade: str | None = None  # 도배지 줄: 이 벽지(economy 합지 · basic 실크)를 고른 집에만 쓴다
    in_standard: bool = True  # 표준견적서에 같은 일이 있는 줄. 아니면 비교 %에서 뺀다
    must: bool = (
        False  # 목공 할 곳의 대표 줄: 고객이 고른 일인데 '빼기'면 '이 일은 안 해요'(paper_ok False)
    )


# 단위는 refprice.vendor_baseline과 같다(테스트가 본다). 공급 평 = 내 집 평(공급 기준)
V3_ROWS: tuple[PriceRowV3, ...] = (
    PriceRowV3("putty", "퍼티작업", "공급 평", "1201", "floor_py", None, False),
    PriceRowV3("paper_hapji", "합지", "벽지 평", "1203", "paper_py", "economy"),
    PriceRowV3("paper_silk", "실크", "벽지 평", "1204", "paper_py", "basic"),
    PriceRowV3("material", "부자재", "공급 평", "1205", "floor_py"),
    PriceRowV3("labor", "인건비", "품", "1206", "man_day"),
    PriceRowV3("meal", "식대", "품", "1207", "man_day", None, False),
    PriceRowV3("truck", "운송비", "대", "1208", "one", None, False),
)
V3_BY_KEY: dict[str, PriceRowV3] = {r.key: r for r in V3_ROWS}

# 목공 v3(mokgong_v3, #290): 표준견적서(시장 단가 견적 235건) 목공 품목과 한 줄씩 같다.
# 수량은 그 견적의 같은 품목 수량(qty "item" = 품목 코드별 수량), 고르지 않은 할 곳의 줄은 수량이 없다
MOK_V3_ROWS: tuple[PriceRowV3, ...] = (
    PriceRowV3("molding", "2계단 천장 몰딩", "개", "1302", "item", must=True),
    PriceRowV3("skirting", "30mm 걸레받이", "개", "1304", "item", must=True),
    PriceRowV3("labor", "목공 인건비", "품", "1306", "item"),
    PriceRowV3("meal", "식대", "개", "1307", "item"),
    PriceRowV3("material", "부자재 · 장비대", "식", "1305", "item"),
    PriceRowV3("truck", "운송비", "대", "1308", "item"),
    PriceRowV3("door", "ABS 도어", "개", "312", "item", must=True),
    PriceRowV3("door_frame", "목문틀 또는 발포문틀", "개", "313", "item"),
    PriceRowV3("door_casing", "문틀 9mm 문선 조성", "개", "316", "item"),
    PriceRowV3("door_handle", "목문 손잡이", "개", "314", "item"),
    PriceRowV3("door_hinge", "방문 경첩 · 도어스토퍼", "개", "315", "item"),
    PriceRowV3("door_labor", "실내문 인건비", "품", "319", "item"),
    PriceRowV3("door_material", "문 부자재 · 장비대", "식", "317", "item"),
    PriceRowV3("door_truck", "문 운송비", "대", "320", "item"),
    PriceRowV3("gypsum", "석고보드 9.5T", "장", "1317", "item", must=True),
    PriceRowV3("lumber", "각재", "단", "1327", "item"),
    PriceRowV3("mdf", "MDF 9mm", "장", "1322", "item"),
    PriceRowV3("plywood", "합판 9mm", "장", "1324", "item"),
    PriceRowV3("two_by_four", "투바이포", "단", "1328", "item"),
)
MOK_V3_BY_KEY: dict[str, PriceRowV3] = {r.key: r for r in MOK_V3_ROWS}
# 공정 → v3 단가 줄 (rows_ver 이름은 vendor.models.ROWS_VERS)
V3_ROWS_OF: dict[str, tuple[PriceRowV3, ...]] = {"dobae": V3_ROWS, "mokgong": MOK_V3_ROWS}

# 공정별로 업체 단가를 받는 표준 행. 키는 계산 엔진 줄 키와 같고, 도배지만 등급마다 따로 받는다
PRICE_ROWS: dict[str, tuple[PriceRow, ...]] = {
    "dobae": (
        PriceRow("wall", "벽 도배 시공 (풀 포함)", "㎡"),
        PriceRow("ceiling", "천장 도배 시공 (풀 포함)", "㎡"),
        *(PriceRow(f"paper_{g}", f"도배지 ({GRADE_PAPER[g]})", "㎡") for g in ("basic", "economy")),
        PriceRow("primer", "초배지", "㎡"),
    ),
    "mokgong": (
        PriceRow("frame", "천장 평탄화 · 경량천장틀", "㎡"),
        PriceRow("board", "천장 평탄화 · 석고보드 1겹", "㎡"),
        PriceRow("ceiling_mat", "천장틀 · 석고보드 자재", "㎡"),
        PriceRow("door", "방문 교체 (문틀 · 문짝)", "개"),
        PriceRow("casing", "문선 설치 (문 둘레 양면)", "m"),
        PriceRow("door_mat", "방문 자재 (ABS 문틀 · 문짝 · 문선)", "개"),
        PriceRow("molding", "천장 몰딩 설치", "m"),
        PriceRow("molding_mat", "몰딩 자재", "m"),
        PriceRow("base", "걸레받이 설치 (MDF)", "m"),
        PriceRow("base_mat", "걸레받이 자재", "m"),
    ),
    "floor": (
        PriceRow("maru", "강마루 (자재 · 시공)", "평"),
        PriceRow("labor", "인건비", "품"),
        PriceRow("meal", "식대", "품"),
        PriceRow("ship", "운송비", "대"),
        PriceRow("deco", "데코타일 깔기", "㎡"),
        PriceRow("deco_mat", "데코타일 자재", "㎡"),
    ),
    "tile": (
        PriceRow("entry", "현관 바닥 타일 붙이기", "㎡"),
        PriceRow("entry_mat", "현관 바닥 타일 자재", "㎡"),
        PriceRow("kitchen_wall", "주방 벽 타일 붙이기", "㎡"),
        PriceRow("kitchen_wall_mat", "주방 벽 타일 자재", "㎡"),
        PriceRow("balcony", "베란다 바닥 타일 붙이기", "㎡"),
        PriceRow("balcony_mat", "베란다 바닥 타일 자재", "㎡"),
    ),
    "dobae_v3": V3_ROWS,
}
PRICE_KEYS: dict[str, tuple[str, ...]] = {
    t: tuple(r.key for r in rows) for t, rows in PRICE_ROWS.items()
}


def price_key(line_key: str, grade: str | None) -> str:
    """표준견적서 줄 키 → 업체 단가 키. 도배지는 고객이 고른 등급의 단가를 쓴다."""
    return f"paper_{grade}" if line_key == "paper" and grade else line_key


@dataclass(frozen=True)
class StdLine:
    """표준견적서 줄에서 가견적에 쓰는 것"""

    key: str
    qty: Decimal | None
    state: str


@dataclass(frozen=True)
class VendorPrice:
    """업체 단가 한 줄: 단가(원, 부가세 빼고) 또는 다른 줄에 포함"""

    unit_price: int | None = None
    included_in: str | None = None

    def __post_init__(self) -> None:
        if (self.unit_price is None) == (self.included_in is None):
            raise ValueError("단가와 '다른 줄에 포함' 중 하나만 있어야 해요")
        if self.unit_price is not None and self.unit_price < 0:
            raise ValueError("단가는 0 이상이어야 해요")


@dataclass(frozen=True)
class EstimateLine:
    key: str  # 표준견적서 줄 키
    price_key: str  # 업체 단가 키 (도배지는 paper_basic · paper_economy)
    qty: Decimal
    unit_price: int | None  # 다른 줄에 포함이면 None
    included_in: str | None
    amount: int


@dataclass(frozen=True)
class Estimate:
    lines: tuple[EstimateLine, ...]
    supply: int
    vat: int
    total: int
    missing: tuple[str, ...]  # 업체 단가가 없어 뺀 표준 행
    left_out: tuple[str, ...]  # 업체 단가를 받지 않는 줄이라 뺀 것


def estimate(
    lines: Sequence[StdLine],
    prices: Mapping[str, VendorPrice],
    *,
    trade: str,
    grade: str | None = None,
    exempt: bool = False,
) -> Estimate:
    keys = PRICE_KEYS[trade]
    # 포함 대상은 이번 집에서 수량과 직접 단가로 실제 계산하는 줄이어야 한다.
    priced_keys = {
        price_key(ln.key, grade)
        for ln in lines
        if ln.state in COUNTED
        and ln.qty is not None
        and ln.qty > 0
        and price_key(ln.key, grade) in keys
        and (vp := prices.get(price_key(ln.key, grade))) is not None
        and vp.unit_price is not None
    }
    out: list[EstimateLine] = []
    missing: list[str] = []
    left_out: list[str] = []
    for ln in lines:
        if ln.state not in COUNTED:
            continue
        pk = price_key(ln.key, grade)
        if pk not in keys or ln.qty is None:
            left_out.append(ln.key)
            continue
        vp = prices.get(pk)
        if vp is None:
            missing.append(ln.key)
        elif vp.included_in is not None:
            if vp.included_in in priced_keys:
                out.append(EstimateLine(ln.key, pk, ln.qty, None, vp.included_in, 0))
            else:
                missing.append(ln.key)
        else:
            amount = won(ln.qty * vp.unit_price)
            out.append(EstimateLine(ln.key, pk, ln.qty, vp.unit_price, None, amount))
    supply = sum(x.amount for x in out)
    money = Money(supply, 0, supply) if exempt else with_vat(supply)
    return Estimate(
        tuple(out), money.supply, money.vat, money.total, tuple(missing), tuple(left_out)
    )


# ---- 가견적 v3 (dobae_v3, 1201~1208) ----


@dataclass(frozen=True)
class PriceV3:
    """업체 v3 단가 한 줄: 받는 법 + 단가(원, 부가세 빼고) · 포함 대상"""

    mode: PriceMode
    unit_price: int | None = None
    included_in: str | None = None

    def __post_init__(self) -> None:
        if (self.mode == "price") != (self.unit_price is not None):
            raise ValueError("단가 줄에만 단가가 있어야 해요")
        if (self.mode == "included") != (self.included_in is not None):
            raise ValueError("'다른 줄에 포함' 줄에만 포함 대상이 있어야 해요")
        if self.unit_price is not None and self.unit_price < 0:
            raise ValueError("단가는 0 이상이어야 해요")


@dataclass(frozen=True)
class EstimateV3Line:
    row: PriceRowV3
    qty: Decimal
    mode: PriceMode
    unit_price: int | None
    included_in: str | None
    amount: int  # 포함 · 빼기 줄은 0


@dataclass(frozen=True)
class EstimateV3:
    grade: str | None  # 도배 벽지(목공은 없음)
    lines: tuple[EstimateV3Line, ...]
    supply: int
    vat: int
    total: int  # 고객이 낼 금액 (부가세 포함, 간이 · 면세는 공급가 그대로)
    compare_total: int  # 표준견적서에 있는 줄만 더한 금액(같은 부가세 방식). 비교 %에 쓴다
    vs_standard_pct: Decimal | None  # 표준견적서 대비 % (표준이 없으면 비움)
    paper_ok: bool  # 고른 벽지 줄 · 고른 목공 일의 대표 줄이 '빼기'가 아님 (빼기면 '이 벽지 · 일은 안 해요')
    included_ok: bool = True  # '다른 줄에 포함' 줄의 대상이 이 집 가견적에서 값을 받는 줄임 (아니면 가견적을 못 만든다)


QtyOf = QtyV3 | Mapping[str, Decimal]  # 도배: 공급 평 · 벽지 평 · 품, 목공: 품목 코드별 수량


def qty_of(row: PriceRowV3, q: QtyOf) -> Decimal:
    if row.qty == "item":
        return q.get(row.code, Decimal(0)) if isinstance(q, Mapping) else Decimal(0)
    assert isinstance(q, QtyV3)
    return {"floor_py": q.floor_py, "paper_py": q.paper_py, "man_day": q.man_day}.get(
        row.qty, Decimal(1)
    )


def row_amount(row: PriceRowV3, vp: PriceV3 | None, q: QtyOf) -> tuple[Decimal, int]:
    """한 줄의 (수량, 금액). 단가 줄만 단가 × 수량, 포함 · 빼기 · 아직 안 넣은 줄은 0원.
    업체 단가표 '공급 69.4㎡ 집이면' 열(D02)도 이 값이다."""
    n = qty_of(row, q)
    return n, (won(n * vp.unit_price) if vp is not None and vp.unit_price is not None else 0)


def estimate_v3(
    prices: Mapping[str, PriceV3],
    qty: QtyOf,
    *,
    grade: str | None,
    exempt: bool = False,
    standard_total: int | None = None,
    whole: bool = False,
    rows: Sequence[PriceRowV3] = V3_ROWS,
) -> EstimateV3:
    """업체 v3 단가 × 계산 엔진 수량. 도배지는 고른 벽지 줄만, 단가가 없는 줄은 '빼기'로 본다.
    exempt면(간이 · 면세, L02) 부가세 0. 비교 %는 표준견적서에 없는 줄을 빼고 센다.
    whole이면(기준이 시장 단가 견적, 2026-11-26) 그 견적도 퍼티 · 식대 · 운송비를 넣고 세서 가견적 전체로 견줘요.
    목공(rows=MOK_V3_ROWS)은 qty가 품목 코드별 수량이고, 수량이 없는 줄(고르지 않은 할 곳)은 뺀다.
    '다른 줄에 포함' 줄의 대상이 이 집에서 값을 받지 않으면(고르지 않은 벽지 · 일) included_ok False."""
    out: list[EstimateV3Line] = []
    for row in rows:
        if row.grade is not None and row.grade != grade:
            continue
        if row.qty == "item" and row.code not in qty:
            continue
        vp = prices.get(row.key) or PriceV3("excluded")
        n, amount = row_amount(row, vp, qty)
        out.append(EstimateV3Line(row, n, vp.mode, vp.unit_price, vp.included_in, amount))
    supply = sum(x.amount for x in out)
    money = Money(supply, 0, supply) if exempt else with_vat(supply)
    same = sum(x.amount for x in out if x.row.in_standard)
    compare = money.total if whole else same if exempt else with_vat(same).total
    pct = percent_vs(compare, standard_total) if standard_total else None
    paper_ok = all(x.mode != "excluded" for x in out if x.row.grade is not None or x.row.must)
    # 포함 대상이 고르지 않은 벽지 · 목공 일이라 이 집 줄에 없거나 수량이 0이면 그 값이 어디에도 안 들어가요
    priced = {x.row.key for x in out if x.mode == "price" and x.qty > 0}
    included_ok = all(x.included_in in priced for x in out if x.mode == "included" and x.qty > 0)
    return EstimateV3(
        grade, tuple(out), money.supply, money.vat, money.total, compare, pct, paper_ok, included_ok
    )
