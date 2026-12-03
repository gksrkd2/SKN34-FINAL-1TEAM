"""타일 공정은 준비 중: 시장 단가 자료가 오기 전까지 타일 할 곳(tile)을 받으면 422.
계산 엔진 · 업체 단가 · 목업 업체는 그대로 두고, 요청 길(새 몸통 · 옛 몸통 · 손님 계산)만 막는다."""

from tests.helpers import signup
from tests.test_v3_project_home import HOME, create

TILE = {**HOME, "tile": ["balcony", "entry"]}


def test_tile_is_coming_soon_on_create_and_guest(api):
    signup(api)
    r = create(api, TILE)
    assert r.status_code == 422, r.text
    assert "타일은 준비 중이에요" in r.text
    g = api.post("/guest/standard", json=TILE)
    assert g.status_code == 422, g.text


def test_tile_is_coming_soon_on_patch_with_old_body(api):
    signup(api)
    p = create(api, HOME).json()
    body = {
        "sido": p["sido"],
        "sgg": p["sgg"],
        "size": {"basis": p["size"]["basis"], "m2": p["size"]["m2"]},
        "when": {"kind": "unknown"},
        "occupied": p["occupied"],
        "spaces": [{"key": "a", "name": "거실"}],
        "trades": {"dobae": {"spaces": ["a"], "grade": "basic"}, "tile": {"items": ["entry"]}},
    }
    r = api.patch(f"/projects/{p['id']}", json=body)
    assert r.status_code == 422, r.text


def test_empty_tile_still_works(api):
    """화면은 늘 tile: []를 보내요. 빈 목록이면 타일 없이 그대로 만들어져요"""
    signup(api)
    r = create(api, {**HOME, "tile": []})
    assert r.status_code == 201, r.text
    assert r.json()["trades"]["tile"] is None and r.json()["home"]["tile"] == []
