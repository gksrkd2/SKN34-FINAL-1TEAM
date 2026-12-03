"""목공 단가표 v3(mokgong_v3, #290): 줄은 표준견적서(시장 단가 견적 235건) 목공 품목과 같고, 수량도 같은 계산.
업체 단가 x 그 수량 = 목공 가견적이라 고른 할 곳 · 평수 · 부분 공사가 바뀌어도 표준 대비 %가 흔들리지 않아요."""

import asyncio
import itertools
import uuid
from decimal import Decimal

from app.auth.models import User
from app.calc import estimate
from app.calc.common import with_vat
from app.calc.quote_diff import percent_vs
from app.db import SessionLocal
from app.project import service as project_service
from app.refprice import market_basis
from app.refprice.vendor_baseline import vendor_base
from app.shared.errors import AppError
from app.vendor import service
from tests.conftest import query
from tests.helpers import no_surprises, signup
from tests.test_v3_project_home import HOME
from tests.test_vendor_profile import URL as PROFILE
from tests.test_vendor_profile import approved_vendor, vendor_id
from tests.test_vendor_profile import body as profile_body

PRICES = "/vendor/prices"
CONFIRM = "/vendor/prices/mokgong/confirm"
ITEMS = ("molding", "base", "door", "flatten")
# 시장 중앙값 그대로인 업체 (식대는 인건비에 포함)
MOK = [
    {"key": r.key, "mode": "price", "unit_price": vendor_base(r.code).base}
    for r in estimate.MOK_V3_ROWS
    if r.key != "meal"
] + [{"key": "meal", "mode": "included", "included_in": "labor"}]
CODES = [r.code for r in estimate.MOK_V3_ROWS]


def _prices() -> dict[str, estimate.PriceV3]:
    return {x["key"]: estimate.PriceV3(**{k: v for k, v in x.items() if k != "key"}) for x in MOK}


def mok_vendor(api, email: str = "namu@mitjip.test") -> uuid.UUID:
    """승인 · 업체 정보까지 저장한 목공 업체 (노원 · 도봉). 끝나면 그 업체로 로그인해 있다."""
    approved_vendor(api, email)
    assert api.put(PROFILE, json=profile_body(trades=["mokgong"])).status_code == 200
    return vendor_id(email)


def confirm(api, lines: list[dict], base: int = 0):
    return api.post(CONFIRM, json={"base_version": base, "lines": lines})


def _run(fn):
    async def go():
        async with SessionLocal() as s:
            return await fn(s)

    return asyncio.run(go())


def _project(api, items: list[str], email: str = "home@mitjip.test", **over) -> uuid.UUID:
    signup(api, email)
    r = api.post("/projects", json={**HOME, "mokgong": items, **over})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _estimate(vid, pid):
    async def go(s):
        p = await project_service.get_out(s, pid)
        return await service.estimate_v3_for(s, vendor_id=vid, project=p, trade="mokgong")

    return _run(go)


# ---- 계산 엔진 ----


def test_rows_match_market_items_and_baseline():
    assert len(estimate.MOK_V3_ROWS) == 19 and len(set(CODES)) == 19
    for r in estimate.MOK_V3_ROWS:
        b = vendor_base(r.code)
        assert (b.key, b.unit) == (r.key, r.unit), r.code
        assert b.base > 0 and b.warn_above == b.base * 10


def test_quantities_follow_chosen_items():
    m2 = Decimal("84.9")
    molding = market_basis.mok_quantities(m2, "supply", ["molding"])
    assert set(molding) == {"1302", "1305", "1306", "1307", "1308"}  # 기본 줄은 늘
    door = market_basis.mok_quantities(m2, "supply", ["door"])
    assert {"312", "313", "314", "315", "316", "317", "319", "320"} <= set(door)
    assert "1302" not in door and "1304" not in door
    flatten = market_basis.mok_quantities(m2, "supply", ["flatten"])
    assert {"1317", "1322", "1324", "1327", "1328"} <= set(flatten)


