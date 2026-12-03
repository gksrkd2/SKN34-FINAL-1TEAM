"""고객이 고른 공종 조합 7가지(도배 · 목공 · 마루, 도배도 선택 사항): 모두 시장 단가 표준견적서.

조합마다 본다:
1. 화면 표준견적서가 시장 단가인지(그 공정만 하는 시장 단가 견적 금액과 같음)
2. 가견적 '표준견적서보다 몇 %'의 기준이 화면 표준견적서와 같은지
3. 공종별 금액을 합친 값이 전체 금액과 같은지(2026-11-27 팀 결정)
"""

import pytest

from app.refprice.market_basis import basis_total
from tests.helpers import signup
from tests.test_basis_matches_screen import basis, screen_standard
from tests.test_v3_project_home import HOME, create

MOK = ["molding", "base"]
COMBOS = {
    "도배": ["dobae"],
    "목공": ["mokgong"],
    "마루": ["floor"],
    "목공 · 마루": ["mokgong", "floor"],
    "도배 · 목공": ["dobae", "mokgong"],
    "도배 · 마루": ["dobae", "floor"],
    "도배 · 목공 · 마루": ["dobae", "mokgong", "floor"],
}


def body(trades: list[str]) -> dict:
    """고객이 고른 공종만 켠 기본 정보(도배를 안 고르면 벽지도 없음)"""
    b = {**HOME, "dobae": "dobae" in trades}
    if "dobae" not in trades:
        b.pop("grade")
    if "mokgong" in trades:
        b["mokgong"] = MOK
    if "floor" in trades:
        b["floor"] = "maru"
    return b


def market(trade: str) -> int:
    """그 공정 하나만 하는 시장 단가 견적 합계(부가세 포함)"""
    got = basis_total(
        trade,
        HOME["area_m2"],
        HOME["area_basis"],
        HOME["grade"] if trade == "dobae" else None,
        "full",
        MOK if trade == "mokgong" else None,
    )
    assert got is not None, trade
    return got


def test_seven_combos_cover_every_choice():
    assert len(COMBOS) == 7
    assert {tuple(sorted(x)) for x in COMBOS.values()} == {
        tuple(sorted(c))
        for n in (1, 2, 3)
        for c in __import__("itertools").combinations(["dobae", "mokgong", "floor"], n)
    }


@pytest.mark.parametrize("name", list(COMBOS))
def test_combo_is_market_on_screen_and_basis_and_sums(api, name):
    trades = COMBOS[name]
    signup(api, "combo@mitjip.test")
    r = create(api, body(trades))
    assert r.status_code == 201, r.text
    p = r.json()
    pid = p["id"]
    chosen = {t for t, v in p["trades"].items() if v is not None}
    assert chosen == set(trades), name  # 고른 공종만

    q = api.get(f"/v2/projects/{pid}/market-quotes").json()
    parts = {x["trade"]: x["quote"]["total"] for x in q["parts"]}
    assert set(parts) == set(trades), name  # 고른 공정마다 시장 단가
    assert q["total"] == sum(parts.values()), name  # 3. 합 = 전체

    for t in trades:
        assert parts[t] == market(t), (name, t)  # 그 공정만 하는 시장 단가와 같음
        assert screen_standard(api, pid, t) == parts[t], (name, t)  # 1. 화면도 시장 단가
        assert basis(api, pid, t) == parts[t], (name, t)  # 2. % 기준 = 화면 금액
