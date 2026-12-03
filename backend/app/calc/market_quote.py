"""도배 · 목공(문 포함) · 바닥(강마루 · 장판) 표준견적서: 업체 견적서 235건 시장 단가 기준. DB · HTTP · 시계를 모르는 순수 함수.

양식은 팀 엑셀 '표준견적서_양식'을 따른다: 줄마다 자재비 · 인건비 · 경비 → 순공사비
→ 회사이윤 · 공과잡비 · 산재보험료 · 고용보험료(순공사비 × 요율) → 단수(만 원 아래 버림) → 부가세.
목공은 기본 항목과 소비자가 고르는 선택 항목으로 나눈다. 선택 항목마다 넣고 뺄 때 총액이 얼마 바뀌는지도 낸다.
부분 공사(2026-11-30): 집 전체 견적에 고른 공간 몫(평면도 20곳 공간 몫 표) · 면 몫을 곱해 어림한다.
면적에 따라 느는 줄(퍼티 · 벽지 · 부자재 · 몰딩 · 걸레받이 · 품)만 줄이고, 운송비 · 최소 1품은 그대로 둔다.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal

from app.calc.common import PYEONG_M2, Money, with_vat, won

Wallpaper = Literal["hapji", "silk"]
DoorKind = Literal["abs", "emboss"]
Jungmun = Literal["slim3", "slide", "swing"]
Floor = Literal["kang", "sheet22", "sheet32", "sheet50"]
Kind = Literal["material", "labor", "expense"]

WALLPAPER_ITEM = {"hapji": "1203-basic", "silk": "1203-comfort"}
DOOR_ITEM = {"abs": "312-basic", "emboss": "312-comfort"}
# 바닥: 강마루 · 장판 두께 셋. 원목 · 강화마루 · 데코타일은 견적 근거가 없어 세지 않는다
FLOOR_ITEM = {
    "kang": "1101-kang",
    "sheet22": "1101-sheet22",
    "sheet32": "1101-sheet32",
    "sheet50": "1101-sheet50",
}
JUNGMUN_ITEM = {"slim3": "310-basic", "slide": "310-comfort", "swing": "310-signature"}

# 부분 도배에서 벽만 · 천장만 할 때 면 몫 (공공 계산 calc.dobae의 천장 비율 가정값과 같음)
CEILING_SHARE = Decimal("0.25")
FULL_FACES = frozenset({"wall", "ceiling"})

# 양식 요율 (순공사비 × 요율, '요율 수정 가능')
RATES: tuple[tuple[str, str, Decimal], ...] = (
    ("profit", "회사이윤", Decimal("0.05")),
    ("misc", "공과잡비", Decimal("0.02")),
    ("injury", "산재보험료", Decimal("0.011")),
    ("employ", "고용보험료", Decimal("0.0042")),
)
CUT_UNIT = 10_000
DEFAULT_SHARE = Decimal("0.8")  # 235건 중 이 비율 이상 들어간 선택 항목은 처음에 켠다


@dataclass(frozen=True)
class OptionDef:
    key: str
    name: str
    desc: str
    item: str  # 등장 건수를 볼 대표 품목


# 목공 선택 항목 (문 공정을 합쳤다)
OPTIONS: tuple[OptionDef, ...] = (
    OptionDef(
        "doors",
        "방문 교체",
        "방 · 욕실 문을 문틀째 새것으로 바꿔요 (문짝 · 문틀 · 손잡이 · 문선)",
        "313",
    ),
    OptionDef("jungmun", "현관 중문 설치", "현관과 거실 사이에 유리 중문을 달아요", "310-basic"),
    OptionDef(
        "entry_hw", "현관문 철물 교체", "현관문 잠금장치 · 도어클로저 · 스토퍼를 바꿔요", "304"
    ),
    OptionDef(
        "board",
        "천장 · 벽 보드 보수",
        "들뜨거나 갈라진 천장 · 벽을 석고보드 · 각재로 다시 잡아요",
        "1317",
    ),
    OptionDef(
        "insulation",
        "외벽 단열 보강",
        "바깥과 닿은 벽에 단열재 · 단열 보드를 덧대 결로 · 곰팡이를 줄여요",
        "1319",
    ),
    OptionDef(
        "bath_board",
        "욕실 천장 방수 보드",
        "욕실 천장을 습기에 강한 방수 석고보드로 바꿔요",
        "1318",
    ),
)
OPTION_KEYS = frozenset(o.key for o in OPTIONS)


@dataclass(frozen=True)
class Book:
    version: str
    quotes: int
    items: Mapping[str, Mapping]
    coef: Mapping[str, float]


@dataclass(frozen=True)
class Input:
    pyeong: Decimal  # 공급평형
    rooms: int
    baths: int
    dobae: bool = True
    mokgong: bool = True
    wallpaper: Wallpaper = "silk"
    door: DoorKind = "abs"
    jungmun: Jungmun = "slim3"
    options: frozenset[str] | None = None  # 켠 선택 항목. None이면 235건에서 흔한 것
    molding: bool = True  # 천장 몰딩 줄(고객이 고른 목공 할 곳에 없으면 False)
    skirting: bool = True  # 걸레받이 줄
    floor: Floor | None = (
        None  # 바닥재(집 전체). 걷어내기 · 걸레받이 · 현관과 발코니 타일은 안 들어간다
    )
    # 부분 공사: 고른 공간 몫(0~1, 비우면 전체) · 도배 면 · 목공 방문 수(비우면 방 + 욕실)
    dobae_share: Decimal | None = None
    dobae_faces: frozenset[str] = FULL_FACES
    mok_share: Decimal | None = None
    mok_doors: int | None = None


@dataclass(frozen=True)
class QLine:
    item: str
    group: str  # base 또는 선택 항목 키
    name: str
    spec: str
    kind: Kind
    qty: Decimal
    unit: str
    unit_price: int
    amount: int
    qty_why: str  # 수량을 어떻게 셌는지
    price_why: str  # 업체 235건에서 이 단가가 어디쯤인지
    note: str


@dataclass(frozen=True)
class QTrade:
    key: Literal["dobae", "mokgong", "floor"]
    name: str
    material: int
    labor: int
    expense: int
    total: int
    share: Decimal
    lines: list[QLine]


@dataclass(frozen=True)
class QOption:
    key: str
    name: str
    desc: str
    on: bool
    common: bool  # 235건 중 80% 이상에 들어간 항목 (처음에 켠다)
    seen: int  # 235건 중 들어간 건수
    amount: int  # 이 항목 줄 합 (순공사비)
    delta: int  # 켜고 끌 때 총액(부가세 포함) 변화. 켜져 있으면 빼면 줄어드는 금액(음수)


@dataclass(frozen=True)
class Overhead:
    key: str
    name: str
    rate: Decimal
    amount: int


@dataclass(frozen=True)
class Quote:
    pyeong: Decimal
    rooms: int
    baths: int
    doors: int
    trades: list[QTrade]
    options: list[QOption]
    material: int
    labor: int
    expense: int
    net: int  # 순공사비
    overheads: list[Overhead]
    cut: int
    supply: int
    vat: int
    total: int
    per_pyeong: int  # 평당 (부가세 포함)
    quotes: int
    version: str


def _r(x: Decimal, places: int = 0) -> Decimal:
    return x.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _up(x: Decimal) -> Decimal:
    return x.to_integral_value(rounding=ROUND_CEILING)


def _num(x: Decimal) -> str:
    s = format(x.normalize(), "f")
    return f"{int(s):,}" if "." not in s else s


def pyeong_from_m2(m2: Decimal, supply_per_exclusive: Decimal | None = None) -> Decimal:
    """면적 ㎡ → 공급평형 (소수 한 자리). 전용면적이면 공급면적으로 바꾼 뒤 센다"""
    if m2 <= 0:
        raise ValueError("면적은 0보다 커야 해요")
    if supply_per_exclusive is not None:
        m2 = m2 * supply_per_exclusive
    return _r(m2 / PYEONG_M2, 1)


def default_rooms(py: Decimal) -> tuple[int, int]:
    """평형만 넣었을 때 방 · 욕실 수 (아파트 흔한 구성)"""
    if py < 18:
        return 2, 1
    if py < 25:
        return 3, 1
    if py < 40:
        return 3, 2
    return 4, 2


def common_options(book: Book) -> frozenset[str]:
    """235건 중 80% 이상에 들어간 선택 항목"""
    return frozenset(o.key for o in OPTIONS if _seen(book, o) >= DEFAULT_SHARE * book.quotes)


def _seen(book: Book, o: OptionDef) -> int:
    return int(book.items[o.item]["n"])


def _price_why(it: Mapping, quotes: int) -> str:
    n, lo, hi = it["n"], it["p25"], it["p75"]
    if lo is None or hi is None:
        return f"업체 {quotes}건 중 {n}건에 있어요"
    if lo == hi:
        return f"업체 {quotes}건 중 {n}건, 대부분 {lo:,}원"
    return f"업체 {quotes}건 중 {n}건, 보통 {lo:,} ~ {hi:,}원"


def _lines(inp: Input, book: Book) -> tuple[list[QLine], list[QLine], list[QLine], int]:
    py, c = inp.pyeong, {k: Decimal(str(v)) for k, v in book.coef.items()}
    doors = inp.rooms + inp.baths if inp.mok_doors is None else inp.mok_doors
    ds = _dobae_share(inp)
    ms = inp.mok_share if inp.mok_share is not None else Decimal(1)
    on = common_options(book) if inp.options is None else inp.options
    pyn = _num(py)

    def per_py(
        key: str, rnd: Callable[[Decimal], Decimal], how: str, unit: str, s: Decimal = Decimal(1)
    ) -> tuple[Decimal, str]:
        q = rnd(c[key] * py * s)
        if s == 1:
            return q, f"{pyn}평 × {_num(c[key])} = {_num(q)}{unit} ({how}, 235건 중앙값 비율)"
        return q, (
            f"{pyn}평 × {_num(c[key])} × 고른 곳 {_pct(s)} = {_num(q)}{unit} ({how}, 235건 중앙값 비율)"
        )

    def crew_of(key: str, s: Decimal, who: str) -> tuple[Decimal, str]:
        q, why = per_py(key, _up, "올림", "품", s)
        return max(q, Decimal(1)), f"{who} {why}" + (" · 최소 1품" if q < 1 else "")

    def part_py(s: Decimal) -> tuple[Decimal, str]:
        if s == 1:
            return py, f"공급 {pyn}평 전체"
        q = _r(py * s, 1)
        return q, f"공급 {pyn}평 × 고른 곳 {_pct(s)} = {_num(q)}평"

    def line(item: str, group: str, qty: Decimal, why: str) -> QLine:
        it = book.items[item]
        p = int(it["price"])
        return QLine(
            item,
            group,
            it["name"],
            it["spec"],
            it["kind"],
            qty,
            it["unit"],
            p,
            won(qty * p),
            why,
            _price_why(it, book.quotes),
            it["note"],
        )

    one = (Decimal(1), "1회분")
    dobae: list[QLine] = []
    if inp.dobae:
        area, area_why = per_py("도배면적", _r, "반올림", "평", ds)
        crew, crew_why = crew_of("품_도배", ds, "도배공")
        faces = " + ".join(
            n for f, n in (("wall", "벽"), ("ceiling", "천장")) if f in inp.dobae_faces
        )
        dobae = [
            line("1201", "base", *part_py(ds)),
            line(WALLPAPER_ITEM[inp.wallpaper], "base", area, f"{faces} {area_why}"),
            line("1205", "base", *part_py(ds)),
            line("1206", "base", crew, crew_why),
            line("1207", "base", crew, "인력 수만큼"),
            line("1208", "base", *one),
        ]
    mok: list[QLine] = []
    if inp.mokgong:
        crew, crew_why = crew_of("품_목공", ms, "목수")
        mok = [
            *(
                [line("1302", "base", *per_py("몰딩", _up, "올림", "개", ms))]
                if inp.molding
                else []
            ),
            *(
                [line("1304", "base", *per_py("걸레받이", _up, "올림", "개", ms))]
                if inp.skirting
                else []
            ),
            line("1306", "base", crew, crew_why),
            line("1307", "base", crew, "인력 수만큼"),
            line("1305", "base", *one),
            line("1308", "base", *one),
        ]
        if "doors" in on and doors > 0:
            d = Decimal(doors)
            dwhy = (
                f"방 {inp.rooms} + 욕실 {inp.baths} = {doors}개"
                if inp.mok_doors is None
                else f"고른 방 {doors}개"
            )
            dc = _up(c["품_실내문"] * d)
            mok += [
                line(DOOR_ITEM[inp.door], "doors", d, dwhy),
                line("313", "doors", d, dwhy),
                line("316", "doors", d, dwhy),
                line("314", "doors", d, dwhy),
                line("315", "doors", d, dwhy),
                line(
                    "319",
                    "doors",
                    dc,
                    f"문 {doors}개 × {_num(c['품_실내문'])} = {_num(dc)}품 (올림)",
                ),
                line("317", "doors", *one),
                line("320", "doors", *one),
            ]
        if "jungmun" in on:
            mok.append(
                line(JUNGMUN_ITEM[inp.jungmun], "jungmun", Decimal(1), "현관 1곳 (설치 포함 가격)")
            )
        if "entry_hw" in on:
            mok += [
                line("304", "entry_hw", Decimal(1), "현관문 1개"),
                line("306", "entry_hw", Decimal(1), "현관문 1개"),
                line("305", "entry_hw", Decimal(1), "현관문 1개"),
                line("307", "entry_hw", Decimal("0.5"), "반나절 작업 (235건 중앙값)"),
                line("308", "entry_hw", Decimal(1), "1회"),
            ]
        if "board" in on:
            mok += [
                line("1317", "board", *per_py("석고보드", _up, "올림", "장", ms)),
                line("1327", "board", *per_py("각재", _up, "올림", "단", ms)),
                line("1322", "board", *per_py("MDF", _up, "올림", "장", ms)),
                line("1324", "board", Decimal(1), "1장 (235건 중앙값)"),
                line("1328", "board", Decimal(1), "1단 (235건 중앙값)"),
            ]
        if "insulation" in on:
            mok += [
                line("1319", "insulation", *per_py("GCS보드", _up, "올림", "장")),
                line("1320", "insulation", *per_py("단열재", _up, "올림", "장")),
            ]
        if "bath_board" in on:
            mok.append(line("1318", "bath_board", *per_py("방수석고", _up, "올림", "장")))
    floor: list[QLine] = []
    if inp.floor is not None:
        key = "바닥_강마루" if inp.floor == "kang" else "바닥_장판"
        area = _r(c[key] * py)
        area_why = f"{pyn}평 × {_num(c[key])} = {_num(area)}평 (반올림, 고른 견적 중앙값 비율)"
        crew = max(Decimal(1), _up(c["품_바닥"] * py * 2) / 2)
        crew_why = f"{pyn}평 × {_num(c['품_바닥'])} = {_num(crew)}품 (0.5 단위 올림, 적어도 1품)"
        floor = [
            line(FLOOR_ITEM[inp.floor], "base", area, f"욕실 · 현관 · 발코니를 뺀 바닥 {area_why}"),
            line("1109", "base", crew, crew_why),
            line("1110", "base", crew, "인력 수만큼"),
            line("1111", "base", *one),
        ]
    return dobae, mok, floor, doors


def _dobae_share(inp: Input) -> Decimal:
    """부분 도배 몫 = 고른 공간 몫 × 면 몫(벽만 1 - 천장 비율, 천장만 천장 비율)"""
    s = inp.dobae_share if inp.dobae_share is not None else Decimal(1)
    if inp.dobae_faces == FULL_FACES:
        return s
    if inp.dobae_faces == frozenset({"ceiling"}):
        return s * CEILING_SHARE
    return s * (1 - CEILING_SHARE)


def _pct(s: Decimal) -> str:
    return f"{_num(_r(s * 100))}%"


def _trade(key, name, lines: list[QLine], net: int) -> QTrade:
    s = {
        k: sum(ln.amount for ln in lines if ln.kind == k) for k in ("material", "labor", "expense")
    }
    total = sum(s.values())
    share = _r(Decimal(total) * 100 / net, 1) if net else Decimal(0)
    return QTrade(key, name, s["material"], s["labor"], s["expense"], total, share, lines)


def _total(inp: Input, book: Book) -> int:
    *trades, _ = _lines(inp, book)
    return _money_sum([sum(ln.amount for ln in x) for x in trades if x])[3].total


def _money(net: int) -> tuple[list[Overhead], int, int, Money]:
    ovh = [Overhead(k, n, r, won(Decimal(net) * r)) for k, n, r in RATES]
    before = net + sum(o.amount for o in ovh)
    supply = int((Decimal(before) / CUT_UNIT).to_integral_value(rounding=ROUND_FLOOR)) * CUT_UNIT
    return ovh, before, supply, with_vat(supply)


def _money_sum(nets: list[int]) -> tuple[list[Overhead], int, int, Money]:
    """공종마다 따로 계산한 경비 · 만 원 절사 · 부가세를 합친 값(2026-11-27 팀 결정: 표준견적서는 공종별 금액을
    합친 금액). 공종이 하나면 _money와 같다. 이렇게 해야 공종별 표준견적서를 더한 값과 전체 금액이 늘 같다."""
    parts = [_money(n) for n in nets]
    ovh = [
        Overhead(k, n, r, sum(x[0][i].amount for x in parts)) for i, (k, n, r) in enumerate(RATES)
    ]
    money = Money(
        sum(x[3].supply for x in parts),
        sum(x[3].vat for x in parts),
        sum(x[3].total for x in parts),
    )
    return ovh, sum(x[1] for x in parts), sum(x[2] for x in parts), money


def build(inp: Input, book: Book) -> Quote:
    if inp.pyeong <= 0:
        raise ValueError("평형은 0보다 커야 해요")
    if inp.rooms < 0 or inp.baths < 0:
        raise ValueError("방 · 욕실 수를 다시 넣어 주세요")
    if not (inp.dobae or inp.mokgong or inp.floor):
        raise ValueError("도배 · 목공 · 바닥 중 하나는 골라 주세요")
    if inp.floor is not None and inp.floor not in FLOOR_ITEM:
        raise ValueError("바닥재를 다시 골라 주세요")
    if inp.options is not None and not inp.options <= OPTION_KEYS:
        raise ValueError("목공 선택 항목을 다시 골라 주세요")
    for s in (inp.dobae_share, inp.mok_share):
        if s is not None and not Decimal(0) < s <= 1:
            raise ValueError("고른 공간 몫은 0보다 크고 1 이하여야 해요")
    if not inp.dobae_faces or not inp.dobae_faces <= FULL_FACES:
        raise ValueError("도배할 면을 다시 골라 주세요")
    dobae, mok, floor, doors = _lines(inp, book)
    net = sum(ln.amount for ln in dobae + mok + floor)
    trades = []
    if inp.dobae:
        trades.append(_trade("dobae", "도배", dobae, net))
    if inp.mokgong:
        trades.append(_trade("mokgong", "목공 (문 포함)", mok, net))
    if floor:
        trades.append(_trade("floor", "바닥", floor, net))
    ovh, before, supply, money = _money_sum(
        [sum(ln.amount for ln in x) for x in (dobae, mok, floor) if x]
    )

    on = common_options(book) if inp.options is None else inp.options
    common = common_options(book)
    options = []
    if inp.mokgong:
        fixed = replace(inp, options=on)
        for o in OPTIONS:
            flipped = replace(fixed, options=on ^ {o.key})
            with_o = fixed if o.key in on else flipped
            amount = sum(ln.amount for ln in _lines(with_o, book)[1] if ln.group == o.key)
            options.append(
                QOption(
                    o.key,
                    o.name,
                    o.desc,
                    o.key in on,
                    o.key in common,
                    _seen(book, o),
                    amount,
                    _total(flipped, book) - money.total,
                )
            )
    return Quote(
        pyeong=inp.pyeong,
        rooms=inp.rooms,
        baths=inp.baths,
        doors=doors,
        trades=trades,
        options=options,
        material=sum(t.material for t in trades),
        labor=sum(t.labor for t in trades),
        expense=sum(t.expense for t in trades),
        net=net,
        overheads=ovh,
        cut=supply - before,
        supply=money.supply,
        vat=money.vat,
        total=money.total,
        per_pyeong=won(Decimal(money.total) / inp.pyeong),
        quotes=book.quotes,
        version=book.version,
    )