def test_estimate_uses_only_rows_with_quantity_and_tax():
    prices = _prices()
    q = market_basis.mok_quantities(Decimal("84.9"), "supply", ["molding", "base"])
    e = estimate.estimate_v3(prices, q, grade=None, rows=estimate.MOK_V3_ROWS)
    assert [x.row.code for x in e.lines] == ["1302", "1304", "1306", "1307", "1305", "1308"]
    meal = next(x for x in e.lines if x.row.key == "meal")
    assert (meal.mode, meal.amount) == ("included", 0)
    supply = sum(x.amount for x in e.lines)
    assert (e.supply, e.total) == (supply, with_vat(supply).total) and e.paper_ok is True
    free = estimate.estimate_v3(prices, q, grade=None, exempt=True, rows=estimate.MOK_V3_ROWS)
    assert (free.vat, free.total) == (0, supply)  # 간이 · 면세(L02)


def test_included_in_work_not_chosen_is_not_an_estimate():
    """포함 대상이 고르지 않은 일이면 그 값이 어디에도 안 들어가 0원 가견적이 된다(#291 리뷰) → included_ok False"""
    prices = {
        **_prices(),
        "molding": estimate.PriceV3("included", included_in="door"),
    }
    only = market_basis.mok_quantities(Decimal("84.9"), "supply", ["molding"])
    e = estimate.estimate_v3(prices, only, grade=None, rows=estimate.MOK_V3_ROWS)
    assert e.included_ok is False and e.paper_ok is True
    both = market_basis.mok_quantities(Decimal("84.9"), "supply", ["molding", "door"])
    ok = estimate.estimate_v3(prices, both, grade=None, rows=estimate.MOK_V3_ROWS)
    assert ok.included_ok is True  # 문도 고르면 문 값에 들어가요
    assert estimate.estimate_v3(_prices(), only, grade=None, rows=estimate.MOK_V3_ROWS).included_ok


def test_dobae_paper_included_in_the_other_paper_is_not_an_estimate():
    """도배도 같은 원인: 실크 값을 합지 줄에 포함으로 두면 실크 집에는 벽지 값이 없다"""
    q = estimate.QtyV3(Decimal("21.0"), Decimal("63.0"), Decimal("5.0"))
    prices = {r.key: estimate.PriceV3("price", vendor_base(r.code).base) for r in estimate.V3_ROWS}
    prices["paper_silk"] = estimate.PriceV3("included", included_in="paper_hapji")
    assert estimate.estimate_v3(prices, q, grade="basic").included_ok is False
    assert estimate.estimate_v3(prices, q, grade="economy").included_ok is True
    prices["meal"] = estimate.PriceV3("included", included_in="labor")  # 늘 있는 줄에 포함은 그대로
    assert estimate.estimate_v3(prices, q, grade="economy").included_ok is True


def test_percent_is_steady_for_every_choice():
    """예전 목공 가견적은 할 곳 조합에 따라 표준 대비 -66% ~ +74%로 흔들렸다(#290).
    모든 줄을 시장 중앙값으로 넣으면 표준견적서의 이윤 · 공과잡비 · 보험료 몫만큼만 낮다"""
    prices = {
        r.key: estimate.PriceV3("price", vendor_base(r.code).base) for r in estimate.MOK_V3_ROWS
    }
    pcts = []
    for py in (18, 24, 32, 45, 60):
        m2 = Decimal(str(round(py * 3.3058, 1)))
        for n in range(1, 5):
            for items in itertools.combinations(ITEMS, n):
                q = market_basis.mok_quantities(m2, "supply", list(items))
                b = market_basis.basis_total("mokgong", m2, "supply", None, "full", list(items))
                e = estimate.estimate_v3(
                    prices, q, grade=None, standard_total=b, whole=True, rows=estimate.MOK_V3_ROWS
                )
                pcts.append(e.vs_standard_pct)
    assert len(pcts) == 75 and max(pcts) - min(pcts) <= Decimal(1)
    assert Decimal(-9) < min(pcts) and max(pcts) < Decimal(-6)


# ---- 업체 단가표 ----


