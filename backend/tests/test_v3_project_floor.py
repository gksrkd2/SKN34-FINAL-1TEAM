"""마루 공정: v3 기본 정보에 마루 자재(floor)를 같이 받으면 공사가 도배 · 바닥 공정으로 만들어진다.
고치기에서 빼면 마루 공정이 없어지고, 손님 계산도 가입 뒤처럼 마루를 센다. 모르는 자재 · 장판은 422."""

import pytest

from tests.helpers import signup
from tests.test_v3_project_home import HOME, create

FLOOR = {**HOME, "floor": "maru"}
ALL = {**HOME, "mokgong": ["molding"], "floor": "maru"}  # 타일은 준비 중


def test_home_with_floor_makes_floor_trade(api):
    signup(api)
    r = create(api, FLOOR)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["trades"]["floor"] == {"kind": "maru"}
    assert p["home"]["floor"] == "maru"

    st = api.get(f"/projects/{p['id']}/standard").json()
    assert [t["trade"] for t in st["trades"]] == ["floor", "dobae"]  # 공사 순서: 마루 → 도배
    fl = st["trades"][0]
    assert [ln["key"] for ln in fl["lines"]][:4] == [
        "maru",
        "labor",
        "meal",
        "ship",
    ]  # 시장 견적 꼴
    assert st["total"] == sum(t["total"] for t in st["trades"])


def test_three_trades_in_order(api):
    signup(api)
    p = create(api, ALL).json()
    st = api.get(f"/projects/{p['id']}/standard").json()
    assert [t["trade"] for t in st["trades"]] == ["mokgong", "floor", "dobae"]


def test_patch_can_drop_floor(api):
    signup(api)
    p = create(api, FLOOR).json()
    r = api.patch(f"/projects/{p['id']}", json=HOME)
    assert r.status_code == 200, r.text
    assert r.json()["trades"]["floor"] is None and r.json()["home"]["floor"] is None
    st = api.get(f"/projects/{p['id']}/standard").json()
    assert [t["trade"] for t in st["trades"]] == ["dobae"]


def test_guest_matches_member(api):
    """손님 계산 합계 · 일수 = 가입 뒤 표준견적서 합계 · 일수"""
    signup(api)
    for home in (FLOOR, ALL, {**HOME, "floor": "deco", "occupied": True}):
        home = {**home, "start_date": None}
        g = api.post("/guest/standard", json=home)
        assert g.status_code == 200, g.text
        g = g.json()
        assert g["parts"][-1]["trade"] == "floor"
        p = create(api, home)
        assert p.status_code == 201, p.text
        st = api.get(f"/projects/{p.json()['id']}/standard").json()
        assert (g["sum"]["supply"], g["sum"]["vat"], g["sum"]["total"]) == (
            st["supply"],
            st["vat"],
            st["total"],
        )
        assert g["days"] == st["days"]


def test_unknown_floor_kind_is_422(api):
    for bad in ("tile", "jangpan"):
        r = api.post("/guest/standard", json={**HOME, "floor": bad})
        assert r.status_code == 422


def test_jangpan_trade_is_gone(api):
    """장판 공정은 뺐어요: 손님 계산 · 공사 만들기 모두 jangpan 칸이면 422"""
    signup(api)
    assert api.post("/guest/standard", json={**HOME, "jangpan": True}).status_code == 422
    assert create(api, {**HOME, "jangpan": True}).status_code == 422


