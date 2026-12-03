"""재재 전체 탭 흐름: 목공 · 도배를 고른 고객이 실측 → 확정 → 공사 날짜 → 공사 끝까지 가는 동안
overview.flow(공정끼리 넘겨주는 말)가 단계마다 맞는지, 순서가 엇갈린 집에서 꼬이지 않는지."""

import uuid
from datetime import timedelta

from app.calc.schedule import workdays
from tests.conftest import query
from tests.helpers import use
from tests.test_final_plan import DOB, MOK, OFF, TODAY, accept, after, proposal_of, run, two
from tests.test_visit_inbox import login


def flow(api, pid: str) -> list[tuple[str, str | None, str]]:
    got = api.get(f"/projects/{pid}/overview").json()["flow"]
    print("\n".join(f"  {x['on'] or '지금':>10} {x['kind']:<14} {x['text']}" for x in got))
    return [(x["kind"], x["trade"], x["text"]) for x in got]


def kinds(lines) -> list[str]:
    return [k for k, _, _ in lines]


def finish(api, customer, pid: str, did: str, email: str, trade: str) -> None:
    """공사 날짜를 지난날로 당기고 업체 '끝냄' → 고객 확인"""
    query(
        "update deals set start_date = current_date - 3, end_date = current_date - 1 where id = $1",
        uuid.UUID(did),
    )
    login(api, email)
    assert api.post(f"/vendor/jobs/{did}/done").status_code == 200
    use(api, customer)
    r = api.post(f"/projects/{pid}/deals/{did}/check", json={"result": "done"})
    assert r.status_code == 200, (trade, r.text)


def test_journey_in_order_to_all_done(api):
    """목공 날짜 → 도배 날짜 → 목공 끝 → 도배 끝: 넘겨주는 말이 그때그때 맞아요"""
    customer, pid, dm, dd = two(api)
    print("\n[1] 두 공정 확정")
    one = flow(api, pid)
    assert {k for k in kinds(one)} >= {"standard", "asked", "quoted", "deal"}
    assert "order" not in kinds(one) and "handoff_dates" not in kinds(one)

    print("[2] 목공 날짜 수락")
    xm = proposal_of(api, "barum@mitjip.test", dm, MOK)
    use(api, customer)
    assert accept(api, pid, dm, xm, 0).status_code == 200
    two_ = flow(api, pid)
    (h,) = [x for x in two_ if x[0] == "handoff_dates"]
    assert h[1] == "dobae" and "도배 공사 날짜는 그 뒤로" in h[2]

    print("[3] 도배 날짜도 수락(목공 뒤)")
    xd = proposal_of(api, "maru@mitjip.test", dd, DOB)
    use(api, customer)
    assert accept(api, pid, dd, xd, 1).status_code == 200
    three = flow(api, pid)
    (h,) = [x for x in three if x[0] == "handoff_dates"]
    # 도배 날짜가 이미 정해졌으면 '그 뒤로 잡아요'가 아니라 이어지는 날을 알려요
    assert "그 뒤로 잡아요" not in h[2] and "도배 공사는" in h[2], h[2]
    assert kinds(three).index("handoff_dates") > kinds(three).index("dates")  # 도배 날짜 뒤에 서요

    print("[4] 목공 공사 끝")
    finish(api, customer, pid, dm, "barum@mitjip.test", "mokgong")
    four = flow(api, pid)
    assert ("handoff_done", "dobae") in [(k, t) for k, t, _ in four]
    assert "handoff_dates" not in kinds(four)

    print("[5] 도배 공사 끝")
    finish(api, customer, pid, dd, "maru@mitjip.test", "dobae")
    five = flow(api, pid)
    assert kinds(five)[-1] == "all_done"
    assert "handoff_done" not in kinds(five)
    o = api.get(f"/projects/{pid}/overview").json()
    assert o["phase"] == "done" and o["money"]["all_confirmed"] is True


def test_back_trade_dated_first_does_not_say_wrong_order(api):
    """도배 날짜를 먼저 수락한 집: '목공 먼저 진행' 대신 도배 시작 전에 목공을 끝내야 한다고 알려요"""
    customer, pid, dm, dd = two(api)
    w = workdays(TODAY + timedelta(days=1), 6, OFF)
    dob = run(w[5])
    xd = proposal_of(api, "maru@mitjip.test", dd, dob)
    use(api, customer)
    assert accept(api, pid, dd, xd, 0).status_code == 200
    print("\n[도배 먼저 수락]")
    lines = flow(api, pid)
    now = [x for x in lines if x[0] in ("order", "before_dates")]
    assert len(now) == 1, lines
    kind, trade, text = now[0]
    # 도배 날짜가 이미 정해졌으니 '목공 먼저 진행'이 아니라 도배 시작 전에 목공을 끝내야 한다는 말
    assert (kind, trade) == ("before_dates", "dobae")
    assert "목공 공사는 그 전에 끝나야" in text, text
    # 목공을 그 뒤에 잡으면 수락이 막히는 것과 같은 말
    mok = after(dob[1])
    proposal_of(api, "barum@mitjip.test", dm, mok)
    use(api, customer)
    t = api.get(f"/projects/{pid}/schedule").json()["trades"][0]
    assert [c["trade"] for c in t["fit"]["conflicts"]] == ["dobae"]


