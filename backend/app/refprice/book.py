"""도배 · 목공 · 마루 · 타일 기준 단가 한 벌 (2026 하반기). 수집 · DB 표는 다음 단계라 지금은 코드에 둔다.

값마다 출처와 적용 시점을 붙이고, 공공 값이 없는 칸은 '팀 가정값'으로 적는다.
견적에는 version을 고정해서 나중에 값이 바뀌어도 만든 때의 기준을 알 수 있게 한다.
"""

from decimal import Decimal

from app.calc.common import won
from app.calc.dobae import DobaePrices
from app.calc.floor import FloorPrices, MarketFloor
from app.calc.mokgong import MokgongPrices
from app.calc.precise_common import SilkPaper
from app.calc.tile import TilePrices
from app.refprice import floor_book

_WAGE_HELPER = 172_698  # 보통인부 2026.9.1 시중노임단가 (대한건설협회)
# 목재창호 설치 여닫이 1.0~3.0㎡ 원/개소: 단가표 재료비 3,294 + 노무비 79,045 (문 자재는 따로)
_DOOR_INSTALL = 82_339

DOBAE_2026H2 = DobaePrices(
    version="2026H2",
    labor_wall=5_993,
    labor_ceiling=8_531,
    labor_ratio=Decimal("0.96"),
    paper={"basic": 3_325, "economy": 1_300},
    primer=242,
    removal=won(Decimal("0.01") * _WAGE_HELPER),
    paper_ratio=Decimal("1.2"),
    primer_wall_ratio=Decimal("1.2"),
    primer_ceiling_ratio=Decimal("0.8"),
    md_wall=Decimal("0.024"),
    md_ceiling=Decimal("0.027") * Decimal("1.3"),
    occupied_output=Decimal("0.85"),
    area_factor={"supply": Decimal("2.5"), "exclusive": Decimal("3.0")},
    ceiling_share=Decimal("0.25"),
    balcony_factor=Decimal("1.08"),
    crew=4,
    vat_rate=Decimal("0.1"),
    sources={
        "wall": "표준시장단가 2026 하반기 · 도배지바름 콘크리트 · 모르타르 벽",
        "ceiling": "표준시장단가 2026 하반기 · 도배지바름 석고 · 합판 천장",
        "paper_basic": "조달청 가격정보 비닐벽지 (2026-10 조회, 실크 대용)",
        "paper_economy": "팀 가정값 (합지는 공공 가격이 없어요)",
        "primer": "조달청 가격정보 초배지 (2026-10 조회) · 소요량 표준품셈",
        "occupied": "표준품셈 · 짐 있는 집 시공량 15% 감산, 노무비에만",
        "removal": "표준품셈 벽지 떼내기 × 2026.9.1 보통인부 노임",
        "none": "공공 단가가 없어 업체 견적에서 확인해요",
    },
)

# 실크벽지 두 종류 평당 자재값. 지금은 업체 도배 견적서 1건(2026-11, 사용자 제공 이미지) 값이고,
# 실견적 자료가 더 모이면 바꾼다. 화면 자재 id(wall-silk-*)로 고른다 (frontend/public/v2/data.json · v2_materials.json)
_SILK_SRC = "업체 도배 견적서 1건 (2026-11) · 실크벽지 평당 자재값"
SILK_2026 = {
    "wall-silk-best": SilkPaper("best", "실크벽지 (LX 베스띠 or 개나리 로하스)", 9_500, _SILK_SRC),
    "wall-silk-diamant": SilkPaper(
        "diamant", "실크벽지 (LX 디아망 or 개나리 프리모)", 15_000, _SILK_SRC
    ),
}
SILK_DEFAULT = "wall-silk-best"

