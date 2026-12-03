"""프로젝트(집 정보) 만들기 · 보기 · 고치기.

표준견적서는 quote, 공정표는 schedule이 이 프로젝트를 읽어 만든다(rev가 바뀌면 새 버전).
v3: 몸통은 지금 화면(ProjectCreate)과 v3 기본 정보(HomeInfoIn, 손님 계산과 같은 칸) 둘 다 받는다.
손님 답 옮기기는 Idempotency-Key(= projects.client_key)로 한 번만 만든다(dev-03).
"""

import re
import uuid
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.files import service as files_service
from app.project import repository as repo
from app.project.models import (
    CHECK_KEYS,
    CHECK_LABELS,
    FACES,
    SPACE_NAMES,
    Project,
    ProjectCheck,
    ProjectFile,
    ProjectSpace,
    ProjectTrade,
    ProjectTradeSpace,
)
from app.project.schemas import (
    DobaeOut,
    EmdOut,
    FloorOut,
    HomeInfoIn,
    HomeInfoOut,
    MokgongOut,
    PhotoOut,
    ProjectBrief,
    ProjectCheckOut,
    ProjectCreate,
    ProjectListItem,
    ProjectOut,
    SiteIn,
    SiteOut,
    SizeIn,
    SpaceOut,
    TileOut,
    TradesOut,
    WhenIn,
    check_home,
)
from app.shared.clock import now_utc
from app.shared.errors import AppError, app_error
from app.shared.regions import emd_list, is_region, region_label

LOCKED = "실측을 요청한 뒤에는 집 정보를 고칠 수 없어요."
Body = ProjectCreate | HomeInfoIn


async def _check(
    s: AsyncSession,
    owner: User,
    data: ProjectCreate,
    today: date,
    project_id: uuid.UUID | None = None,
) -> None:
    """만들기 · 고치기가 같이 쓰는 검사. 파일은 내가 올린 것, 종류가 맞는 것,
    다른 프로젝트에 안 붙은 것만(고칠 때는 이 프로젝트에 붙은 것은 괜찮다)."""
    if not is_region(data.sido, data.sgg):
        raise AppError(422, "region", "지역을 다시 골라 주세요.")
    if data.built_year is not None and data.built_year > today.year:
        raise AppError(422, "built_year", "준공 연도를 다시 확인해 주세요.")
    if data.when.start is not None and data.when.start < today:
        raise AppError(422, "past_date", "오늘 이후 날짜를 골라 주세요.")
    latest = date(today.year + 2, today.month, min(today.day, 28))
    if any(d is not None and d > latest for d in (data.when.start, data.when.end)):
        raise AppError(422, "far_date", "2년 안의 날짜를 골라 주세요.")
    photo_ids = [p.file_id for p in data.photos]
    files = await files_service.owned(s, owner.id, photo_ids + list(data.plans))
    if any(i not in files or files[i].kind != "photo" for i in photo_ids) or any(
        i not in files or files[i].kind != "plan" for i in data.plans
    ):
        raise AppError(422, "file", "올린 사진 · 도면을 다시 확인해 주세요.")
    ids = photo_ids + list(data.plans)
    used = (
        await repo.attached_file_ids(s, ids)
        if project_id is None
        else await repo.attached_elsewhere(s, ids, project_id)
    )
    if used:
        raise AppError(409, "file_used", "이미 다른 프로젝트에 붙인 파일이 있어요.")


def _fill(p: Project, data: ProjectCreate) -> None:
    p.sido = data.sido
    p.sgg = data.sgg
    p.house_type = data.house_type
    p.built_year = data.built_year
    p.size_band = data.size.band
    p.area_basis = data.size.basis
    p.area_m2 = data.size.m2
    p.balcony_ext = data.balcony_ext
    p.start_kind = data.when.kind
    p.start_date = data.when.start
    p.end_date = data.when.end
    p.occupied = data.occupied
    p.budget = data.budget
    p.emd = None  # v3 칸 (v2 몸통으로 고치면 v3 기본 정보가 없어진다)
    p.budget_won = None


