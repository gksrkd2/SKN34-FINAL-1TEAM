"""12/1: 도배를 고르지 않고 목공 · 마루만으로 손님 계산 · 공사 만들기. 도배를 고르면 벽지는 꼭, 공정은 하나 이상."""

from tests.helpers import signup
from tests.test_v3_project_home import HOME, create

NO_DOBAE = {**HOME, "dobae": False, "mokgong": ["molding"], "floor": "maru"}
NO_DOBAE.pop("grade")


def test_guest_standard_without_dobae_has_only_chosen_trades(api):
    r = api.post("/guest/standard", json=NO_DOBAE)
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["lines"] == []
    assert [p["trade"] for p in g["parts"]] == ["mokgong", "floor"]
    assert g["total"] == g["sum"]["total"] == sum(p["total"] for p in g["parts"])


def test_project_without_dobae_has_no_dobae_trade(api):
    signup(api)
    r = create(api, NO_DOBAE)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["trades"]["dobae"] is None
    assert p["trades"]["mokgong"] is not None and p["trades"]["floor"] is not None
    assert (p["home"]["dobae"], p["home"]["grade"]) == (False, None)


def test_dobae_needs_wallpaper_and_some_trade_is_needed(api):
    no_grade = {k: v for k, v in HOME.items() if k != "grade"}
    assert api.post("/guest/standard", json=no_grade).status_code == 422
    nothing = {**no_grade, "dobae": False}
    assert api.post("/guest/standard", json=nothing).status_code == 422
