"""표준견적서(믿집 계산)와 업체 실측 견적서.

표준견적서는 처음 볼 때 계산해 저장하고, 집 정보(rev) · 산식 · 단가 · 시장 가격 · 공간 몫 판이 그대로면
저장본을 쓴다. 하나라도 바뀌면 새 버전을 쌓는다(예전 버전은 남는다). 숫자는 모두 계산 엔진이 만든다.
v3(C07 · C60 · D01): 도배는 calc.dobae.standard_v3 — 도배지 줄만 벽지 평 × 시장 평균 가격(market_ver 고정),
부분 공사는 공간 몫 표(share_ver 고정)로 벽 · 천장 면적을 줄인다. v2 공사는 전체 공사(벽 + 천장)로 본다.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import column, delete, func, select, table, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.auth.models import User
from app.calc import deadline, dobae, floor, market_quote, mokgong, tile
from app.calc.common import FORMULA_VERSION, Money, Step, from_entered, sum_days, sum_won, won
from app.calc.quote_diff import budget_fit, budget_gap
from app.calc.space_share import SPACE_SHARE_2026_11, rooms_in, share_of
from app.calc.standard_quote import house_area, house_pyeong
from app.files import service as files_service
from app.files.models import File
from app.jobs import service as jobs_service
from app.notify import catalog
from app.notify import service as notify_service
from app.notify.models import Notification
from app.project import service as project_service
from app.project.schemas import ProjectOut
from app.quote.models import (
    StandardQuote,
    StandardQuoteLine,
    VendorQuote,
    VendorQuoteFile,
)
from app.quote.schemas import (
    BudgetOut,
    QuoteBriefOut,
    QuoteDraftIn,
    QuoteFileOut,
    StandardLineOut,
    StandardOut,
    StandardTradeOut,
    VendorQuoteOut,
)
from app.refprice import market_basis
from app.refprice.book import DOBAE_2026H2, FLOOR_2026H2, MOKGONG_2026H2, TILE_2026H2
from app.refprice.house import HOUSE_2026H2
from app.refprice.wallpaper_market import paper_market
from app.shared.clock import SEOUL, now_utc
from app.shared.errors import AppError
from app.shared.ids import uuid7
from app.vendor import service as vendor_service

PRICE_VER = DOBAE_2026H2.version
ROOM = "방"  # 방문 개수: 목공을 고른 공간 중 이름에 '방'이 든 곳
FULL_FACES = ("wall", "ceiling")
VALID_SOON = "quote_valid_soon"  # 기한 일 kind (jobs.models.KINDS) · 알림 kind (notify.catalog)


@dataclass(frozen=True)
class TradeCalc:
    """공정 하나를 이 집 정보로 계산한 결과(저장하기 전)."""

    trade: str
    grade: str | None
    lines: list
    supply: int
    vat: int
    total: int
    man_day: Decimal
    crew: int
    steps: list[Step]
    notes: list[str]
    # v3: 만든 때 범위 · 면 · 고른 공간 사본, 공간 몫 표 판(부분만) · 벽지 시장 가격 판(도배만)
    scope: str = "full"
    faces: tuple[str, ...] = FULL_FACES
    spaces: tuple[str, ...] = ()
    share_ver: str | None = None
    market_ver: str | None = None
    days: Decimal | None = None  # 이 공정만 했을 때 예상 일수 (계산 엔진, 반나절 단위)


def _area(p: ProjectOut) -> tuple[Decimal, str]:
    return house_area(p.size.band, p.size.m2, p.size.basis, HOUSE_2026H2)


def home_v3(p: ProjectOut, grade: str | None = None) -> dobae.HomeV3:
    """저장한 공사 → v3 도배 계산 입력. v2 공사(기본 정보가 없음)는 전체 공사(벽 + 천장)로 본다.
    grade를 주면 그 벽지로 바꿔 센다(다른 벽지 미리 보기)."""
    area, basis = _area(p)
    h = p.home
    g = grade or (h.grade if h else None) or (p.trades.dobae.grade if p.trades.dobae else None)
    g = g or "basic"
    if h is None:
        return dobae.HomeV3(area, basis, g, p.occupied, balcony_ext=p.balcony_ext)
    return dobae.HomeV3(
        area, basis, g, p.occupied, h.scope, tuple(h.spaces), tuple(h.faces), p.balcony_ext
    )


def standard_v3(h: dobae.HomeV3, crew: int | None = None) -> dobae.StandardV3:
    """v3 도배 표준견적서 (계산 엔진 + refprice 판). 손님 계산 · 가견적도 같은 함수 꼴을 쓴다."""
    dp = replace(DOBAE_2026H2, crew=crew) if crew else DOBAE_2026H2
    return dobae.standard_v3(h, dp, paper_market(h.grade), SPACE_SHARE_2026_11, HOUSE_2026H2)


def mok_doors_share(p: ProjectOut) -> tuple[int, str, Decimal, tuple[str, ...]]:
    """목공 방문 개수 · 그 설명 · 공간 몫 · 고른 공간 kind.
    - 부분 목공(v3): 고른 방 수 · 고른 공간 몫
    - 전체 목공(v3): 시장 단가 표준견적서와 같은 '방 + 욕실' 어림(평형 기준)
    - v2 공사: 목공을 고른 공간 중 이름에 '방'이 든 곳(최소 1)"""
    t = p.trades.mokgong
    assert t is not None
    kinds = tuple(p.home.mokgong_spaces) if p.home is not None else ()
    if p.home is not None and t.scope == "partial":
        n = rooms_in(kinds)
        return (
            n,
            f"방문은 고른 방 수({n}개)로 잡았어요.",
            share_of(kinds, SPACE_SHARE_2026_11),
            kinds,
        )
    if p.home is not None:
        py = house_pyeong(p.size.band, p.size.m2, p.size.basis, HOUSE_2026H2)
        r, b = market_quote.default_rooms(py)
        return (
            r + b,
            f"방문은 평형으로 어림한 방 {r} + 욕실 {b} = {r + b}개로 잡았어요.",
            Decimal(1),
            (),
        )
    names = {sp.id: sp.name for sp in p.spaces}
    n = max(sum(1 for sid in t.spaces if ROOM in names.get(sid, "")), 1)
    return n, f"방문은 목공을 고른 방 수({n}개)로 잡았어요.", Decimal(1), ()


TRADE_ORDER = ("mokgong", "tile", "floor", "dobae")  # 공사 순서(화면 lib/labels TRADE_ORDER와 같음)


def calc_trades(p: ProjectOut, crews: Mapping[str, int] | None = None) -> list[TradeCalc]:
    """이 집 정보로 고른 공정을 계산한다(목공 → 타일 → 마루 → 도배 순서). 공정표도 이 결과를 쓴다.
    crews를 주면 그 공정의 하루 인원을 바꿔 기간을 센다(업체가 적은 인원)."""
    crews = crews or {}
    mp = replace(MOKGONG_2026H2, crew=crews["mokgong"]) if "mokgong" in crews else MOKGONG_2026H2
    dp = replace(DOBAE_2026H2, crew=crews["dobae"]) if "dobae" in crews else DOBAE_2026H2
    area, basis = _area(p)
    out: list[TradeCalc] = []
    if p.trades.mokgong:
        t = p.trades.mokgong
        items = tuple(t.items)
        doors, door_note, share, kinds = mok_doors_share(p)
        m = mokgong.quote(
            mokgong.MokgongInput(
                area, basis, items, p.occupied, doors=doors if "door" in items else 0, share=share
            ),
            mp,
        )
        notes = list(m.assumptions)
        if "door" in items:
            notes.append(door_note)
        out.append(
            TradeCalc(
                "mokgong",
                None,
                m.lines,
                m.subtotal,
                m.vat,
                m.total,
                m.man_days,
                mp.crew,
                m.steps,
                notes,
                scope=t.scope,
                spaces=kinds,
                share_ver=SPACE_SHARE_2026_11.version if t.scope == "partial" else None,
                days=m.days,
            )
        )
    if p.trades.tile:
        tp = replace(TILE_2026H2, crew=crews["tile"]) if "tile" in crews else TILE_2026H2
        t = tile.quote(tile.TileInput(area, basis, tuple(p.trades.tile.items), p.occupied), tp)
        out.append(
            TradeCalc(
                "tile",
                None,
                t.lines,
                t.subtotal,
                t.vat,
                t.total,
                t.man_days,
                tp.crew,
                t.steps,
                list(t.assumptions),
                days=t.days,
            )
        )
    if p.trades.floor:
        fp = replace(FLOOR_2026H2, crew=crews["floor"]) if "floor" in crews else FLOOR_2026H2
        f = floor.quote(floor.FloorInput(area, basis, p.trades.floor.kind, p.occupied), fp)
        out.append(
            TradeCalc(
                "floor",
                None,
                f.lines,
                f.subtotal,
                f.vat,
                f.total,
                f.man_days,
                fp.crew,
                f.steps,
                list(f.assumptions),
                days=f.days,
            )
        )
    if p.trades.dobae:
        h = home_v3(p)
        v = standard_v3(h, crews.get("dobae"))
        d = v.quote
        out.append(
            TradeCalc(
                "dobae",
                h.grade,
                d.lines,
                d.subtotal,
                d.vat,
                d.total,
                d.man_days,
                dp.crew,
                d.steps,
                list(d.assumptions),
                scope=h.scope,
                faces=tuple(h.faces),
                spaces=tuple(h.spaces),
                share_ver=v.share_ver,
                market_ver=v.market_ver,
                days=d.days,
            )
        )
    return out


async def _latest(s: AsyncSession, project_id: uuid.UUID) -> dict[str, StandardQuote]:
    sub = (
        select(StandardQuote.trade, func.max(StandardQuote.version).label("v"))
        .where(StandardQuote.project_id == project_id)
        .group_by(StandardQuote.trade)
        .subquery()
    )
    q = select(StandardQuote).join(
        sub, (StandardQuote.trade == sub.c.trade) & (StandardQuote.version == sub.c.v)
    )
    q = q.where(StandardQuote.project_id == project_id)
    return {row.trade: row for row in (await s.scalars(q)).all()}


def _fresh(row: StandardQuote, p: ProjectOut, c: TradeCalc) -> bool:
    return (
        row.project_rev == p.rev
        and row.formula_ver == FORMULA_VERSION
        and row.price_ver == PRICE_VER
        and row.market_ver == c.market_ver
        and row.share_ver == c.share_ver
    )


def standard_basis(std: StandardQuote, p: ProjectOut) -> int:
    """고객에게 보이는 그 공정 표준견적서 금액(부가세 포함) = 화면이 보여 주는 그 공정 표준견적서 금액.
    화면이 시장 단가 견적을 보일 때만 시장 단가(2026-11-26 팀 결정 #207), 아니면 공공 기준 표준견적서(#252 리뷰:
    목공만 하는 공사). 부분 공사도 고른 공간 몫으로 센 시장 단가(2026-11-30). 목공은 고른 목공 할 곳만,
    마루가 데코타일이면 공공 기준. 개요 금액 · 서류 · 업체 비교가 모두 이 값 하나를 쓴다."""
    trades = {std.trade} | {t for t in ("dobae", "mokgong") if getattr(p.trades, t) is not None}
    h = p.home
    dobae_scope = h.scope if h else (std.scope if std.trade == "dobae" else None)
    mok_scope = h.mokgong_scope if h else (p.trades.mokgong.scope if p.trades.mokgong else None)
    if not market_basis.screen_market(trades, dobae_scope, mok_scope):
        return std.total
    mok = list(p.trades.mokgong.items) if p.trades.mokgong else None
    part = (
        market_basis.partial_input(h.scope, h.spaces, h.faces, h.mokgong_scope, h.mokgong_spaces)
        if h
        else {}
    )
    deco = std.trade == "floor" and p.trades.floor is not None and p.trades.floor.kind == "deco"
    got = market_basis.basis_total(
        std.trade, std.area_m2, std.area_basis, std.grade, std.scope, mok, part, deco
    )
    return got if got is not None else std.total


async def ensure_standard(s: AsyncSession, p: ProjectOut) -> dict[str, StandardQuote]:
    """이 집의 최신 표준견적서(공정별). 없거나 바뀌었으면 새 버전을 저장하고 commit한다."""
    latest = await _latest(s, p.id)
    wanted = {t.trade: t for t in calc_trades(p)}
    stale = [t for t in wanted if t not in latest or not _fresh(latest[t], p, wanted[t])]
    if not stale:
        return {t: latest[t] for t in wanted}
    area, basis = _area(p)
    pyeong = house_pyeong(p.size.band, p.size.m2, p.size.basis, HOUSE_2026H2)
    try:
        # 충돌하면 이 저장(savepoint)만 되돌린다. 세션 전체를 되돌리면 읽어 둔 사용자까지 만료돼
        # 다음 읽기가 MissingGreenlet으로 깨진다(내 공사 목록 500)
        async with s.begin_nested():
            for trade in stale:
                c = wanted[trade]
                row = StandardQuote(
                    project_id=p.id,
                    trade=trade,
                    version=(latest[trade].version + 1) if trade in latest else 1,
                    project_rev=p.rev,
                    formula_ver=FORMULA_VERSION,
                    price_ver=PRICE_VER,
                    grade=c.grade,
                    area_m2=area,
                    area_basis=basis,
                    pyeong=pyeong,
                    supply=c.supply,
                    vat=c.vat,
                    total=c.total,
                    man_day=c.man_day,
                    crew=c.crew,
                    notes=c.notes,
                    scope=c.scope,
                    faces=list(c.faces),
                    space_keys=list(c.spaces),
                    share_ver=c.share_ver,
                    market_ver=c.market_ver,
                )
                s.add(row)
                await s.flush()
                s.add_all(
                    [
                        StandardQuoteLine(
                            quote_id=row.id,
                            key=ln.key,
                            name=ln.name,
                            qty=ln.qty,
                            unit=ln.unit,
                            unit_price=ln.unit_price,
                            amount=ln.amount,
                            state=ln.state,
                            basis=ln.basis,
                            source=ln.source[:120],
                            sort=i,
                        )
                        for i, ln in enumerate(c.lines)
                    ]
                )
    except IntegrityError:  # 같은 집을 동시에 두 번 열면 먼저 저장한 버전을 쓴다
        pass
    else:
        await s.commit()
    latest = await _latest(s, p.id)
    return {t: latest[t] for t in wanted if t in latest}


async def _lines(s: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[StandardQuoteLine]]:
    rows = (
        await s.scalars(
            select(StandardQuoteLine)
            .where(StandardQuoteLine.quote_id.in_(ids))
            .order_by(StandardQuoteLine.sort)
        )
    ).all()
    out: dict[uuid.UUID, list[StandardQuoteLine]] = {i: [] for i in ids}
    for ln in rows:
        out[ln.quote_id].append(ln)
    return out


async def latest_of(
    s: AsyncSession, project_ids: list[uuid.UUID]
) -> dict[tuple[uuid.UUID, str], StandardQuote]:
    """프로젝트 · 공정마다 저장된 최신 표준견적서 (새로 계산하지 않는다). 평 · 면적 표시에 쓴다."""
    if not project_ids:
        return {}
    sub = (
        select(
            StandardQuote.project_id,
            StandardQuote.trade,
            func.max(StandardQuote.version).label("v"),
        )
        .where(StandardQuote.project_id.in_(project_ids))
        .group_by(StandardQuote.project_id, StandardQuote.trade)
        .subquery()
    )
    q = select(StandardQuote).join(
        sub,
        (StandardQuote.project_id == sub.c.project_id)
        & (StandardQuote.trade == sub.c.trade)
        & (StandardQuote.version == sub.c.v),
    )
    return {(r.project_id, r.trade): r for r in (await s.scalars(q)).all()}


async def standard_trade(
    s: AsyncSession, p: ProjectOut, trade: str
) -> tuple[StandardQuote, list[StandardQuoteLine]] | None:
    """이 집 최신 표준견적서 한 공정과 그 줄 (그 공정을 고르지 않았으면 None). 가견적 수량에 쓴다."""
    row = (await ensure_standard(s, p)).get(trade)
    if row is None:
        return None
    return row, (await _lines(s, [row.id]))[row.id]


async def standard_for(s: AsyncSession, user: User, project_id: uuid.UUID) -> StandardOut:
    """GET /projects/{id}/standard: 만든 사람 · 관리자만(남의 것은 404)."""
    p = await project_service.get_for(s, user, project_id)
    rows = await ensure_standard(s, p)
    order = [t for t in TRADE_ORDER if t in rows]
    lines = await _lines(s, [rows[t].id for t in order])
    trades = [
        StandardTradeOut(
            trade=t,
            version=rows[t].version,
            grade=rows[t].grade,
            lines=[
                StandardLineOut(
                    key=ln.key,
                    name=ln.name,
                    qty=ln.qty,
                    unit=ln.unit,
                    unit_price=ln.unit_price,
                    amount=ln.amount,
                    state=ln.state,
                    source=ln.source,
                    basis=ln.basis,
                )
                for ln in lines[rows[t].id]
            ],
            supply=rows[t].supply,
            vat=rows[t].vat,
            total=rows[t].total,
            man_day=rows[t].man_day,
            crew=rows[t].crew,
            notes=list(rows[t].notes),
        )
        for t in order
    ]
    supply = sum_won(x.supply for x in trades)
    vat = sum_won(x.vat for x in trades)
    total = sum_won(x.total for x in trades)
    budget = None
    if p.budget:
        status, over = budget_gap(total, p.budget)
        budget = BudgetOut(band=p.budget, status=status, over_by=over)
    first = rows[order[0]]
    main = rows.get("dobae", first)  # v3 범위 · 면 · 판은 도배 줄에서
    # 예상 일수는 저장 칸이 없어 같은 집 정보로 계산 엔진을 다시 돌린다(위 저장 행과 같은 판 · 같은 값)
    calc_days = {c.trade: c.days for c in calc_trades(p)}
    days = sum_days(calc_days[t] or Decimal(0) for t in order)
    return StandardOut(
        project_id=p.id,
        code=p.code,
        project_rev=p.rev,
        formula_ver=first.formula_ver,
        price_ver=first.price_ver,
        computed_at=max(rows[t].created_at for t in order),
        area_m2=first.area_m2,
        area_basis=first.area_basis,
        pyeong=first.pyeong,
        trades=trades,
        supply=supply,
        vat=vat,
        total=total,
        budget=budget,
        scope=main.scope,
        spaces=list(main.space_keys),
        faces=list(main.faces),
        share_ver=main.share_ver,
        market_ver=main.market_ver,
        budget_fit=budget_fit(total, p.budget_won),
        days=days,
        mokgong_scope=rows["mokgong"].scope if "mokgong" in rows else None,
        mokgong_spaces=list(rows["mokgong"].space_keys) if "mokgong" in rows else [],
    )


# ---- 시장 단가 견적(업체 견적서 235건 중앙값). 손님 계산 · 내 공사 화면 · AI 칸이 같은 함수를 쓴다 ----

MARKET_BOOK = market_basis.BOOK


def market_calc(
    *,
    pyeong: Decimal | None,
    area_m2: Decimal | None,
    area_basis: str,
    rooms: int | None = None,
    baths: int | None = None,
    dobae: bool = True,
    mokgong: bool = False,
    wallpaper: str = "silk",
    door: str = "abs",
    jungmun: str = "slim3",
    options: frozenset[str] | None = None,
    molding: bool = True,
    skirting: bool = True,
    floor: market_quote.Floor | None = None,
    dobae_share: Decimal | None = None,
    dobae_faces: frozenset[str] = market_quote.FULL_FACES,
    mok_share: Decimal | None = None,
    mok_doors: int | None = None,
) -> tuple[market_quote.Quote, str]:
    """시장 단가 견적과 면적 → 평형 설명. 평형이 없으면 면적(전용이면 공급으로 바꿈)으로 센다."""
    note = ""
    if pyeong is not None:
        py = pyeong
    else:
        assert area_m2 is not None
        k = MOKGONG_2026H2.supply_per_exclusive if area_basis == "exclusive" else None
        py = market_quote.pyeong_from_m2(area_m2, k)
        if k is not None:
            note = f"전용 {area_m2}㎡를 공급면적으로 바꿔(× {k}) {py}평형으로 봤어요"
        else:
            note = f"공급 {area_m2}㎡를 {py}평형으로 봤어요"
    r, ba = market_quote.default_rooms(py)
    inp = market_quote.Input(
        py,
        rooms or r,
        baths or ba,
        dobae,
        mokgong,
        wallpaper,
        door,
        jungmun,
        options,
        molding,
        skirting,
        floor,
        dobae_share=dobae_share,
        dobae_faces=dobae_faces,
        mok_share=mok_share,
        mok_doors=mok_doors,
    )
    if dobae_share is not None or mok_share is not None:
        note = (note + " · " if note else "") + "부분 공사는 고른 공간 몫으로 어림했어요"
    try:
        return market_quote.build(inp, MARKET_BOOK), note
    except ValueError as e:
        raise AppError(422, "invalid", str(e)) from e


def _trades_of(st: StandardOut) -> set[str]:
    return {t.trade for t in st.trades}


FLOOR_NAMES: dict[market_quote.Floor, str] = {
    "kang": "강마루",
    "sheet22": "장판 2.2T",
    "sheet32": "장판 2.7 ~ 3.2T",
    "sheet50": "장판 4.5 ~ 5T",
}


def floor_quotes(
    area_m2: Decimal, area_basis: str
) -> list[tuple[str, str, market_quote.Quote, str]]:
    """집 전체 바닥을 강마루 · 장판(두께 셋)으로 깔 때의 시장 단가 견적: (종류, 이름, 견적, 면적 설명).
    참고 금액이에요. 업체 가견적 · 표준견적서 합계에는 넣지 않아요."""
    out = []
    for key, name in FLOOR_NAMES.items():
        q, note = market_calc(
            pyeong=None,
            area_m2=area_m2,
            area_basis=area_basis,
            dobae=False,
            mokgong=False,
            floor=key,
        )
        out.append((key, name, q, note))
    return out


def market_part(p: ProjectOut) -> dict:
    """이 공사의 부분 공사 몫(시장 단가 견적 입력). v2 공사 · 전체 공사는 빈 dict"""
    h = p.home
    if h is None:
        return {}
    return market_basis.partial_input(h.scope, h.spaces, h.faces, h.mokgong_scope, h.mokgong_spaces)


def market_of(
    st: StandardOut, mok_items: list[str] | None = None, part: dict | None = None
) -> tuple[market_quote.Quote, str] | None:
    """내 공사 시장 단가 견적(표준견적서, 2026-11-26 팀 결정 #207). 목공을 고른 공사는 목공도 켜고,
    고른 목공 할 곳(mok_items)을 선택 항목으로 맞춰요(모르면 235건에서 흔한 것).
    마루만 하는 공사는 공정별 시장 단가(market_parts_of)와 같은 마루 견적이에요(공종 7가지 조합 모두 시장 단가)."""
    d = next((t for t in st.trades if t.trade == "dobae"), None)
    mok = any(t.trade == "mokgong" for t in st.trades)
    if d is None and not mok:
        f = next((t for t in st.trades if t.trade in FLOOR_MARKET), None)
        return _floor_quote(st.area_m2, st.area_basis, st.pyeong, f) if f else None
    if d is None:
        part = {k: v for k, v in (part or {}).items() if k.startswith("mok_")}
    options = market_basis.mok_options(mok_items) if mok else None
    base = market_basis.mok_base(mok_items) if mok else {}
    return market_calc(
        pyeong=None,
        area_m2=st.area_m2,
        area_basis="exclusive" if st.area_basis == "exclusive" else "supply",
        dobae=d is not None,
        mokgong=mok,
        wallpaper="hapji" if d and d.grade == "economy" else "silk",
        options=options,
        **base,
        **(part or {}),
    )


def market_parts_of(
    st: StandardOut, mok_items: list[str] | None = None, part: dict | None = None
) -> list[tuple[str, market_quote.Quote, str]]:
    """공정마다 따로 계산한 시장 단가 표준견적서(공정 탭, 2026-11-27): (공정, 견적, 면적 설명).
    그 공정만 하는 공사로 계산해서 경비 · 부가세까지 든 금액이에요. 부분 공사는 part(공간 몫)로 세요."""
    d = next((t for t in st.trades if t.trade == "dobae"), None)
    return market_parts(
        area_m2=st.area_m2,
        area_basis=st.area_basis,
        pyeong=st.pyeong,
        grade=d.grade if d else None,
        trades=st.trades,
        mok_items=mok_items,
        part=part,
    )


def market_parts(
    *,
    area_m2: Decimal,
    area_basis: str,
    pyeong: Decimal,
    grade: str | None,
    trades: list,
    mok_items: list[str] | None,
    part: dict | None,
) -> list[tuple[str, market_quote.Quote, str]]:
    """공정별 시장 단가 표준견적서 (가입 뒤 공사 · 로그인 전 손님 계산이 같이 써요).
    trades는 공정(.trade)이 있는 것, 마루는 표준견적서 줄(.lines · supply · vat · total)도 있어야 해요"""
    if not market_basis.screen_market({t.trade for t in trades}):
        return []
    out = []
    for t in trades:
        if t.trade not in market_basis.MARKET_TRADES:
            continue
        q, note = market_calc(
            pyeong=None,
            area_m2=area_m2,
            area_basis="exclusive" if area_basis == "exclusive" else "supply",
            **market_basis.trade_input(t.trade, grade, mok_items, part),
        )
        out.append((t.trade, q, note))
    for t in trades:
        if t.trade in FLOOR_MARKET:
            out.append((t.trade, *_floor_quote(area_m2, area_basis, pyeong, t)))
    return sorted(out, key=lambda x: TRADE_ORDER.index(x[0]))


FLOOR_MARKET = {"floor": ("마루", "maru")}


def _floor_quote(
    area_m2: Decimal, area_basis: str, pyeong: Decimal, t: StandardTradeOut
) -> tuple[market_quote.Quote, str]:
    """마루(강마루) 시장 단가 견적: 바닥 참고 금액(floor_quotes)과 같은 계산이에요.
    데코타일은 시장 실견적이 없어 표준견적서 줄을 시장 견적 모양으로 옮겨요"""
    if any(ln.key == "deco" for ln in t.lines):
        return _floor_market(pyeong, t), "공급 평형 기준 · 데코타일은 표준견적서 그대로"
    q, note = market_calc(
        pyeong=None,
        area_m2=area_m2,
        area_basis="exclusive" if area_basis == "exclusive" else "supply",
        **market_basis.trade_input(t.trade, None, None),
    )
    tr = replace(q.trades[0], key=t.trade, name=FLOOR_MARKET[t.trade][0])
    # 표본 수는 235건 전체가 아니라 그 바닥재 줄이 있는 견적서 수(강마루 155건)
    n = FLOOR_2026H2.market[FLOOR_MARKET[t.trade][1]].quotes
    return replace(q, trades=[tr], quotes=n), note


_FLOOR_KIND = {
    "labor": "labor",
    "deco": "labor",
    "meal": "expense",
    "ship": "expense",
}  # deco = 깔기 품


def _floor_market(pyeong: Decimal, t: StandardTradeOut) -> market_quote.Quote:
    """데코타일 표준견적서 줄(합계에 들어가는 줄) → 시장 견적 모양. 금액 · 합계는 저장된 표준견적서 값 그대로.
    모은 업체 견적서가 없어 표본 수는 0(화면은 표준일위대가 · 팀 가정값으로 안내)"""
    name = FLOOR_MARKET[t.trade][0]
    lines = [
        market_quote.QLine(
            item=ln.key,
            group="base",
            name=ln.name,
            spec="",
            kind=_FLOOR_KIND.get(ln.key, "material"),  # type: ignore[arg-type]
            qty=ln.qty or Decimal(0),
            unit=ln.unit,
            unit_price=ln.unit_price or 0,
            amount=ln.amount or 0,
            qty_why="까는 면적(전용면적 × 바닥 비율) · 표준일위대가 소요량",
            price_why=ln.source,
            note="",
        )
        for ln in t.lines
        if ln.state in ("included", "separate") and ln.amount is not None
    ]
    by = {
        k: sum_won(x.amount for x in lines if x.kind == k) for k in ("material", "labor", "expense")
    }
    net = sum_won(x.amount for x in lines)
    trade = market_quote.QTrade(
        t.trade, name, by["material"], by["labor"], by["expense"], net, Decimal(1), lines
    )  # type: ignore[arg-type]
    rooms, baths = market_quote.default_rooms(pyeong)
    return market_quote.Quote(
        pyeong=pyeong,
        rooms=rooms,
        baths=baths,
        doors=0,
        trades=[trade],
        options=[],
        material=by["material"],
        labor=by["labor"],
        expense=by["expense"],
        net=net,
        overheads=[],
        cut=0,
        supply=t.supply,
        vat=t.vat,
        total=t.total,
        per_pyeong=won(Decimal(t.total) / pyeong) if pyeong else 0,
        quotes=0,  # 데코타일은 모은 업체 견적서가 없어요(표준일위대가 · 팀 가정 자재값)
        version=FLOOR_2026H2.version,
    )


async def market_parts_for(
    s: AsyncSession, user: User, project_id: uuid.UUID
) -> list[tuple[str, market_quote.Quote, str]]:
    """GET /v2/projects/{id}/market-quotes: 남의 것은 404."""
    st = await standard_for(s, user, project_id)
    p = await project_service.get_for(s, user, project_id)
    mok = list(p.trades.mokgong.items) if p.trades.mokgong else None
    return market_parts_of(st, mok, market_part(p))


async def market_for(
    s: AsyncSession, user: User, project_id: uuid.UUID
) -> tuple[market_quote.Quote, str] | None:
    """GET /v2/projects/{id}/market-quote · AI 칸: 남의 것은 404. 고른 목공 할 곳을 맞춰 넣어요."""
    st = await standard_for(s, user, project_id)
    p = await project_service.get_for(s, user, project_id)
    mok = list(p.trades.mokgong.items) if p.trades.mokgong else None
    return market_of(st, mok, market_part(p))


# ---- 업체 실측 견적서: 업체 양식 파일 + 요약 칸. 실측 요청(visit) 확인 · 상태 바꾸기는 visit.service가 한다 ----

MISSING = {
    "files": "견적서 파일을 하나 이상 올려 주세요.",
    "entered_amount": "낼 금액을 넣어 주세요.",
    "vat_mode": "넣은 금액이 부가세 포함인지 골라 주세요.",
}  # 보낼 때 꼭 있어야 하는 칸. 실측한 날 · 공사 기간 · 유효기간은 선택


async def _quote_files(
    s: AsyncSession, quote_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[VendorQuoteFile, File]]]:
    out: dict[uuid.UUID, list[tuple[VendorQuoteFile, File]]] = {i: [] for i in quote_ids}
    if not quote_ids:
        return out
    q = (
        select(VendorQuoteFile, File)
        .join(File, File.id == VendorQuoteFile.file_id)
        .where(VendorQuoteFile.quote_id.in_(quote_ids))
        .order_by(VendorQuoteFile.sort)
    )
    for qf, f in (await s.execute(q)).all():
        out[qf.quote_id].append((qf, f))
    return out


def _quote_out(q: VendorQuote, files: list[tuple[VendorQuoteFile, File]]) -> VendorQuoteOut:
    return VendorQuoteOut(
        id=q.id,
        code=q.code,
        version=q.version,
        sent_at=q.sent_at,
        measured_on=q.measured_on,
        entered_amount=q.entered_amount,
        vat_mode=q.vat_mode,
        supply=q.supply,
        vat=q.vat,
        total=q.total,
        days=q.days,
        valid_until=q.valid_until,
        created_at=q.created_at,
        updated_at=q.updated_at,
        incl_removal=q.incl_removal,
        incl_waste=q.incl_waste,
        paper_spec=q.paper_spec,
        warranty_months=q.warranty_months,
        incl_moving=q.incl_moving,
        incl_baseboard=q.incl_baseboard,
        customer_ack_at=q.customer_ack_at,
        files=[
            QuoteFileOut(
                file_id=f.id,
                filename=f.filename,
                content_type=f.content_type,
                size=f.size,
                sort=qf.sort,
            )
            for qf, f in files
        ],
    )


async def _versions(s: AsyncSession, visit_id: uuid.UUID) -> list[VendorQuote]:
    q = (
        select(VendorQuote)
        .where(VendorQuote.visit_id == visit_id)
        .order_by(VendorQuote.version.desc())
        .execution_options(populate_existing=True)
    )
    return list((await s.execute(q)).scalars().all())


async def vendor_quotes(
    s: AsyncSession, visit_id: uuid.UUID
) -> tuple[VendorQuoteOut | None, list[VendorQuoteOut]]:
    """(임시 저장본, 보낸 버전들 최신 먼저)"""
    rows = await _versions(s, visit_id)
    files = await _quote_files(s, [r.id for r in rows])
    draft = next((_quote_out(r, files[r.id]) for r in rows if r.sent_at is None), None)
    return draft, [_quote_out(r, files[r.id]) for r in rows if r.sent_at is not None]


async def save_draft(
    s: AsyncSession,
    visit_id: uuid.UUID,
    owner_id: uuid.UUID,
    data: QuoteDraftIn,
    today: date,
    exempt_only: bool,
) -> None:
    """임시 저장본을 통째로 바꾼다(없으면 다음 버전으로 만든다). commit은 부르는 쪽이 한다."""
    if exempt_only and data.vat_mode not in (None, "exempt"):
        raise AppError(422, "vat_mode", "면세 업체는 면세로만 적을 수 있어요.")
    if data.measured_on is not None and data.measured_on > today:
        raise AppError(422, "measured_on", "실측한 날은 오늘까지만 고를 수 있어요.")
    if data.measured_on and data.valid_until and data.valid_until < data.measured_on:
        raise AppError(422, "valid_until", "유효기간은 실측한 날 뒤로 골라 주세요.")
    files = await files_service.owned(s, owner_id, data.file_ids, lock=True)
    if any(i not in files or files[i].kind != "quote_doc" for i in data.file_ids):
        raise AppError(422, "file", "올린 견적서 파일을 다시 확인해 주세요.")
    rows = await _versions(s, visit_id)
    draft = next((r for r in rows if r.sent_at is None), None)
    if data.file_ids:  # 같은 요청의 앞 버전 파일은 다시 붙일 수 있다
        used = (
            select(VendorQuoteFile.file_id)
            .join(VendorQuote, VendorQuote.id == VendorQuoteFile.quote_id)
            .where(VendorQuoteFile.file_id.in_(data.file_ids), VendorQuote.visit_id != visit_id)
        )
        if (await s.execute(used)).first():
            raise AppError(409, "file_used", "다른 견적서에 붙인 파일이에요.")
    if draft is None:
        if rows:  # 다시 올리기: 같은 번호에 버전만 올린다
            code, version = rows[0].code, rows[0].version + 1
        else:
            no = int(await s.scalar(text("select nextval('vendor_quote_code_seq')")))
            code, version = f"Q-{today:%y%m}-{no:04d}", 1
        draft = VendorQuote(id=uuid7(), visit_id=visit_id, code=code, version=version)
        s.add(draft)
    simplified = await _simplified(s, owner_id)
    money = (
        _money(data.entered_amount, data.vat_mode, simplified)
        if data.entered_amount is not None and data.vat_mode is not None
        else None
    )
    draft.measured_on = data.measured_on
    draft.entered_amount = data.entered_amount
    draft.vat_mode = data.vat_mode
    draft.supply, draft.vat, draft.total = (
        (money.supply, money.vat, money.total) if money else (None, None, None)
    )
    draft.days = data.days
    draft.valid_until = data.valid_until
    # v3 '포함됐나요?' 칩 (D21)
    draft.incl_removal = data.incl_removal
    draft.incl_waste = data.incl_waste
    draft.incl_moving = data.incl_moving
    draft.incl_baseboard = data.incl_baseboard
    draft.paper_spec = data.paper_spec
    draft.warranty_months = data.warranty_months
    draft.updated_at = now_utc()
    await s.flush()
    await s.execute(delete(VendorQuoteFile).where(VendorQuoteFile.quote_id == draft.id))
    s.add_all(
        [VendorQuoteFile(quote_id=draft.id, file_id=i, sort=n) for n, i in enumerate(data.file_ids)]
    )
    await s.flush()


async def _simplified(s: AsyncSession, vendor_id: uuid.UUID | None) -> bool:
    return vendor_id is not None and await vendor_service.tax_kind_of(s, vendor_id) == "simplified"


def _money(amount: int, mode: str, simplified: bool) -> Money:
    """업체가 적은 금액 → 공급가 · 부가세 · 합계(계산 엔진). 간이과세 업체는 부가세를 따로 붙이지 않아
    낸 금액이 곧 합계다(L02: from_entered(금액, 'included', rate=0))."""
    if simplified:
        return from_entered(amount, "included", rate=Decimal(0))
    return from_entered(amount, mode)


async def _valid_soon_jobs(s: AsyncSession, q: VendorQuote, rows: list[VendorQuote]) -> None:
    """보낸 버전의 유효기간 3일 · 1일 전 18:00 고객 알림 일(D20)을 넣는다(이미 지난 시각은 빼고).
    같은 요청의 앞 버전 일은 거둔다(처리 함수도 최신 버전인지 다시 본다)."""
    now = now_utc()
    for old in rows:
        if old.id != q.id and old.sent_at is not None:
            await jobs_service.cancel(s, now=now, kind=VALID_SOON, ref_id=old.id)
    if q.valid_until is None:
        return
    for at in deadline.valid_soon_at(q.valid_until):
        if at > now:
            await jobs_service.add(s, kind=VALID_SOON, ref_id=q.id, run_at=at)


async def seal_draft(
    s: AsyncSession, visit_id: uuid.UUID, today: date, *, vendor_id: uuid.UUID | None = None
) -> VendorQuote:
    """임시 저장본을 보낸 버전으로 굳힌다. 빠진 칸은 칸별로 422. commit은 부르는 쪽이 한다.
    금액은 보낼 때 계산 엔진으로 한 번 더 센다(간이과세면 부가세 0, L02). 유효기간 알림 일도 같은 트랜잭션에.
    vendor_id를 안 주면 견적서 파일을 올린 업체로 본다(파일은 그 업체 것만 붙는다)."""
    rows = await _versions(s, visit_id)
    draft = next((r for r in rows if r.sent_at is None), None)
    files = (await _quote_files(s, [draft.id]))[draft.id] if draft else []
    missing = [k for k in MISSING if k == "files" and not files]
    if draft is not None:
        missing += [k for k in MISSING if k != "files" and getattr(draft, k) is None]
    else:
        missing = list(MISSING)
    if missing:
        raise AppError(
            422,
            "missing",
            MISSING[missing[0]],
            fields=[{"loc": [k], "msg": MISSING[k]} for k in missing],
        )
    if draft.valid_until is not None and draft.valid_until < today:
        msg = "견적 유효기간이 지났어요. 날짜를 다시 골라 주세요."
        raise AppError(422, "valid_until", msg, fields=[{"loc": ["valid_until"], "msg": msg}])
    simplified = await _simplified(s, vendor_id or files[0][1].owner_id)
    # 보낼 때 한 번 더 계산 엔진으로
    money = _money(draft.entered_amount, draft.vat_mode, simplified)
    res = await s.execute(
        update(VendorQuote)
        .where(VendorQuote.id == draft.id, VendorQuote.sent_at.is_(None))
        .values(sent_at=now_utc(), supply=money.supply, vat=money.vat, total=money.total)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        raise AppError(409, "invalid_state", "이미 보낸 견적서예요.")
    await _valid_soon_jobs(s, draft, rows)
    return draft


async def sent_briefs(
    s: AsyncSession, visit_ids: list[uuid.UUID]
) -> dict[uuid.UUID, QuoteBriefOut]:
    """요청마다 보낸 최신 견적서 요약"""
    if not visit_ids:
        return {}
    q = (
        select(VendorQuote)
        .where(VendorQuote.visit_id.in_(visit_ids), VendorQuote.sent_at.is_not(None))
        .order_by(VendorQuote.visit_id, VendorQuote.version.desc())
        .ext(distinct_on(VendorQuote.visit_id))
    )
    return {
        r.visit_id: QuoteBriefOut(
            id=r.id,
            code=r.code,
            version=r.version,
            total=r.total,
            days=r.days,
            valid_until=r.valid_until,
            sent_at=r.sent_at,
        )
        for r in (await s.execute(q)).scalars()
    }


async def sent_versions(
    s: AsyncSession, visit_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[VendorQuoteOut]]:
    """요청마다 보낸 버전들 (최신 먼저, 파일 포함). 임시 저장본은 넣지 않는다."""
    out: dict[uuid.UUID, list[VendorQuoteOut]] = {i: [] for i in visit_ids}
    if not visit_ids:
        return out
    q = (
        select(VendorQuote)
        .where(VendorQuote.visit_id.in_(visit_ids), VendorQuote.sent_at.is_not(None))
        .order_by(VendorQuote.visit_id, VendorQuote.version.desc())
    )
    rows = list((await s.execute(q)).scalars().all())
    files = await _quote_files(s, [r.id for r in rows])
    for r in rows:
        out[r.visit_id].append(_quote_out(r, files[r.id]))
    return out


async def quote_file(
    s: AsyncSession, file_id: uuid.UUID, quote_id: uuid.UUID | None = None
) -> tuple[VendorQuote, File] | None:
    """견적서에 붙은 파일과 그 견적서 버전 (내줘도 되는지는 visit.service가 정한다).
    파일은 같은 요청의 여러 버전에 붙을 수 있어서, quote_id를 주면 그 버전으로 찾는다."""
    q = (
        select(VendorQuote, File)
        .join(VendorQuoteFile, VendorQuoteFile.quote_id == VendorQuote.id)
        .join(File, File.id == VendorQuoteFile.file_id)
        .where(VendorQuoteFile.file_id == file_id)
    )
    if quote_id is not None:
        q = q.where(VendorQuote.id == quote_id)
    row = (await s.execute(q.limit(1))).first()
    return (row[0], row[1]) if row else None


async def get_quote(s: AsyncSession, quote_id: uuid.UUID) -> VendorQuote | None:
    return await s.get(VendorQuote, quote_id)


async def ack(s: AsyncSession, quote_id: uuid.UUID, now: datetime) -> bool:
    """고객 확인(= 실측 완료, 12/2 #286): 보낸 최신 버전에 한 번만. 조건부 UPDATE라 동시에 두 번이면 한쪽만 True,
    그 사이 업체가 새 버전을 보냈으면 False"""
    newer = aliased(VendorQuote)
    q = (
        update(VendorQuote)
        .where(
            VendorQuote.id == quote_id,
            VendorQuote.sent_at.is_not(None),
            VendorQuote.customer_ack_at.is_(None),
            ~select(newer.id)
            .where(
                newer.visit_id == VendorQuote.visit_id,
                newer.version > VendorQuote.version,
                newer.sent_at.is_not(None),
            )
            .exists(),
        )
        .values(customer_ack_at=now)
        .returning(VendorQuote.id)
    )
    return (await s.execute(q)).first() is not None


async def newer_sent(s: AsyncSession, q: VendorQuote) -> bool:
    """같은 요청에 더 새 버전을 보냈나(옛 버전 확인을 막아요)"""
    r = select(VendorQuote.id).where(
        VendorQuote.visit_id == q.visit_id,
        VendorQuote.version > q.version,
        VendorQuote.sent_at.is_not(None),
    )
    return (await s.execute(r.limit(1))).first() is not None


async def has_draft(s: AsyncSession, visit_id: uuid.UUID) -> bool:
    q = select(VendorQuote.id).where(
        VendorQuote.visit_id == visit_id, VendorQuote.sent_at.is_(None)
    )
    return (await s.execute(q)).first() is not None


async def sent_by_version(
    s: AsyncSession, visit_id: uuid.UUID, version: int
) -> QuoteBriefOut | None:
    """그 요청의 보낸 버전 하나 (업체 확정이 그 버전을 고정한다)"""
    q = select(VendorQuote).where(
        VendorQuote.visit_id == visit_id,
        VendorQuote.version == version,
        VendorQuote.sent_at.is_not(None),
    )
    r = (await s.execute(q)).scalar_one_or_none()
    return _brief(r) if r else None


async def briefs_by_id(
    s: AsyncSession, quote_ids: list[uuid.UUID]
) -> dict[uuid.UUID, QuoteBriefOut]:
    if not quote_ids:
        return {}
    rows = (await s.execute(select(VendorQuote).where(VendorQuote.id.in_(quote_ids)))).scalars()
    return {r.id: _brief(r) for r in rows}


def _brief(r: VendorQuote) -> QuoteBriefOut:
    return QuoteBriefOut(
        id=r.id,
        code=r.code,
        version=r.version,
        total=r.total,
        days=r.days,
        valid_until=r.valid_until,
        sent_at=r.sent_at,
    )


async def standard_versions(s: AsyncSession, project_id: uuid.UUID) -> list[StandardQuote]:
    """이 집 표준견적서 모든 버전 (공정 · 버전 순). 서류 목록에 쓴다."""
    q = (
        select(StandardQuote)
        .where(StandardQuote.project_id == project_id)
        .order_by(StandardQuote.trade, StandardQuote.version)
    )
    return list((await s.execute(q)).scalars().all())


# ---- 견적서 유효기간 '곧 지나요' 고객 알림 (D20). 처리 함수는 quote/jobs.py ----

# 요청 상태 · 업체 이름만 읽는다(읽기 조인). visit은 위층이라 모듈을 import하지 않는다
_VISITS = table(
    "visits",
    column("id"),
    column("status"),
    column("project_id"),
    column("vendor_name"),
    column("trade"),  # 알림 링크 ?trade=(#249 리뷰)
)


async def on_valid_soon(
    s: AsyncSession, quote_id: uuid.UUID, run_at: datetime, now: datetime
) -> uuid.UUID | None:
    """유효기간 3일 · 1일 전 18:00: 고객이 아직 고를 수 있는 견적서(요청이 quoted · 그 요청의 최신 보낸 버전 ·
    유효기간 안)면 고객 알림 한 줄. 돌려주는 값: 알림을 받은 고객 id, 이미 보냈거나 상황이 바뀌었으면 None.
    commit은 부르는 쪽(worker)이 한다."""
    q = await s.get(VendorQuote, quote_id, populate_existing=True)
    if q is None or q.sent_at is None or q.valid_until is None:
        return None
    left = (q.valid_until - now.astimezone(SEOUL).date()).days
    if left < 0:
        return None
    latest = await s.scalar(
        select(VendorQuote.id)
        .where(VendorQuote.visit_id == q.visit_id, VendorQuote.sent_at.is_not(None))
        .order_by(VendorQuote.version.desc())
        .limit(1)
    )
    v = (
        await s.execute(
            select(
                _VISITS.c.status, _VISITS.c.project_id, _VISITS.c.vendor_name, _VISITS.c.trade
            ).where(_VISITS.c.id == q.visit_id)
        )
    ).first()
    if latest != q.id or v is None or v.status != "quoted":
        return None
    owner = (await project_service.briefs(s, [v.project_id]))[v.project_id].owner_id
    key = f"{VALID_SOON}:{q.id}:{run_at.astimezone(SEOUL):%Y%m%d}"
    sent = select(Notification.id).where(
        Notification.user_id == owner, Notification.dedup_key == key
    )
    if (await s.execute(sent)).first() is not None:
        return None
    when = f"{left}일 남았어요" if left > 0 else "오늘까지예요"
    await notify_service.add(
        s,
        user_id=owner,
        kind=VALID_SOON,
        body=f"{v.vendor_name} 견적서 유효기간이 {when}",
        link=catalog.link(VALID_SOON, pid=v.project_id, trade=v.trade),
        dedup_key=key,
        project_id=v.project_id,
    )
    return owner