def _fill_home(p: Project, data: HomeInfoIn) -> None:
    """v3 기본 정보 → 프로젝트 칸. 면적은 ㎡ + 기준만, 희망일은 날짜 · 모름만 쓴다(data-model 3장)."""
    p.sido = data.sido
    p.sgg = data.sgg
    p.emd = data.emd
    p.house_type = data.housing
    p.built_year = None
    p.size_band = None
    p.area_basis = data.area_basis
    p.area_m2 = data.area_m2
    p.balcony_ext = False
    p.start_kind = "date" if data.start_date else "unknown"
    p.start_date = data.start_date
    p.end_date = None
    p.occupied = data.occupied
    p.budget = None
    p.budget_won = data.budget_won
    p.title = data.title


async def _write_home_parts(s: AsyncSession, p: Project, data: HomeInfoIn) -> None:
    """도배 공정 한 줄(범위 · 면 · 벽지) + 부분 공사면 고른 공간(종류)과 공정 × 공간 연결.
    목공 할 곳을 골랐으면 목공 공정 한 줄(#193). 부분 목공이면 목공 × 공간 연결도 둔다(공간 행은 공정끼리 같이 씀).
    마루 자재를 골랐으면 마루 공정 한 줄(자재 하나만), 타일 할 곳을 골랐으면 타일 공정 한 줄을 더한다."""
    kind_id: dict[str, uuid.UUID] = {}
    dobae_spaces = data.spaces if data.dobae else []  # 도배를 안 하면 도배 공간은 쓰지 않아요(12/1)
    for i, kind in enumerate(dict.fromkeys([*dobae_spaces, *data.mokgong_spaces])):
        row = ProjectSpace(project_id=p.id, name=SPACE_NAMES[kind], sort=i, kind=kind)
        s.add(row)
        await s.flush()
        kind_id[kind] = row.id
    ids = [kind_id[k] for k in dobae_spaces]
    if data.dobae:
        s.add(
            ProjectTrade(
                project_id=p.id,
                trade=data.trade,
                items=[],
                grade=data.grade,
                scope=data.scope,
                faces=[f for f in FACES if f in data.faces],
            )
        )
    if data.mokgong:
        s.add(
            ProjectTrade(
                project_id=p.id,
                trade="mokgong",
                items=list(data.mokgong),
                scope=data.mokgong_scope,
            )
        )
    if data.floor:
        s.add(ProjectTrade(project_id=p.id, trade="floor", items=[data.floor]))
    if data.tile:
        s.add(ProjectTrade(project_id=p.id, trade="tile", items=list(data.tile)))
    await s.flush()
    if data.dobae:
        s.add_all([ProjectTradeSpace(project_id=p.id, trade=data.trade, space_id=i) for i in ids])
    if data.mokgong:
        s.add_all(
            [
                ProjectTradeSpace(project_id=p.id, trade="mokgong", space_id=kind_id[k])
                for k in data.mokgong_spaces
            ]
        )


async def _write_parts(s: AsyncSession, p: Project, data: ProjectCreate) -> None:
    space_id: dict[str, uuid.UUID] = {}
    for i, sp in enumerate(data.spaces):
        row = ProjectSpace(project_id=p.id, name=sp.name, sort=i)
        s.add(row)
        await s.flush()
        space_id[sp.key] = row.id

    if data.trades.floor:
        s.add(ProjectTrade(project_id=p.id, trade="floor", items=[data.trades.floor.kind]))
    if data.trades.tile:
        s.add(ProjectTrade(project_id=p.id, trade="tile", items=list(data.trades.tile.items)))
    for trade, t in (("dobae", data.trades.dobae), ("mokgong", data.trades.mokgong)):
        if t is None:
            continue
        s.add(
            ProjectTrade(
                project_id=p.id,
                trade=trade,
                items=list(getattr(t, "items", [])),
                grade=getattr(t, "grade", None),
            )
        )
        await s.flush()
        s.add_all(
            [
                ProjectTradeSpace(project_id=p.id, trade=trade, space_id=space_id[k])
                for k in t.spaces
            ]
        )

    s.add_all(
        [
            ProjectFile(
                file_id=ph.file_id,
                project_id=p.id,
                space_id=space_id[ph.space],
                role="photo",
                sort=i,
            )
            for i, ph in enumerate(data.photos)
        ]
    )
    s.add_all(
        [
            ProjectFile(file_id=fid, project_id=p.id, space_id=None, role="plan", sort=i)
            for i, fid in enumerate(data.plans)
        ]
    )


