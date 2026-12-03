"""#207 표준견적서 기준 = 업체 견적서 시장 단가(2026-11-26 팀 결정): 비교 기준 금액이 화면의 시장 단가 견적과 같고,
목공을 고른 공사는 시장 단가 견적에 목공도 들어가요. 부분 공사는 고른 공간 몫으로 센 시장 단가(2026-11-30)."""

from decimal import Decimal

from app.quote.service import market_calc
from app.refprice.market_basis import basis_total, mok_base, mok_options, partial_input
from tests.helpers import signup
from tests.test_project import body as v2_body
from tests.test_v3_project_home import HOME, create


def test_basis_is_the_market_quote_total():
    q, _ = market_calc(pyeong=None, area_m2=Decimal("69.4"), area_basis="supply", wallpaper="silk")
    assert basis_total("dobae", "69.4", "supply", "basic", "full") == q.total
    economy = basis_total("dobae", "69.4", "supply", "economy", "full")
    assert economy is not None and economy < q.total  # 합지가 더 싸요
    part = partial_input("partial", ["living", "kitchen"], ["wall"])
    small = basis_total("dobae", "69.4", "supply", "basic", "partial", part=part)
    assert small is not None and 0 < small < q.total  # 부분: 공간 몫 × 벽 몫
    assert basis_total("mokgong", "69.4", "supply", None, "full")


def test_mokgong_project_market_quote_has_both_trades(api):
    signup(api)
    dobae = create(api, HOME).json()["id"]
    both = create(api, v2_body())  # 옛 몸통: 도배 + 목공
    assert both.status_code == 201, both.text
    a = api.get(f"/v2/projects/{dobae}/market-quote").json()
    b = api.get(f"/v2/projects/{both.json()['id']}/market-quote").json()
    assert [t["name"] for t in a["trades"]] == ["도배"]
    assert {t["name"] for t in b["trades"]} == {"도배", "목공 (문 포함)"} and b["total"] > a[
        "total"
    ]


def test_mokgong_options_follow_chosen_items(api):
    """고른 목공 할 곳만 시장 단가 선택 항목으로: 몰딩 · 걸레받이만이면 방문 교체 · 보드 보수는 꺼요"""
    signup(api)
    p = create(api, v2_body()).json()  # 목공 할 곳: 몰딩 · 걸레받이
    q = api.get(f"/v2/projects/{p['id']}/market-quote").json()
    on = {o["key"] for o in q["options"] if o["on"]}
    assert "doors" not in on and "board" not in on


def test_mokgong_basis_counts_only_chosen_items():
    """목공 비교 기준도 고른 목공 할 곳만: 몰딩 · 걸레받이만이면 문 · 중문 · 단열을 넣지 않아요(넣으면 4배쯤 커져요)"""
    only, _ = market_calc(
        pyeong=None,
        area_m2=Decimal(84),
        area_basis="exclusive",
        dobae=False,
        mokgong=True,
        options=frozenset(),
    )
    got = basis_total("mokgong", "84", "exclusive", None, "full", ["molding", "base"])
    assert got == only.total
    assert got < basis_total("mokgong", "84", "exclusive", None, "full")  # 모르면 흔한 것
    with_door = basis_total("mokgong", "84", "exclusive", None, "full", ["molding", "door"])
    assert with_door is not None and with_door > got


def test_market_parts_are_per_trade_and_sum_up(api):
    """공정 탭: 공정마다 그 공정만 계산한 표준견적서와 그 합계. 남의 공사는 404"""
    signup(api, "parts@mitjip.test")
    both = create(api, v2_body())  # 도배 + 목공
    assert both.status_code == 201, both.text
    pid = both.json()["id"]
    r = api.get(f"/v2/projects/{pid}/market-quotes")
    assert r.status_code == 200, r.text
    got = r.json()
    assert {x["trade"] for x in got["parts"]} == {"dobae", "mokgong"}
    for x in got["parts"]:
        assert [t["key"] for t in x["quote"]["trades"]] == [x["trade"]]  # 그 공정 줄만
        assert x["quote"]["total"] > 0
    assert got["total"] == sum(x["quote"]["total"] for x in got["parts"])
    # 공정 탭 금액 = 그 공정 업체 목록의 가견적 % 기준(같은 계산 한 곳, market_basis.trade_input)
    for x in got["parts"]:
        r = api.get(f"/projects/{pid}/vendors", params={"trade": x["trade"]})
        assert r.status_code == 200, r.text
        assert r.json()["standard_total"] == x["quote"]["total"]
    signup(api, "other-parts@mitjip.test")
    assert api.get(f"/v2/projects/{pid}/market-quotes").status_code == 404


def test_mokgong_basis_follows_molding_and_skirting_choice():
    """몰딩 · 걸레받이도 고른 것만: 하나를 빼면 비교 기준이 줄고, 화면 표준견적서와 같은 값이에요(#215 리뷰 후속)"""
    both = basis_total("mokgong", "84", "exclusive", None, "full", ["molding", "base"])
    mold = basis_total("mokgong", "84", "exclusive", None, "full", ["molding"])
    skirt = basis_total("mokgong", "84", "exclusive", None, "full", ["base"])
    door = basis_total("mokgong", "84", "exclusive", None, "full", ["door"])
    assert both is not None and mold is not None and skirt is not None and door is not None
    assert mold < both and skirt < both and mold != skirt
    assert door < basis_total(
        "mokgong", "84", "exclusive", None, "full", ["molding", "base", "door"]
    )
    for items, got in ((["molding"], mold), (["base"], skirt), (["door"], door)):
        q, _ = market_calc(
            pyeong=None,
            area_m2=Decimal(84),
            area_basis="exclusive",
            dobae=False,
            mokgong=True,
            options=mok_options(items),
            **mok_base(items),
        )
        assert q.total == got
        names = [ln.item for t in q.trades for ln in t.lines]
        assert ("1302" in names) == ("molding" in items) and ("1304" in names) == ("base" in items)