def test_mok_table_starts_empty_with_example(api):
    mok_vendor(api)
    r = api.get(PRICES, params={"trade": "mokgong"})
    assert r.status_code == 200, r.text
    v3 = r.json()["v3"]
    assert (v3["rows_ver"], v3["version"], v3["needs_setup"], v3["example"]) == (
        "mokgong_v3",
        0,
        True,
        None,
    )
    assert [x["code"] for x in v3["lines"]] == CODES
    qty = {x["code"]: Decimal(x["example_qty"]) for x in v3["lines"]}
    assert qty["1302"] > 0 and qty["312"] > 0  # 예시: 몰딩 · 걸레받이 · 문
    assert qty["1317"] == 0  # 평탄화는 예시에 없음
    labor = next(x for x in v3["lines"] if x["code"] == "1306")
    assert labor["warn_high"] == vendor_base("1306").base * 10
    assert api.get(PRICES, params={"trade": "floor"}).json()["v3"] is None


def test_confirm_mok_v3_and_estimate_for_customer(api):
    vid = mok_vendor(api)
    r = confirm(api, MOK)
    assert r.status_code == 200, r.text
    v3 = r.json()["v3"]
    assert (v3["version"], v3["needs_setup"]) == (1, False)
    assert v3["example"]["rows_ver"] == "mokgong_v3" and v3["example"]["grade"] is None
    sets = query("select rows_ver, status, trade from vendor_price_sets")
    assert [(x["rows_ver"], x["status"], x["trade"]) for x in sets] == [
        ("mokgong_v3", "confirmed", "mokgong")
    ]
    assert _run(lambda s: service.confirmed_prices(s, [vid], "mokgong")) == {}  # 옛 길에는 없음

    pid = _project(api, ["molding", "base"])
    e = _estimate(vid, pid)
    assert [x.code for x in e.lines] == ["1302", "1304", "1306", "1307", "1305", "1308"]
    market = market_basis.basis_total(
        "mokgong", HOME["area_m2"], HOME["area_basis"], None, "full", ["molding", "base"]
    )
    assert e.vs_standard_pct == percent_vs(e.total, market)
    assert e.vs_standard_pct < 0  # 식대를 인건비에 포함(0원)한 업체

    cards = api.get(f"/projects/{pid}/vendors", params={"trade": "mokgong"})
    assert cards.status_code == 200, cards.text
    card = next(x for x in cards.json()["local"] if x["vendor_id"] == str(vid))
    assert (card["estimate_total"], card["state"]) == (e.total, "ok")
    assert Decimal(card["vs_standard_pct"]) == e.vs_standard_pct
    detail = api.get(f"/projects/{pid}/vendors/{vid}", params={"trade": "mokgong"})
    assert detail.status_code == 200 and detail.json()["estimate_v3"]["total"] == e.total

    door = _project(api, ["door"], "door@mitjip.test")
    d = _estimate(vid, door)
    assert "312" in [x.code for x in d.lines] and "1302" not in [x.code for x in d.lines]


def test_mok_confirm_is_checked(api):
    mok_vendor(api)

    def locs(r) -> list:
        assert r.status_code == 422, r.text
        return [f["loc"] for f in r.json()["error"]["fields"]]

    assert locs(confirm(api, MOK[1:])) == [["lines", MOK[0]["key"]]]  # 빈 줄
    assert ["lines", "putty"] in locs(confirm(api, [*MOK, {"key": "putty", "mode": "excluded"}]))
    nothing = [{"key": x["key"], "mode": "excluded"} for x in MOK]
    assert locs(confirm(api, nothing)) == [["lines"]]
    assert confirm(api, MOK).status_code == 200
    stale = confirm(api, MOK, base=0)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"
    assert confirm(api, MOK, base=1).status_code == 200


def test_mok_confirm_needs_the_trade_and_role(api):
    approved_vendor(api, "dobae@mitjip.test")
    assert api.put(PROFILE, json=profile_body(trades=["dobae"])).status_code == 200
    r = confirm(api, MOK)
    assert r.status_code == 409 and r.json()["error"]["code"] == "trade_not_mine"
    signup(api, "home@mitjip.test")
    assert confirm(api, MOK).status_code == 403  # 고객은 못 해요
    assert query("select count(*) n from vendor_price_sets")[0]["n"] == 0