async def _commit(s: AsyncSession) -> None:
    try:
        await s.commit()
    except IntegrityError as exc:  # 같은 사진으로 동시에 두 번 만들면 파일 PK가 막는다
        await s.rollback()
        if "uq_projects_client_key" in str(exc.orig):  # 같은 멱등 키 (잠금을 지나 온 드문 경우)
            raise app_error("in_progress") from exc
        raise AppError(409, "file_used", "이미 다른 프로젝트에 붙인 파일이 있어요.") from exc


async def _validate(
    s: AsyncSession,
    owner: User,
    data: Body,
    today: date,
    project_id: uuid.UUID | None = None,
) -> None:
    """몸통 모양에 맞춰 검사한다(v3: 지역 · 동 · 희망일, 지금 화면: 지역 · 날짜 · 파일)."""
    if isinstance(data, HomeInfoIn):
        check_home(data, today)
    else:
        await _check(s, owner, data, today, project_id)


async def _write(s: AsyncSession, p: Project, data: Body) -> None:
    """칸 · 공간 · 공정 · 파일을 쓴다 (고치기면 부르는 쪽이 먼저 지운다)."""
    if isinstance(data, HomeInfoIn):
        _fill_home(p, data)
    else:
        _fill(p, data)
    s.add(p)
    await s.flush()
    if isinstance(data, HomeInfoIn):
        await _write_home_parts(s, p, data)
    else:
        await _write_parts(s, p, data)


async def create_once(
    s: AsyncSession, owner: User, data: Body, today: date, key: uuid.UUID | None = None
) -> tuple[ProjectOut, bool]:
    """공사 만들기. key(Idempotency-Key)가 같은 공사가 있으면 그 공사를 돌려준다(새로 만들지 않음).
    같은 키 요청이 아직 처리 중이면 409 in_progress. 돌려주는 값: (공사, 새로 만들었는지)."""
    if key is not None:
        got = await repo.by_client_key(s, owner.id, key)
        if got is None:
            if not await repo.try_key_lock(s, owner.id, key):
                raise app_error("in_progress")
            got = await repo.by_client_key(s, owner.id, key)  # 잠그는 사이 먼저 끝났을 수 있다
        if got is not None:
            return await _out(s, got), False
    await _validate(s, owner, data, today)
    no = await repo.next_code_no(s)
    v3 = isinstance(data, HomeInfoIn)
    source = ("guest" if key is not None else "member") if v3 else "v2"
    p = Project(
        owner_id=owner.id,
        code=f"MJ-{today:%y%m}-{no:04d}",
        source=source,
        client_key=key,
    )
    await _write(s, p, data)
    await _commit(s)
    return await _out(s, p), True


async def create(
    s: AsyncSession, owner: User, data: Body, today: date, key: uuid.UUID | None = None
) -> ProjectOut:
    return (await create_once(s, owner, data, today, key))[0]


async def update(
    s: AsyncSession, owner: User, project_id: uuid.UUID, data: Body, today: date
) -> ProjectOut:
    """집 정보 고치기: 실측을 요청하기 전까지만(뒤에는 409 locked). 공간 · 공정 · 파일은 통째로 바꾸고
    rev를 올린다(표준견적서 · 공정표가 새 버전이 된다). 만든 길(source)은 그대로 둔다."""
    p = await repo.get_for_update(s, project_id)
    if p is None or p.owner_id != owner.id:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    if p.locked_at is not None:
        raise app_error("locked", LOCKED)
    await _validate(s, owner, data, today, project_id)
    p.rev += 1
    await repo.clear_parts(s, p.id)
    await s.flush()
    await _write(s, p, data)
    await _commit(s)
    return await _out(s, p)


