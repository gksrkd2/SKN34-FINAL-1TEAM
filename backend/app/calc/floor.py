"""마루 표준견적서와 예상 공정표. 자재는 강마루 · 데코타일 중 하나다.

- 강마루: 시장 실견적(서울12호 2026) 중앙값. 평당 단가(자재 · 시공, 강마루 줄 155건) × 평 + 인건비 · 식대 · 운송비(각 225건),
  보양은 업체가 서비스로 넣는 경우가 많아 '묶음 포함'. 수량 = 평형 × 비율, 품 = 평형 × 비율.
- 데코타일: 시장 자료가 없어 표준일위대가 품(재료 제외) + 자재 팀 가정값.

금액은 원 정수이고 반올림은 won() 한 곳에서만 한다. 면적 · 평은 소수 한 자리, 품은 0.5 단위로 올린다.
실측 전이라 까는 면적은 평형 · 전용면적에서 가정 비율로 추정하고, 그 가정은 결과의 assumptions에 남긴다.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.calc.common import (
    COUNTED,
    PYEONG_M2,
    AreaBasis,
    Line,
    Step,
    half_days,
    half_up,
    m2,
    won,
)

Kind = Literal["maru", "deco"]
KINDS: tuple[Kind, ...] = ("maru", "deco")
KIND_NAME: dict[str, str] = {"maru": "강마루", "deco": "데코타일"}


@dataclass(frozen=True)
class MarketFloor:
    """시장 실견적 중앙값 한 벌 (평 = 공급 평형)"""

    per_py: int  # 평당 단가 원 (자재 · 시공)
    qty_per_py: Decimal  # 까는 평 = 공급 평형 × 이 비율
    md_per_py: Decimal  # 인건비 품 = 공급 평형 × 이 비율
    labor: int  # 인건비 원/품
    meal: int  # 식대 원/품
    ship: int  # 운송비 원/대
    quotes: int  # 근거 견적서 수


@dataclass(frozen=True)
class FloorPrices:
    """계산에 쓰는 기준 단가와 가정값 한 벌. refprice가 버전별로 만들어 넘긴다. 키는 바닥재(Kind)."""

    version: str
    market: dict[str, MarketFloor]  # 시장 실견적으로 세는 바닥재
    lay: dict[str, int]  # 깔기 원/㎡ (재료 제외) — 시장 자료가 없는 바닥재
    mat: dict[str, int]  # 자재 원/㎡ (접착제 포함)
    mat_ratio: dict[str, Decimal]  # 자재 소요량 ㎡/㎡ (할증 포함)
    md: dict[str, Decimal]  # 내장공 품 인/㎡
    supply_per_exclusive: Decimal  # 공급 ↔ 전용 환산 (가정값)
    floor_share: Decimal  # 까는 면적 = 전용면적 × 이 비율 (가정값)
    crew: int  # 하루 들어가는 기사 수 (가정값)
    vat_rate: Decimal
    sources: dict[str, str]  # 줄 키 → 출처 문구


@dataclass(frozen=True)
class FloorInput:
    area_m2: Decimal
    area_basis: AreaBasis
    kind: Kind
    occupied: bool


@dataclass(frozen=True)
class FloorQuote:
    version: str
    kind: Kind
    floor_m2: Decimal  # 까는 면적 (강마루는 까는 평 × 3.3058)
    lines: list[Line]
    subtotal: int
    vat: int
    total: int
    man_days: Decimal  # 기사 품
    steps: list[Step]
    days: Decimal
    assumptions: list[str]


def _later(key: str, name: str, src: str) -> Line:
    return Line(key, name, None, "식", None, None, "after_visit", src, "none")


def _market_lines(k: str, mk: MarketFloor, py: Decimal, src: dict[str, str]):
    """시장 줄: 자재 · 시공(평) · 인건비(품) · 식대 · 운송비, 강마루는 보양(묶음 포함)"""
    name = KIND_NAME[k]
    qty = m2(py * mk.qty_per_py)  # 평, 소수 한 자리
    md = half_up(py * mk.md_per_py)
    md = max(md, Decimal(1))
    lines = [
        Line(
            k,
            f"{name} (자재 · 시공)",
            qty,
            "평",
            mk.per_py,
            won(qty * mk.per_py),
            "included",
            src[k],
            "market",
        ),
        Line(
            "labor",
            "인건비",
            md,
            "품",
            mk.labor,
            won(md * mk.labor),
            "included",
            src["labor"],
            "market",
        ),
        Line(
            "meal", "식대", md, "품", mk.meal, won(md * mk.meal), "included", src["meal"], "market"
        ),
        Line(
            "ship", "운송비", Decimal(1), "대", mk.ship, mk.ship, "included", src["ship"], "market"
        ),
    ]
    if k == "maru":  # 강마루 보양은 업체가 서비스로 넣는 경우가 많아요
        lines.append(
            Line(
                "protect",
                "시공 뒤 바닥 보양",
                None,
                "식",
                None,
                None,
                "bundled",
                src["protect"],
                "none",
            )
        )
    return lines, m2(qty * PYEONG_M2), md


def _public_lines(k: str, p: FloorPrices, exclusive: Decimal, src: dict[str, str]):
    """시장 자료가 없는 바닥재: 표준 품(재료 제외) + 자재 팀 가정값"""
    name = KIND_NAME[k]
    area = m2(exclusive * p.floor_share)
    mat = m2(area * p.mat_ratio[k])
    lines = [
        Line(k, f"{name} 깔기", area, "㎡", p.lay[k], won(area * p.lay[k]), "included", src[k]),
        Line(
            f"{k}_mat",
            f"{name} 자재",
            mat,
            "㎡",
            p.mat[k],
            won(mat * p.mat[k]),
            "included",
            src[f"{k}_mat"],
            "assumed",
        ),
    ]
    return lines, area, half_up(area * p.md[k])


def quote(inp: FloorInput, p: FloorPrices) -> FloorQuote:
    if inp.area_m2 <= 0:
        raise ValueError("면적은 0보다 커야 해요")
    if inp.kind not in KINDS:
        raise ValueError("마루 자재를 골라야 해요")
    k, src, name = inp.kind, p.sources, KIND_NAME[inp.kind]
    if inp.area_basis == "supply":
        supply, exclusive = inp.area_m2, m2(inp.area_m2 / p.supply_per_exclusive)
    else:
        supply, exclusive = m2(inp.area_m2 * p.supply_per_exclusive), inp.area_m2
    py = m2(supply / PYEONG_M2)  # 공급 평형

    mk = p.market.get(k)
    if mk is not None:
        lines, area, md = _market_lines(k, mk, py, src)
    else:
        lines, area, md = _public_lines(k, p, exclusive, src)
    lines += [
        _later("remove_floor", "기존 바닥재 철거", src["none"]),
        _later("level", "바닥 수평 · 들뜬 곳 보수", src["none"]),
        _later("waste", "폐기물 처리", src["none"]),
    ]
    if inp.occupied:
        lines.append(_later("moving", "짐 이동 · 보양", src["none"]))

    subtotal = sum(ln.amount for ln in lines if ln.state in COUNTED and ln.amount is not None)
    vat = won(Decimal(subtotal) * p.vat_rate)

    steps = [Step("prep", "짐 정리 · 보양", 1)] if inp.occupied else []
    steps += [
        Step("remove", "철거 · 바탕 정리", 1),
        Step("lay", f"{name} 깔기", half_days(md, p.crew)),
    ]
    if k == "maru":
        steps.append(Step("cure", "접착제 굳히기 (걷지 않아요)", 2))
    steps.append(Step("finish", "정리 · 청소", 1))
    days = Decimal(sum(s.half_days for s in steps)) / 2

    assumptions = []
    if k == "maru":
        assumptions.append("바닥 보양은 업체가 서비스로 넣는 경우가 많아 묶음 포함으로 뒀어요.")
    if mk is not None:
        if inp.area_basis == "exclusive":
            assumptions.append(f"공급면적은 전용면적 × {p.supply_per_exclusive}로 환산했어요.")
        assumptions += [
            f"{name}은 실제 업체 견적서 {mk.quotes}건의 중앙값이에요. 평당 단가에 자재와 시공이 들어 있어요.",
            f"까는 양은 공급 {py}평의 {int(mk.qty_per_py * 100)}%로 잡았어요. 실측 때 방마다 다시 재요.",
        ]
    else:
        if inp.area_basis == "supply":
            assumptions.append(f"전용면적은 공급면적 ÷ {p.supply_per_exclusive}로 환산했어요.")
        assumptions += [
            (
                f"까는 면적은 전용면적의 {int(p.floor_share * 100)}%로 잡았어요. "
                "욕실 · 현관 · 붙박이 가구 아래는 빼요. 실측 때 방마다 다시 재요."
            ),
            f"{name}은 모은 견적서에 없어 표준 품(재료 제외)과 팀 가정 자재값으로 셌어요.",
        ]
    assumptions.append(
        "기존 바닥재 철거 · 수평 보수는 지금 바닥을 봐야 알 수 있어 실측 후에 정해요."
    )
    if k == "maru":
        assumptions.append("강마루는 접착제가 굳는 하루 동안 걷지 않아요.")
    assumptions.append(f"하루 기사 {p.crew}명이 들어가는 것으로 기간을 잡았어요.")

    return FloorQuote(
        version=p.version,
        kind=k,
        floor_m2=area,
        lines=lines,
        subtotal=subtotal,
        vat=vat,
        total=subtotal + vat,
        man_days=md,
        steps=steps,
        days=days,
        assumptions=assumptions,
    )
