"""타일 표준견적서와 예상 공정표. 할 곳은 현관 바닥 · 주방 벽 · 베란다 바닥이다.

금액은 원 정수이고 반올림은 won() 한 곳에서만 한다. 면적은 소수 한 자리, 품은 0.5 단위로 올린다.
실측 전이라 할 곳 면적은 전용면적에서 가정 비율로 추정하고, 그 가정은 결과의 assumptions에 남긴다.
타일 크기 · 붙이는 방법은 고객에게 묻지 않고 할 곳마다 흔한 것으로 정한다(바닥 600각 · 벽 300×600 압착).
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.calc.common import COUNTED, AreaBasis, Line, Step, half_days, half_up, m2, won

Item = Literal["entry", "kitchen_wall", "balcony"]
ITEMS: tuple[Item, ...] = ("entry", "kitchen_wall", "balcony")
ITEM_NAME: dict[str, str] = {
    "entry": "현관 바닥",
    "kitchen_wall": "주방 벽",
    "balcony": "베란다 바닥",
}
WALL: frozenset[str] = frozenset({"kitchen_wall"})  # 벽에 붙이는 할 곳 (나머지는 바닥)


@dataclass(frozen=True)
class TilePrices:
    """계산에 쓰는 기준 단가와 가정값 한 벌. refprice가 버전별로 만들어 넘긴다. 면은 floor · wall."""

    version: str
    lay: dict[str, int]  # 붙이기 원/㎡ (재료 제외, 줄눈 포함), 면별
    mat: dict[str, int]  # 타일 · 붙임 재료 원/㎡, 면별
    mat_ratio: Decimal  # 타일 소요량 ㎡/㎡ (할증 포함)
    md: dict[str, Decimal]  # 타일공 품 인/㎡, 면별
    share: dict[str, Decimal]  # 할 곳 면적 = 전용면적 × 이 비율 (가정값)
    supply_per_exclusive: Decimal  # 공급 → 전용 환산 (가정값)
    crew: int  # 하루 들어가는 타일공 수 (가정값)
    vat_rate: Decimal
    sources: dict[str, str]  # 줄 키(면 · 줄 종류) → 출처 문구


@dataclass(frozen=True)
class TileInput:
    area_m2: Decimal
    area_basis: AreaBasis
    items: tuple[Item, ...]
    occupied: bool


@dataclass(frozen=True)
class TileQuote:
    version: str
    areas: dict[str, Decimal]  # 할 곳 → ㎡
    lines: list[Line]
    subtotal: int
    vat: int
    total: int
    man_days: Decimal  # 타일공 품
    steps: list[Step]
    days: Decimal
    assumptions: list[str]


def _later(key: str, name: str, src: str) -> Line:
    return Line(key, name, None, "식", None, None, "after_visit", src, "none")


def quote(inp: TileInput, p: TilePrices) -> TileQuote:
    if inp.area_m2 <= 0:
        raise ValueError("면적은 0보다 커야 해요")
    items = [i for i in ITEMS if i in set(inp.items)]
    if not items or not set(inp.items) <= set(ITEMS):
        raise ValueError("타일 할 곳을 하나 이상 골라야 해요")
    src = p.sources
    if inp.area_basis == "supply":
        exclusive = m2(inp.area_m2 / p.supply_per_exclusive)
    else:
        exclusive = inp.area_m2

    lines: list[Line] = []
    areas: dict[str, Decimal] = {}
    md = Decimal(0)
    for it in items:
        face = "wall" if it in WALL else "floor"
        area = m2(exclusive * p.share[it])
        mat = m2(area * p.mat_ratio)
        areas[it] = area
        md += area * p.md[face]
        name = ITEM_NAME[it]
        lines += [
            Line(
                it,
                f"{name} 타일 붙이기",
                area,
                "㎡",
                p.lay[face],
                won(area * p.lay[face]),
                "included",
                src[face],
            ),
            Line(
                f"{it}_mat",
                f"{name} 타일 자재",
                mat,
                "㎡",
                p.mat[face],
                won(mat * p.mat[face]),
                "included",
                src[f"{face}_mat"],
                "assumed",
            ),
        ]
    lines.append(_later("remove_tile", "기존 타일 철거 · 바탕 정리", src["none"]))
    if "balcony" in items:
        lines.append(_later("waterproof", "베란다 방수", src["none"]))
    lines.append(_later("waste", "폐기물 처리", src["none"]))
    if inp.occupied:
        lines.append(_later("moving", "짐 이동 · 보양", src["none"]))

    subtotal = sum(ln.amount for ln in lines if ln.state in COUNTED and ln.amount is not None)
    vat = won(Decimal(subtotal) * p.vat_rate)

    steps = [Step("prep", "짐 정리 · 보양", 1)] if inp.occupied else []
    steps += [
        Step("remove", "철거 · 바탕 정리", 1),
        Step("lay", "타일 붙이기", half_days(md, p.crew)),
        Step("grout", "줄눈 · 굳히기", 1),
        Step("finish", "정리 · 청소", 1),
    ]
    days = Decimal(sum(s.half_days for s in steps)) / 2

    assumptions = []
    if inp.area_basis == "supply":
        assumptions.append(f"전용면적은 공급면적 ÷ {p.supply_per_exclusive}로 환산했어요.")
    assumptions += [
        "할 곳 면적은 전용면적에서 팀 가정 비율로 잡았어요. 실측 때 다시 재요.",
        (
            "바닥은 600각, 벽은 300×600 타일을 압착으로 붙이는 표준 품(재료 제외)이고, "
            "타일 자재값은 공공 가격이 없어 팀 가정값이에요."
        ),
        "기존 타일을 떼는지 · 위에 덧붙이는지는 실측 때 바탕을 보고 정해요.",
    ]
    if "balcony" in items:
        assumptions.append("베란다는 물이 닿는 곳이라 방수가 필요한지 실측 때 정해요.")
    assumptions.append(f"하루 타일공 {p.crew}명이 들어가는 것으로 기간을 잡았어요.")

    return TileQuote(
        version=p.version,
        areas=areas,
        lines=lines,
        subtotal=subtotal,
        vat=vat,
        total=subtotal + vat,
        man_days=half_up(md),
        steps=steps,
        days=days,
        assumptions=assumptions,
    )