async def lock(s: AsyncSession, project_id: uuid.UUID) -> None:
    """프로젝트 행을 잠근다. 같은 집의 상태 변경은 프로젝트 → 요청 · 확정 행 → 제안 · 요청 행 순서로
    잠가 줄 선다(알림 insert의 project_id FK도 이 행을 잡으므로 먼저 잡는다). commit은 부르는 쪽이."""
    if await repo.get_for_update(s, project_id) is None:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")


async def lock_for_visit(
    s: AsyncSession, project_id: uuid.UUID, unit: tuple[str, str, str] | None = None
) -> Project:
    """실측 요청을 넣기 전에 부른다: 프로젝트 행을 잠그고(같은 프로젝트의 요청이 줄 선다),
    아직 안 잠겼으면 locked_at을 찍는다. 연락처를 보내면 아파트 이름 · 동 · 호수(unit)도 적는다.
    commit은 부르는 쪽이 한다."""
    p = await repo.get_for_update(s, project_id)
    if p is None:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    if p.locked_at is None:
        p.locked_at = now_utc()
    if unit is not None:
        p.apt_name, p.dong, p.ho = unit
    return p


def _size(p: Project) -> SizeIn:
    return SizeIn(band=p.size_band) if p.size_band else SizeIn(basis=p.area_basis, m2=p.area_m2)


def _home(p: Project, spaces: list, trades: list, links: list) -> HomeInfoOut | None:
    """v3 기본 정보(넣은 그대로). v3 몸통으로 만든 공사만(source guest · member), v2 공사는 None.
    동은 비어 있을 수 있다(지금 화면은 시 · 군 · 구까지만 받는다)."""
    t = next((t for t in trades if t.trade == "dobae"), None)
    # 도배 없이 만든 v3 공사(12/1)도 기본 정보를 돌려줘요. 공정이 하나도 없으면 비워요
    if p.source == "v2" or not trades or p.area_m2 is None or p.area_basis is None:
        return None
    linked = {link.space_id for link in links if link.trade == "dobae"}
    mok_linked = {link.space_id for link in links if link.trade == "mokgong"}
    mok = next((x for x in trades if x.trade == "mokgong"), None)
    return HomeInfoOut(
        trade="dobae",
        dobae=t is not None,
        scope=t.scope if t else "full",
        spaces=[sp.kind for sp in spaces if sp.kind and sp.id in linked],
        faces=list(t.faces) if t else ["wall", "ceiling"],
        housing=p.house_type,
        sido=p.sido,
        sgg=p.sgg,
        emd=p.emd,
        area_m2=p.area_m2,
        area_basis=p.area_basis,
        occupied=p.occupied,
        grade=t.grade if t else None,
        budget_won=p.budget_won,
        start_date=p.start_date,
        mokgong=list(mok.items) if mok else [],
        mokgong_scope=mok.scope if mok else "full",
        mokgong_spaces=[sp.kind for sp in spaces if sp.kind and sp.id in mok_linked],
        floor=next((x.items[0] for x in trades if x.trade == "floor" and x.items), None),
        tile=next((list(x.items) for x in trades if x.trade == "tile"), []),
        title=p.title,
    )


