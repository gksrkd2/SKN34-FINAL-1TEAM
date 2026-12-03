"""가견적 · 견적서 '표준견적서보다 몇 %'의 기준 = 화면이 보여 주는 그 공정 표준견적서(#252 리뷰).
도배가 있으면 화면 · 기준 모두 시장 단가예요. 부분 공사도 고른 공간 몫으로 센 시장 단가(2026-11-30).
목공만 하는 공사도 시장 단가예요(2026-12-01)."""

import pytest

from app.refprice.market_basis import screen_market
from tests.helpers import signup
from tests.test_project import body as v2_body
from tests.test_v3_project_home import HOME, PART, create

MOK_PART = {"mokgong_scope": "partial", "mokgong_spaces": ["master", "living"]}


@pytest.mark.parametrize(
    ("trades", "dobae", "mok", "want"),
    [
        ({"dobae"}, "full", None, True),
        ({"dobae"}, "partial", None, True),  # 부분도 공간 몫 시장 단가
        ({"dobae", "mokgong"}, "full", "full", True),
        ({"dobae", "mokgong"}, "full", "partial", True),
        ({"dobae", "mokgong"}, "partial", "full", True),
        ({"mokgong"}, None, "full", True),  # 목공만도 시장 단가(2026-12-01)
        ({"mokgong"}, None, "partial", True),
        ({"floor"}, None, None, True),
        ({"tile"}, None, None, False),  # 시장 단가 자료가 없는 공정
    ],
)
def test_screen_market_rule(trades, dobae, mok, want):
    assert screen_market(trades, dobae, mok) is want


def screen_standard(api, pid: str, trade: str) -> int:
    """화면이 고르는 그 공정 표준견적서 금액(frontend boardLink.stdSource · lib/api/quote.ts와 같은 규칙):
    공정이 둘이면 공정별 시장 단가가 모든 공정에 있을 때만 그 값, 하나면 시장 단가 견적이 있으면 그 값, 아니면 공공 기준"""
    st = api.get(f"/projects/{pid}/standard").json()
    public = {t["trade"]: t["total"] for t in st["trades"]}
    if len(public) > 1:
        parts = {
            x["trade"]: x["quote"]["total"]
            for x in api.get(f"/v2/projects/{pid}/market-quotes").json()["parts"]
        }
        return parts[trade] if set(parts) == set(public) else public[trade]
    market = api.get(f"/v2/projects/{pid}/market-quote").json()
    return market["total"] if market else public[trade]


def basis(api, pid: str, trade: str) -> int:
    r = api.get(f"/projects/{pid}/vendors", params={"trade": trade})
    assert r.status_code == 200, r.text
    return r.json()["standard_total"]


CASES = {
    "도배 전체": (HOME, ["dobae"]),
    "도배 부분": (PART, ["dobae"]),
    "도배 · 목공 전체": ({**HOME, "mokgong": ["molding", "base"]}, ["dobae", "mokgong"]),
    "도배 전체 + 목공 부분": (
        {**HOME, "mokgong": ["door", "molding"], **MOK_PART},
        ["dobae", "mokgong"],
    ),
    "도배 부분 + 목공 전체": ({**PART, "mokgong": ["molding", "base"]}, ["dobae", "mokgong"]),
}


@pytest.mark.parametrize("name", list(CASES))
def test_vendor_basis_equals_screen_standard(api, name):
    body, trades = CASES[name]
    signup(api, "basis@mitjip.test")
    r = create(api, body)
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    for t in trades:
        assert basis(api, pid, t) == screen_standard(api, pid, t), (name, t)


def test_mokgong_only_basis_equals_screen_standard(api):
    """목공만 하는 공사: 화면 · % 기준 모두 시장 단가(2026-12-01)"""
    signup(api, "mok-only@mitjip.test")
    r = create(api, v2_body(trades={"mokgong": {"spaces": ["a"], "items": ["molding", "base"]}}))
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert api.get(f"/v2/projects/{pid}/market-quote").json() is not None
    assert basis(api, pid, "mokgong") == screen_standard(api, pid, "mokgong")


def test_reviewed_case_is_market_on_both_sides(api):
    """리뷰 재현(도배 전체 + 목공 부분): 이제 화면 · % 기준 모두 시장 단가예요.
    도배는 전체라 도배만 하는 공사와 같은 금액, 목공은 고른 공간 몫이라 전체 목공보다 작아요"""
    signup(api, "review@mitjip.test")
    pid = create(api, {**HOME, "mokgong": ["door", "molding"], **MOK_PART}).json()["id"]
    parts = {
        x["trade"]: x["quote"]["total"]
        for x in api.get(f"/v2/projects/{pid}/market-quotes").json()["parts"]
    }
    assert basis(api, pid, "dobae") == parts["dobae"]
    assert basis(api, pid, "mokgong") == parts["mokgong"]
    full = create(api, {**HOME, "mokgong": ["door", "molding"]}).json()["id"]
    full_parts = {
        x["trade"]: x["quote"]["total"]
        for x in api.get(f"/v2/projects/{full}/market-quotes").json()["parts"]
    }
    assert parts["dobae"] == full_parts["dobae"] and parts["mokgong"] < full_parts["mokgong"]


def test_partial_dobae_is_market_times_space_share(api):
    """도배 부분(거실 · 주방 벽): 시장 단가 parts가 와서 화면 · 기준이 같고, 전체보다 작아요"""
    signup(api, "part@mitjip.test")
    pid = create(api, PART).json()["id"]
    parts = api.get(f"/v2/projects/{pid}/market-quotes").json()["parts"]
    assert [x["trade"] for x in parts] == ["dobae"]
    assert "고른 공간 몫" in parts[0]["quote"]["area_note"]
    full = create(api, HOME).json()["id"]
    whole = api.get(f"/v2/projects/{full}/market-quotes").json()["parts"][0]["quote"]["total"]
    assert 0 < parts[0]["quote"]["total"] < whole
