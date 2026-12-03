"""공사 이름(12/2 시안 '내 집 공사'): v3 몸통 title을 저장하고 기본 정보 · 내 공사 목록에 돌려준다. 빈 글은 비운다."""

from tests.helpers import signup
from tests.test_v3_project_home import HOME, create


def test_title_is_saved_and_listed(api):
    signup(api)
    r = create(api, {**HOME, "title": "  우리 집 공사 "})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["home"]["title"] == "우리 집 공사"
    (row,) = [x for x in api.get("/projects").json() if x["id"] == p["id"]]
    assert row["title"] == "우리 집 공사"


def test_blank_title_is_empty_and_long_title_is_422(api):
    signup(api)
    r = create(api, {**HOME, "title": "   "})
    assert r.status_code == 201 and r.json()["home"]["title"] is None
    pid = r.json()["id"]
    assert create(api, {**HOME, "title": "가" * 21}).status_code == 422
    # 고치기에서 이름을 바꿔요
    assert (
        api.patch(f"/projects/{pid}", json={**HOME, "title": "새 이름"}).json()["home"]["title"]
        == "새 이름"
    )