async def _out(s: AsyncSession, p: Project) -> ProjectOut:
    spaces, trades, links, files = await repo.parts(s, p.id)
    tr = TradesOut()
    for t in trades:
        ids = [link.space_id for link in links if link.trade == t.trade]
        if t.trade == "dobae":
            tr.dobae = DobaeOut(spaces=ids, grade=t.grade)
        elif t.trade == "floor":
            tr.floor = FloorOut(kind=t.items[0])
        elif t.trade == "tile":
            tr.tile = TileOut(items=list(t.items))
        else:
            tr.mokgong = MokgongOut(spaces=ids, items=list(t.items), scope=t.scope)
    return ProjectOut(
        source=p.source,
        emd=p.emd,
        budget_won=p.budget_won,
        home=_home(p, spaces, trades, links),
        id=p.id,
        code=p.code,
        rev=p.rev,
        locked=p.locked_at is not None,
        sido=p.sido,
        sgg=p.sgg,
        region=region_label(p.sido, p.sgg),
        house_type=p.house_type,
        built_year=p.built_year,
        size=_size(p),
        balcony_ext=p.balcony_ext,
        when=WhenIn(kind=p.start_kind, start=p.start_date, end=p.end_date),
        occupied=p.occupied,
        budget=p.budget,
        spaces=[SpaceOut(id=sp.id, name=sp.name) for sp in spaces],
        trades=tr,
        photos=[
            PhotoOut(file_id=f.file_id, space_id=f.space_id) for f in files if f.role == "photo"
        ],
        plans=[f.file_id for f in files if f.role == "plan"],
        created_at=p.created_at,
    )


async def get_for(s: AsyncSession, user: User, project_id: uuid.UUID) -> ProjectOut:
    p = await repo.get(s, project_id)
    if p is None or (p.owner_id != user.id and user.role != "admin"):
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    return await _out(s, p)


def emds(sido: str, sgg: str) -> list[EmdOut]:
    """GET /regions/{sido}/{sgg}: 읍면동 목록(B6 자료, 법정동 코드 순). 자료가 없는 시 · 군 · 구는 404."""
    rows = emd_list(sido, sgg)
    if not rows:
        raise app_error("not_found", "동 목록이 없는 지역이에요.")
    return [EmdOut(name=r["name"], code=r["code"]) for r in rows]


async def get_out(s: AsyncSession, project_id: uuid.UUID) -> ProjectOut:
    """권한 확인 없이 읽는다. 업체 확정처럼 부르는 쪽이 이미 권한을 확인했을 때만 쓴다."""
    p = await repo.get(s, project_id)
    if p is None:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    return await _out(s, p)


async def list_mine(s: AsyncSession, user: User) -> list[ProjectListItem]:
    rows = await repo.list_by_owner(s, user.id)
    trades = await repo.trades_of(s, [p.id for p in rows])
    return [
        ProjectListItem(
            id=p.id,
            code=p.code,
            region=region_label(p.sido, p.sgg),
            size=_size(p),
            trades=sorted(trades[p.id]),
            created_at=p.created_at,
            title=p.title,
        )
        for p in rows
    ]


async def briefs(s: AsyncSession, project_ids: list[uuid.UUID]) -> dict[uuid.UUID, ProjectBrief]:
    """실측 요청을 받은 업체 쪽에 쓰는 집 요약 (권한은 부르는 쪽이 요청으로 확인한다)."""
    if not project_ids:
        return {}
    return {
        p.id: ProjectBrief(
            id=p.id,
            code=p.code,
            owner_id=p.owner_id,
            owner_name=name,
            owner_phone=phone,
            sido=p.sido,
            sgg=p.sgg,
            region=region_label(p.sido, p.sgg),
            occupied=p.occupied,
            when=WhenIn(kind=p.start_kind, start=p.start_date, end=p.end_date),
            apt_name=p.apt_name,
            dong=p.dong,
            ho=p.ho,
        )
        for p, name, phone in await repo.with_owners(s, project_ids)
    }


# ---- 공사 전에 할 일 체크 ----


async def checks(s: AsyncSession, project_id: uuid.UUID) -> list[ProjectCheckOut]:
    """체크 목록 (권한은 부르는 쪽이 먼저 확인한다)"""
    rows = {
        c.key: c
        for c in (
            await s.execute(select(ProjectCheck).where(ProjectCheck.project_id == project_id))
        ).scalars()
    }
    return [
        ProjectCheckOut(
            key=k,
            label=CHECK_LABELS[k],
            done=k in rows,
            done_at=rows[k].done_at if k in rows else None,
        )
        for k in CHECK_KEYS
    ]