def test_market_parts_include_floor(api):
    """공정별 시장 단가 표준견적서(market-quotes)에 마루도 들어가요.
    강마루 금액은 상담 바닥 참고 금액(floor_quotes)과 같은 계산이고, 데코타일은 표준견적서 그대로예요"""
    from decimal import Decimal

    from app.quote.service import floor_quotes

    signup(api)
    ref = {k: q.total for k, _, q, _ in floor_quotes(Decimal(str(HOME["area_m2"])), "supply")}
    p = create(api, {**HOME, "floor": "maru"}).json()
    parts = api.get(f"/v2/projects/{p['id']}/market-quotes").json()
    got = {x["trade"]: x["quote"]["total"] for x in parts["parts"]}
    assert set(got) == {"dobae", "floor"}
    assert got["floor"] == ref["kang"] and parts["total"] == sum(got.values())
    q = next(x["quote"] for x in parts["parts"] if x["trade"] == "floor")
    assert q["trades"][0]["key"] == "floor"
    assert [ln["item"] for ln in q["trades"][0]["lines"]][:2] == ["1101-kang", "1109"]
    # 신뢰 안내 표본 수: 도배 235건 · 강마루 155건(QA #278-3)
    n = {x["trade"]: x["quote"]["quotes"] for x in parts["parts"]}
    assert n == {"dobae": 235, "floor": 155}
    labor = [ln for ln in q["trades"][0]["lines"] if ln["kind"] == "labor"]
    assert [ln["name"] for ln in labor] == ["바닥 인건비 (보조)"]  # 마루 기사가 아니라 보조 품삯

    p = create(api, {**HOME, "floor": "deco"}).json()
    parts = api.get(f"/v2/projects/{p['id']}/market-quotes").json()
    st = api.get(f"/projects/{p['id']}/standard").json()
    std = next(t for t in st["trades"] if t["trade"] == "floor")
    deco = next(x["quote"] for x in parts["parts"] if x["trade"] == "floor")
    assert deco["total"] == std["total"]
    # 데코타일은 모은 업체 견적서가 없어요: 강마루 155건을 쓰지 않고, 줄 근거는 표준일위대가 · 팀 가정값(QA #278 추가 P2)
    assert deco["quotes"] == 0
    why = {ln["item"]: ln["price_why"] for ln in deco["trades"][0]["lines"]}
    assert "표준일위대가" in why["deco"] and "팀 가정값" in why["deco_mat"]
    assert all("시장 실견적" not in ln["qty_why"] for ln in deco["trades"][0]["lines"])


def test_plan_puts_floor_before_dobae(api):
    signup(api)
    p = create(api, FLOOR).json()
    r = api.get(f"/projects/{p['id']}/plan")
    assert r.status_code == 200, r.text
    work = [b for b in r.json()["blocks"] if b["kind"] == "work"]
    assert [b["trade"] for b in work] == ["floor", "dobae"]
    assert work[1]["start"] > work[0]["end"]


def test_patch_with_old_body_keeps_floor(api):
    """표준견적서의 벽지 바꾸기(옛 몸통 ProjectCreate)로 고쳐도 바닥 공정이 남는다"""
    signup(api)
    p = create(api, FLOOR).json()
    body = {
        "sido": p["sido"],
        "sgg": p["sgg"],
        "size": {"basis": p["size"]["basis"], "m2": p["size"]["m2"]},
        "when": {"kind": "unknown"},
        "occupied": p["occupied"],
        "spaces": [{"key": sp["id"], "name": sp["name"]} for sp in p["spaces"]]
        or [{"key": "a", "name": "거실"}],
        "trades": {
            "dobae": {"spaces": [sp["id"] for sp in p["spaces"]] or ["a"], "grade": "economy"},
            "floor": p["trades"]["floor"],
        },
    }
    r = api.patch(f"/projects/{p['id']}", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["trades"]["floor"] == {"kind": "maru"}


@pytest.mark.parametrize(
    "home",
    [
        {**HOME, "floor": "maru"},  # 공급 69.4㎡: 화면 공정별 합계 7,381,000원
        {**HOME, "mokgong": ["molding", "base"], "floor": "maru"},
    ],
)
def test_ai_standard_total_is_screen_parts_total(api, home):
    """QA #278-1: AI 표준견적서 사실(chat.tools.parts_facts)이 화면 공정별 시장 견적과 같은 금액 · 같은 공정 줄"""
    from app.chat.tools import parts_facts
    from app.quote.schemas import StandardOut
    from app.quote.service import market_parts_of

    signup(api)
    p = create(api, home).json()
    screen = api.get(f"/v2/projects/{p['id']}/market-quotes").json()
    st = StandardOut.model_validate(api.get(f"/projects/{p['id']}/standard").json())
    parts = market_parts_of(st, home.get("mokgong") or None)
    facts = parts_facts([q for _, q, _ in parts])
    assert facts.total == screen["total"]
    if "mokgong" not in home:
        assert screen["total"] == 7_381_000
    assert {ln.trade for ln in facts.lines} == {x["trade"] for x in screen["parts"]}
    # 공정별 견적은 공사 순서(목공 → 마루 → 도배)로 와요(QA #278-4)
    want = [t for t in ("mokgong", "floor", "dobae") if t in {x["trade"] for x in screen["parts"]}]
    assert [x["trade"] for x in screen["parts"]] == want
    assert "floor" in {ln.trade for ln in facts.lines}
    # 공급가 · 부가세는 공정별 값의 합이고 두 번 세지 않아요
    assert facts.supply == sum(x["quote"]["supply"] for x in screen["parts"])
    assert facts.vat == sum(x["quote"]["vat"] for x in screen["parts"])
    assert facts.supply + facts.vat == facts.total
    assert sum(ln.amount or 0 for ln in facts.lines) == facts.supply
    assert len({ln.key for ln in facts.lines}) == len(facts.lines)
