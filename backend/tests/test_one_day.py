"""하루에 몰기 제안(12/2 7A): calc.slots.one_day와 GET /projects/{id}/visits/one-day."""

from datetime import date

from app.calc.slots import one_day
from tests.helpers import signup, use
from tests.test_v3_visit_kit import WISH, add, answer, customer, d, vendor, visit_of
from tests.test_visit_inbox import login

D1, D2, D3 = date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)


def test_one_day_picks_day_most_can_come_and_spreads_halves():
    offers = {
        "a": [(D1, "am"), (D2, "am"), (D2, "pm")],
        "b": [(D2, "am"), (D3, "pm")],
        "c": [(D2, "am"), (D2, "pm")],
    }
    day, halves = one_day(offers)
    assert day == D2
    # 한 집에 같은 반나절은 한 업체만(리뷰 #304): 오전 · 오후 한 곳씩, 남은 c는 제안에서 빠짐
    assert sorted(halves.values()) == ["am", "pm"] and len(halves) == 2


def test_one_day_never_puts_two_vendors_on_same_half():
    """리뷰 #304 재현: a · c는 오전 · 오후 다 되고 b는 오전만 → b 오전 · a 또는 c 오후, 겹침 없음"""
    offers = {"a": [(D2, "am"), (D2, "pm")], "b": [(D2, "am")], "c": [(D2, "am"), (D2, "pm")]}
    day, halves = one_day(offers)
    assert day == D2 and halves["b"] == "am"
    assert len(set(halves.values())) == len(halves) == 2
    # 다섯 곳이어도 하루에 두 곳까지
    many = {k: [(D1, "am"), (D1, "pm")] for k in "abcde"}
    assert len(set(one_day(many)[1].values())) == len(one_day(many)[1]) == 2


def test_one_day_skips_half_already_taken_in_house():
    """이미 이 집에 잡힌 반나절은 빼요(_no_same_half와 같은 규칙)"""
    offers = {"a": [(D1, "am"), (D2, "am")], "b": [(D1, "pm"), (D2, "pm")]}
    assert one_day(offers, taken={(D1, "am")}) == (D2, {"a": "am", "b": "pm"})


def test_one_day_ties_go_to_earlier_day():
    offers = {"a": [(D3, "am"), (D1, "pm")], "b": [(D3, "pm"), (D1, "am")]}
    assert one_day(offers) == (D1, {"a": "pm", "b": "am"})


def test_one_day_none_when_no_day_for_two():
    assert one_day({"a": [(D1, "am")], "b": [(D2, "am")]}) is None
    assert one_day({"a": [(D1, "am")]}) is None
    assert one_day({}) is None


def test_one_day_leaves_out_vendor_who_cannot_that_day():
    day, halves = one_day({"a": [(D1, "am")], "b": [(D1, "pm")], "c": [(D3, "am")]})
    assert day == D1 and halves == {"a": "am", "b": "pm"}


def _ask(api, pid, vids):
    body = {"trade": "dobae", "vendor_ids": vids, "wish_start": d(WISH[0]), "wish_end": d(WISH[1])}
    return api.post(f"/projects/{pid}/visits", json=body)


def test_one_day_endpoint_suggests_day_for_offered_visits(api):
    a = vendor(api, "maru@mitjip.test", "마루와벽")
    b = vendor(api, "solo@mitjip.test", "솔로도배")
    token, pid = customer(api)
    for v in (a, b):
        assert add(api, pid, v).status_code == 201
    assert _ask(api, pid, [a, b]).status_code == 201
    va, vb = visit_of(pid, a), visit_of(pid, b)
    use(api, token)
    assert api.get(f"/projects/{pid}/visits/one-day").json()["day"] is None  # 아직 답 없음
    for email, v in (("maru@mitjip.test", va), ("solo@mitjip.test", vb)):
        login(api, email)
        assert answer(api, v).status_code == 200
    use(api, token)
    r = api.get(f"/projects/{pid}/visits/one-day")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["day"] is not None and out["left"] == []
    assert {x["visit_id"] for x in out["picks"]} == {va, vb}
    assert {x["half"] for x in out["picks"]} == {"am", "pm"}  # 같은 날 오전 · 오후로 나눔
    # 제안 그대로 묶음 수락이 된다
    items = [
        {"visit_id": x["visit_id"], "day": out["day"], "half": x["half"]} for x in out["picks"]
    ]
    r = api.post(f"/projects/{pid}/visits/pick-batch", json={"items": items})
    assert r.status_code == 200 and all(x["error"] is None for x in r.json()["rows"])
    # 남의 공사는 404
    signup(api, "other@mitjip.test")
    assert api.get(f"/projects/{pid}/visits/one-day").status_code == 404


def test_one_day_three_vendors_whole_suggestion_passes_pick_batch(api):
    """리뷰 #304 완료 조건: 업체 3곳이 같은 날 다 되어도 반나절이 겹치지 않고, 제안 전체를 묶음 수락하면 모두 성공"""
    emails = [
        ("t1@mitjip.test", "한벽도배"),
        ("t2@mitjip.test", "두벽도배"),
        ("t3@mitjip.test", "세벽도배"),
    ]
    vids = [vendor(api, e, n) for e, n in emails]
    token, pid = customer(api)
    for v in vids:
        assert add(api, pid, v).status_code == 201
    assert _ask(api, pid, vids).status_code == 201
    for (email, _), v in zip(emails, vids, strict=True):
        login(api, email)
        assert answer(api, visit_of(pid, v)).status_code == 200
    use(api, token)
    out = api.get(f"/projects/{pid}/visits/one-day").json()
    halves = [x["half"] for x in out["picks"]]
    assert len(halves) == 2 and len(set(halves)) == 2 and len(out["left"]) == 1
    items = [
        {"visit_id": x["visit_id"], "day": out["day"], "half": x["half"]} for x in out["picks"]
    ]
    r = api.post(f"/projects/{pid}/visits/pick-batch", json={"items": items})
    assert r.status_code == 200 and all(x["error"] is None for x in r.json()["rows"]), r.text
    # 잡힌 반나절은 다음 제안에서 빠져요: 남은 업체 하나로는 하루 몰기 제안이 없음
    assert api.get(f"/projects/{pid}/visits/one-day").json()["day"] is None