MOKGONG_2026H2 = MokgongPrices(
    version="2026H2",
    molding=8_168,
    molding_mat=3_000,
    molding_ratio=Decimal("1.1"),
    base=3_757,
    base_mat=2_000,
    base_ratio=Decimal("1.04"),
    door_install=_DOOR_INSTALL,
    door_leaf_install=won(Decimal(_DOOR_INSTALL) / 2),
    door_set_mat=260_000,
    door_leaf_mat=150_000,
    casing=2_314,
    casing_per_door=Decimal("10.2"),
    frame=11_054,
    board=12_937,
    ceiling_mat=8_000,
    md_molding=Decimal("0.035"),
    md_base=Decimal(2) / Decimal(165),
    md_door=Decimal("0.313"),
    md_casing=Decimal("0.010"),
    md_frame=Decimal("0.0323"),
    md_board=Decimal(2) / Decimal(45),
    molding_per_py=Decimal("2.4"),
    base_per_py=Decimal("1.8"),
    supply_per_exclusive=Decimal("1.2"),
    flatten_share=Decimal("0.3"),
    crew=2,
    vat_rate=Decimal("0.1"),
    sources={
        "molding": "표준시장단가 2026 하반기 · 몰딩 설치 (재료 제외)",
        "molding_mat": "팀 가정값 (몰딩 자재는 공공 가격이 없어요) · 소요량 표준품셈",
        "base": "표준시장단가 2026 하반기 · 걸레받이 MDF (재료 제외)",
        "base_mat": "팀 가정값 (걸레받이 자재는 공공 가격이 없어요) · 소요량 표준품셈",
        "door_install": "표준시장단가 2026 하반기 · 목재창호 설치 여닫이 1.0~3.0㎡ (재료 제외)",
        "door_leaf_install": "팀 가정값 (문짝만 다는 공공 단가가 없어 목재창호 설치 여닫이의 절반)",
        "casing": "표준시장단가 2026 하반기 · 목재창호 설치 문선 (재료 제외)",
        "door_set_mat": "팀 가정값 (조달청에 목재 · ABS 방문 가격이 없어요) · 문틀 · 문짝 · 문선 · 철물",
        "door_leaf_mat": "팀 가정값 (조달청에 목재 · ABS 방문 가격이 없어요) · 문짝 · 철물",
        "frame": "표준시장단가 2026 하반기 · 경량천장틀 BAR 간격 450 (재료 제외)",
        "board": "표준시장단가 2026 하반기 · 천장 석고판 1겹 (석고판 제외)",
        "ceiling_mat": "팀 가정값 (천장틀 · 석고보드 자재는 공공 가격이 없어요)",
        "none": "공공 단가가 없어 업체 견적에서 확인해요",
    },
)


# 마루: 시장 실견적(서울12호 2026) 중앙값을 floor_book(바닥 참고 금액)에서 그대로 읽어요.
# 강마루 1101-kang. 보양은 서비스. 부가세 별도.
# 데코타일은 모은 견적서에 없어 2026 실내건축 표준일위대가(2026-04-09) 품 인/㎡ × 2026 하반기 노임 + 자재 팀 가정값.
_WAGE_INTERIOR = 258_904  # 내장공 2026 하반기 시중노임단가 (대한건설협회)
_FLOOR_MD = {  # (내장공, 보통인부) 인/㎡
    "deco": (Decimal("0.05"), Decimal("0.025")),  # 수장-01 PVC계 바닥재(타일) 일반
}


def _floor_lay(kind: str) -> int:
    a, b = _FLOOR_MD[kind]
    return won(a * _WAGE_INTERIOR + b * _WAGE_HELPER)


def _market_floor(item: str, coef: str) -> MarketFloor:
    """마루 시장 단가는 바닥 참고 금액과 같은 floor_book 한 곳에서 읽어요"""
    it, c = floor_book.ITEMS, floor_book.COEF
    return MarketFloor(
        per_py=it[item]["price"],
        qty_per_py=Decimal(str(c[coef])),
        md_per_py=Decimal(str(c["품_바닥"])),
        labor=it["1109"]["price"],
        meal=it["1110"]["price"],
        ship=it["1111"]["price"],
        quotes=it[item]["n"],
    )