def test_front_reselected_after_back_dated(api):
    """도배 날짜까지 정한 뒤 목공을 다시 고르면: 목공은 다시 업체 단계, 안내는 도배 전에 목공을 끝내기"""
    customer, pid, dm, dd = two(api)
    xm = proposal_of(api, "barum@mitjip.test", dm, MOK)
    xd = proposal_of(api, "maru@mitjip.test", dd, DOB)
    use(api, customer)
    assert accept(api, pid, dm, xm, 0).status_code == 200
    assert accept(api, pid, dd, xd, 1).status_code == 200
    r = api.post(f"/projects/{pid}/deals/{dm}/reselect")
    print("\n[목공 다시 고르기]", r.status_code, r.json().get("error", {}).get("message"))
    lines = flow(api, pid)
    if r.status_code == 200:
        assert "handoff_dates" not in kinds(lines)
        assert any(k in ("order", "before_dates") for k in kinds(lines)), lines


def test_overview_standard_per_trade_is_compare_basis(api):
    """개요 금액의 공정별 표준견적서 · 합계 = 실측 비교 기준 · 서류(전체 탭 · 공정 탭이 이 값을 써요)"""
    _customer, pid, _dm, _dd = two(api)
    money = api.get(f"/projects/{pid}/overview").json()["money"]
    per = {m["trade"]: m["standard"] for m in money["by_trade"]}
    assert set(per) == {"mokgong", "dobae"} and all(per.values())
    for trade, won in per.items():
        assert api.get(f"/projects/{pid}/quotes?trade={trade}").json()["standard_total"] == won
    assert money["standard_total"] == sum(per.values())
    assert api.get(f"/projects/{pid}/docs").json()["standard_total"] == money["standard_total"]


# ---- 바닥(마루) 공정까지: 공정 순서 목공 → 마루 → 도배 ----


def floor_home(api, floor: dict):
    """목공 · 도배 + 마루를 고르고, 세 공정 모두 업체를 확정한 집"""
    from tests.helpers import signup
    from tests.test_deal import confirm
    from tests.test_final_plan import BOTH, visit_of
    from tests.test_project import body as project_body
    from tests.test_quote_compare import quote
    from tests.test_visit_request import SHARE, listed, send
    from tests.test_visit_vendors import NOWON_32

    m = listed(api, "barum@mitjip.test", "바름집수리", trades=["mokgong"])
    a = listed(api, "maru@mitjip.test", "마루와벽")
    (ft,) = floor
    f = listed(api, "badak@mitjip.test", "바닥장인", trades=[ft])
    customer = signup(api, "home@mitjip.test")
    r = api.post("/projects", json=project_body(**{**NOWON_32, "trades": {**BOTH, **floor}}))
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert send(api, pid, [a], share_contact_ids=[a], **SHARE).status_code == 201
    assert send(api, pid, [m], trade="mokgong").status_code == 201
    r = send(api, pid, [f], trade=ft)
    assert r.status_code == 201, r.text
    deals = {}
    for trade, email, won in (
        ("mokgong", "barum@mitjip.test", 1_200_000),
        ("dobae", "maru@mitjip.test", 3_080_000),
        (ft, "badak@mitjip.test", 2_500_000),
    ):
        login(api, email)
        quote(api, visit_of(pid, trade), won)
    use(api, customer)
    for trade in ("mokgong", "dobae", ft):
        r = confirm(api, pid, visit_of(pid, trade))
        assert r.status_code == 200, (trade, r.text)
        deals[trade] = r.json()["deal"]["id"]
    return customer, pid, deals


def test_maru_goes_between_mokgong_and_dobae(api):
    """마루 공사: 목공 → 마루 → 도배로 넘겨줘요(도배 → 마루가 아니에요)"""
    customer, pid, deals = floor_home(api, {"floor": {"kind": "maru"}})
    o = api.get(f"/projects/{pid}/overview").json()
    assert [t["trade"] for t in o["trades"]] == ["mokgong", "floor", "dobae"]
    xm = proposal_of(api, "barum@mitjip.test", deals["mokgong"], MOK)
    use(api, customer)
    assert accept(api, pid, deals["mokgong"], xm, 0).status_code == 200
    print("\n[마루 공사: 목공 날짜 수락]")
    lines = flow(api, pid)
    hand = [(k, t) for k, t, _ in lines if k.startswith("handoff")]
    assert hand == [("handoff_dates", "floor")], lines  # 목공 다음은 마루
    floor_dates = after(MOK[1])
    xf = proposal_of(api, "badak@mitjip.test", deals["floor"], floor_dates)
    use(api, customer)
    assert accept(api, pid, deals["floor"], xf, 1).status_code == 200
    print("[마루 날짜 수락]")
    lines = flow(api, pid)
    hand = [(k, t, x) for k, t, x in lines if k.startswith("handoff")]
    assert [(k, t) for k, t, _ in hand] == [("handoff_dates", "floor"), ("handoff_dates", "dobae")]
    assert "마루" in hand[1][2] and "도배 공사 날짜는 그 뒤로" in hand[1][2], hand


def test_floor_home_standard_is_one_source(api):
    """마루(강마루 · 데코타일)가 섞여도 표준견적서는 한 출처: 개요 공정별 값 = 실측 비교 기준, 합계 = 공정별 합"""
    for floor in ({"floor": {"kind": "maru"}}, {"floor": {"kind": "deco"}}):
        query("truncate users cascade")
        _customer, pid, _deals = floor_home(api, floor)
        money = api.get(f"/projects/{pid}/overview").json()["money"]
        per = {m["trade"]: m["standard"] for m in money["by_trade"]}
        assert len(per) == 3 and all(v for v in per.values()), per
        for trade, won in per.items():
            cmp = api.get(f"/projects/{pid}/quotes?trade={trade}").json()
            assert cmp["standard_total"] == won, (trade, cmp["standard_total"], won)
        assert money["standard_total"] == sum(per.values())
        docs = api.get(f"/projects/{pid}/docs").json()
        assert docs["standard_total"] == money["standard_total"]