async def set_check(
    s: AsyncSession, user: User, project_id: uuid.UUID, key: str, done: bool
) -> list[ProjectCheckOut]:
    """체크 켜기 · 끄기 (만든 고객만). 두 번 켜도 한 줄(PK), 없는 것을 꺼도 그대로."""
    p = await get_for(s, user, project_id)
    if user.role != "customer":
        raise AppError(403, "forbidden", "고객만 체크할 수 있어요.")
    if done:
        await s.execute(
            insert(ProjectCheck)
            .values(project_id=p.id, key=key, by_id=user.id)
            .on_conflict_do_nothing(index_elements=["project_id", "key"])
        )
    else:
        await s.execute(
            delete(ProjectCheck).where(ProjectCheck.project_id == p.id, ProjectCheck.key == key)
        )
    await s.commit()
    return await checks(s, p.id)


# ---- 현장 정보 (주차 · 엘리베이터 · 출입 방법) ----

# 출입 방법 칸에 적으면 안 되는 것: 비밀번호 · 네 자리 넘는 숫자(공동현관 번호 · 전화번호) · 동호수. 채팅으로 알리게 한다
# 동 · 호 바로 뒤 말은 '동쪽' · '1호기' · '3호선'만 받는다("101동 쪽문" · "203호 기다릴게요"는 막는다)
# "101-203"처럼 줄표로 쓴 동호수도 막는다
# 네 자리 넘는 숫자는 앞에서 잡으므로 동 · 호 앞 숫자는 1~3자리로 묶는다(긴 숫자열에서 느려지지 않게, CodeQL)
SITE_SECRET = re.compile(
    r"비밀\s*번호|비번|\d{4,}"
    r"|(?<!\d)\d{1,3}\s*동(?!쪽)|(?<!\d)\d{1,3}\s*호(?![기선])"
    r"|(?<!\d)\d{2,4}\s*-\s*\d{3,4}(?!\d)"
)
SITE_SECRET_MSG = (
    "비밀번호 · 연락처 · 동호수는 여기에 적지 말고, 실측이 잡힌 뒤 채팅으로 알려 주세요."
)


def _site(p, *, with_note: bool = True) -> SiteOut:
    return SiteOut(
        parking=p.parking, elevator=p.elevator, entry_note=p.entry_note if with_note else None
    )


async def site(s: AsyncSession, user: User, project_id: uuid.UUID) -> SiteOut:
    """GET /projects/{id}/site (만든 고객만, 남의 것은 404)"""
    p = await repo.get(s, project_id)
    if p is None or p.owner_id != user.id:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    return _site(p)


async def set_site(s: AsyncSession, user: User, project_id: uuid.UUID, data: SiteIn) -> SiteOut:
    """PUT /projects/{id}/site: 통째로 바꾼다(비운 칸은 지움). 집 정보 잠금(실측 요청 뒤)과 상관없이 고칠 수 있다:
    견적 · 공정표 계산에 쓰지 않는 칸이다."""
    p = await repo.get(s, project_id)
    if p is None or p.owner_id != user.id:
        raise AppError(404, "not_found", "프로젝트를 찾을 수 없어요.")
    note = (data.entry_note or "").strip() or None
    if note and SITE_SECRET.search(note):
        raise app_error(
            "invalid", SITE_SECRET_MSG, fields=[{"loc": ["entry_note"], "msg": SITE_SECRET_MSG}]
        )
    p.parking, p.elevator, p.entry_note = data.parking, data.elevator, note
    await s.commit()
    return _site(p)


async def site_for(s: AsyncSession, project_id: uuid.UUID, *, with_note: bool) -> SiteOut | None:
    """업체가 보는 현장 정보. 권한은 부르는 쪽이 먼저 확인한다. 출입 방법은 with_note일 때만(실측 확정 뒤).
    아무것도 안 적었으면 None"""
    p = await repo.get(s, project_id)
    if p is None:
        return None
    out = _site(p, with_note=with_note)
    return out if (out.parking or out.elevator or out.entry_note) else None