def _seoul12(item: str) -> str:
    """시장 실견적 줄 출처: 그 줄이 있는 견적서 수(floor_book 원본 집계)를 줄마다 따로 적어요"""
    it = floor_book.ITEMS[item]
    return f"시장 실견적 서울12호 2026 · {it['name']} 줄이 있는 견적서 {it['n']}건 중앙값"


_FLOOR_SRC = "실내건축 표준일위대가 2026 · {} 품 × 2026 하반기 노임 (재료 제외)"
_FLOOR_MAT_SRC = "팀 가정값 (데코타일은 모은 견적서에 없어요) · 소요량 표준일위대가"

FLOOR_2026H2 = FloorPrices(
    version="2026H2-m1",
    market={
        "maru": _market_floor("1101-kang", "바닥_강마루"),
    },
    lay={k: _floor_lay(k) for k in _FLOOR_MD},
    mat={"deco": 14_000},
    mat_ratio={"deco": Decimal("1.05")},
    md={k: v[0] for k, v in _FLOOR_MD.items()},
    supply_per_exclusive=Decimal("1.2"),
    floor_share=Decimal("0.85"),
    crew=2,
    vat_rate=Decimal("0.1"),
    sources={
        "maru": _seoul12("1101-kang"),  # 155건
        "labor": _seoul12("1109"),  # 바닥 인건비 (보조) 225건
        "meal": _seoul12("1110"),  # 225건
        "ship": _seoul12("1111"),  # 225건
        "protect": "시장 실견적 서울12호 2026 · 보양은 업체 서비스가 많아요",
        "deco": _FLOOR_SRC.format("수장-01 PVC계 바닥재(타일)"),
        "deco_mat": _FLOOR_MAT_SRC,
        "none": "공공 단가가 없어 업체 견적에서 확인해요",
    },
)


# 타일: 2026 실내건축 표준일위대가(2026-04-09) 품 인/㎡ × 2026 하반기 노임. 재료는 따로.
# 공구손료는 일위대가와 같이 (타일공 + 보통인부)의 3%, 줄눈공은 따로 더한다
_WAGE_TILE = 294_379  # 타일공 2026 하반기 시중노임단가 (대한건설협회)
_WAGE_GROUT = 212_390  # 줄눈공 2026 하반기
_TILE_MD = {  # (타일공, 보통인부, 줄눈공) 인/㎡
    "floor": (Decimal("0.091"), Decimal("0.045"), Decimal("0.011")),  # 타일-05 바닥 압착 0.21~0.4㎡
    "wall": (Decimal("0.125"), Decimal("0.063"), Decimal("0.017")),  # 타일-13 벽 압착 0.11~0.2㎡
}


def _tile_lay(face: str) -> int:
    a, b, c = _TILE_MD[face]
    labor = a * _WAGE_TILE + b * _WAGE_HELPER
    return won(labor * Decimal("1.03") + c * _WAGE_GROUT)


_TILE_SRC = "실내건축 표준일위대가 2026 · {} 품 × 2026 하반기 노임 (재료 제외, 줄눈 포함)"
_TILE_MAT_SRC = "팀 가정값 (타일 자재는 공공 가격이 없어요) · 소요량 표준일위대가"

TILE_2026H2 = TilePrices(
    version="2026H2",
    lay={f: _tile_lay(f) for f in _TILE_MD},
    mat={"floor": 25_000, "wall": 22_000},
    mat_ratio=Decimal("1.03"),
    md={f: v[0] for f, v in _TILE_MD.items()},
    share={"entry": Decimal("0.03"), "kitchen_wall": Decimal("0.05"), "balcony": Decimal("0.08")},
    supply_per_exclusive=Decimal("1.2"),
    crew=2,
    vat_rate=Decimal("0.1"),
    sources={
        "floor": _TILE_SRC.format("타일-05 바닥 압착 붙이기"),
        "wall": _TILE_SRC.format("타일-13 벽 압착 붙이기"),
        "floor_mat": _TILE_MAT_SRC,
        "wall_mat": _TILE_MAT_SRC,
        "none": "공공 단가가 없어 업체 견적에서 확인해요",
    },
)