def test_two_mok_confirms_at_the_same_time_one_is_stale(api):
    vid = mok_vendor(api)
    from app.vendor.schemas import ConfirmPricesIn

    data = ConfirmPricesIn(base_version=0, lines=MOK)

    async def one():
        async with SessionLocal() as s:
            user = await s.get(User, vid)
            return await service.confirm_prices_v3(s, user, "mokgong", data)

    async def both():
        return await asyncio.gather(one(), one(), return_exceptions=True)

    results = no_surprises(asyncio.run(both()))
    errors = [r for r in results if isinstance(r, AppError)]
    assert len(errors) == 1 and (errors[0].status, errors[0].code) == (409, "stale")
    assert query("select count(*) n from vendor_price_sets where status = 'confirmed'")[0]["n"] == 1


def test_work_the_vendor_does_not_do_is_unsupported(api):
    """문 교체를 안 하는 업체(문 줄 '빼기'): 문을 고른 고객에게는 문 값이 빠진 가견적 대신 '이 일은 안 해요'"""
    vid = mok_vendor(api)
    no_door = [
        {"key": x["key"], "mode": "excluded"} if x["key"].startswith("door") else x for x in MOK
    ]
    assert confirm(api, no_door).status_code == 200
    molding = _project(api, ["molding", "base"])
    assert _estimate(vid, molding).paper_ok is True
    door = _project(api, ["molding", "door"], "door@mitjip.test")
    assert _estimate(vid, door).paper_ok is False
    cards = api.get(f"/projects/{door}/vendors", params={"trade": "mokgong"}).json()["local"]
    assert next(x for x in cards if x["vendor_id"] == str(vid))["state"] == "paper_unsupported"
    r = api.post(f"/projects/{door}/shortlist", json={"trade": "mokgong", "vendor_id": str(vid)})
    assert r.status_code == 409 and r.json()["error"] == {
        "code": "paper_unsupported",
        "message": "이 업체는 고른 목공 일을 하지 않아요.",
    }


def test_included_in_work_not_chosen_blocks_pick_and_request(api):
    """#291 리뷰 재현: 몰딩을 문 값에 포함 · 문 20만 원 · 나머지 빼기, 고객은 몰딩만 → 0원 가견적 대신
    '가견적 준비 중'(no_estimate). 담기 · 실측 요청 409, 이미 담은 업체도 요청이 막힌다"""
    from tests.test_v3_visit_kit import ask
    from tests.test_visit_inbox import login

    email = "namu@mitjip.test"
    vid = mok_vendor(api, email)
    assert confirm(api, MOK).status_code == 200
    pid = _project(api, ["molding"])
    add = {"trade": "mokgong", "vendor_id": str(vid)}
    assert (
        api.post(f"/projects/{pid}/shortlist", json=add).status_code == 201
    )  # 정상 단가일 때 담음

    login(api, email)
    keep = {"molding": {"key": "molding", "mode": "included", "included_in": "door"}}
    odd = [
        keep.get(x["key"])
        or (
            {"key": "door", "mode": "price", "unit_price": 200_000}
            if x["key"] == "door"
            else {"key": x["key"], "mode": "excluded"}
        )
        for x in MOK
    ]
    assert confirm(api, odd, base=1).status_code == 200
    assert _estimate(vid, pid) is None

    login(api, "home@mitjip.test")
    cards = api.get(f"/projects/{pid}/vendors", params={"trade": "mokgong"}).json()["local"]
    card = next(x for x in cards if x["vendor_id"] == str(vid))
    assert (card["state"], card["estimate_total"]) == ("no_estimate", None)
    r = ask(api, str(pid), [str(vid)], trade="mokgong")
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_estimate", r.text
    assert query("select count(*) n from visits")[0]["n"] == 0

    other = _project(api, ["molding"], "other@mitjip.test")
    r = api.post(f"/projects/{other}/shortlist", json=add)
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_estimate"
