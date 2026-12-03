"""실측 요청 묶음 · 실측 날짜 묶음 수락(12/2 #286): 한 번에 보내고, 안 되는 줄은 그 줄만 알린다."""

from tests.helpers import signup, use
from tests.test_v3_visit_kit import WISH, add, answer, customer, d, vendor, visit_of
from tests.test_visit_inbox import login


def _item(trade, vids):
    return {"trade": trade, "vendor_ids": vids, "wish_start": d(WISH[0]), "wish_end": d(WISH[1])}


def test_request_batch_sends_ok_trade_and_reports_failed_trade(api):
    vid = vendor(api, "maru@mitjip.test", "마루와벽")
    _, pid = customer(api)
    assert add(api, pid, vid).status_code == 201
    # 목공에는 안 담은 업체 → 목공 줄만 안 되고 도배는 보내짐
    r = api.post(
        f"/projects/{pid}/visits/batch",
        json={"items": [_item("dobae", [vid]), _item("mokgong", [vid])]},
    )
    assert r.status_code == 200, r.text
    rows = {x["trade"]: x for x in r.json()["rows"]}
    assert [v["vendor_id"] for v in rows["dobae"]["created"]] == [vid]
    assert rows["dobae"]["error"] is None
    assert rows["mokgong"]["created"] == [] and rows["mokgong"]["error"]["code"]


def test_request_batch_same_trade_twice_is_422(api):
    vid = vendor(api, "maru@mitjip.test", "마루와벽")
    _, pid = customer(api)
    r = api.post(
        f"/projects/{pid}/visits/batch",
        json={"items": [_item("dobae", [vid]), _item("dobae", [vid])]},
    )
    assert r.status_code == 422


def test_pick_batch_accepts_ok_rows_and_reports_failed_row(api):
    a = vendor(api, "maru@mitjip.test", "마루와벽")
    b = vendor(api, "solo@mitjip.test", "솔로도배")
    token, pid = customer(api)
    for v in (a, b):
        assert add(api, pid, v).status_code == 201
    assert api.post(f"/projects/{pid}/visits", json=_item("dobae", [a, b])).status_code == 201
    va, vb = visit_of(pid, a), visit_of(pid, b)
    login(api, "maru@mitjip.test")
    assert answer(api, va).status_code == 200  # a만 기간을 답함 · b는 아직
    use(api, token)
    body = {
        "items": [
            {"visit_id": va, "day": d(6), "half": "am"},
            {"visit_id": vb, "day": d(6), "half": "pm"},
        ]
    }
    r = api.post(f"/projects/{pid}/visits/pick-batch", json=body)
    assert r.status_code == 200, r.text
    rows = {x["visit_id"]: x for x in r.json()["rows"]}
    assert rows[va]["error"] is None and rows[va]["result"]["status"] == "booked"
    assert rows[vb]["result"] is None and rows[vb]["error"]["code"]
    # 같은 요청 두 줄은 422
    dup = {"items": [{"visit_id": va, "day": d(6), "half": "am"}] * 2}
    assert api.post(f"/projects/{pid}/visits/pick-batch", json=dup).status_code == 422


def test_batch_other_customer_is_404(api):
    vid = vendor(api, "maru@mitjip.test", "마루와벽")
    _, pid = customer(api)
    assert add(api, pid, vid).status_code == 201
    signup(api, "other@mitjip.test")
    r = api.post(f"/projects/{pid}/visits/batch", json={"items": [_item("dobae", [vid])]})
    assert r.status_code == 404
    body = {
        "items": [{"visit_id": "00000000-0000-0000-0000-000000000001", "day": d(6), "half": "am"}]
    }
    assert api.post(f"/projects/{pid}/visits/pick-batch", json=body).status_code == 404


def test_pick_batch_missing_visit_is_row_error_after_ok_row(api):
    """앞 줄을 수락한 뒤 없는 요청이 와도 전체 404가 아니라 그 줄만 알린다"""
    a = vendor(api, "maru@mitjip.test", "마루와벽")
    token, pid = customer(api)
    assert add(api, pid, a).status_code == 201
    assert api.post(f"/projects/{pid}/visits", json=_item("dobae", [a])).status_code == 201
    va = visit_of(pid, a)
    login(api, "maru@mitjip.test")
    assert answer(api, va).status_code == 200
    use(api, token)
    ghost = "00000000-0000-0000-0000-000000000001"
    body = {
        "items": [
            {"visit_id": va, "day": d(6), "half": "am"},
            {"visit_id": ghost, "day": d(6), "half": "pm"},
        ]
    }
    r = api.post(f"/projects/{pid}/visits/pick-batch", json=body)
    assert r.status_code == 200, r.text
    rows = {x["visit_id"]: x for x in r.json()["rows"]}
    assert rows[va]["result"]["status"] == "booked"
    assert rows[ghost]["result"] is None and rows[ghost]["error"]["code"] == "not_found"


def test_request_batch_failed_trade_first_still_sends_next(api):
    """앞 줄이 실패해도(rollback) 다음 줄은 보낸다. 전엔 rollback이 user를 비워 500(12/3 리뷰)"""
    vid = vendor(api, "maru@mitjip.test", "마루와벽")
    _, pid = customer(api)
    assert add(api, pid, vid).status_code == 201
    r = api.post(
        f"/projects/{pid}/visits/batch",
        json={"items": [_item("mokgong", [vid]), _item("dobae", [vid])]},
    )
    assert r.status_code == 200, r.text
    rows = {x["trade"]: x for x in r.json()["rows"]}
    assert rows["mokgong"]["error"]["code"]
    assert [v["vendor_id"] for v in rows["dobae"]["created"]] == [vid]


def test_pick_batch_failed_row_first_still_books_next(api):
    a = vendor(api, "maru@mitjip.test", "마루와벽")
    b = vendor(api, "solo@mitjip.test", "솔로도배")
    token, pid = customer(api)
    for v in (a, b):
        assert add(api, pid, v).status_code == 201
    assert api.post(f"/projects/{pid}/visits", json=_item("dobae", [a, b])).status_code == 201
    va, vb = visit_of(pid, a), visit_of(pid, b)
    login(api, "maru@mitjip.test")
    assert answer(api, va).status_code == 200  # b는 아직 답 없음 → b 줄이 실패
    use(api, token)
    body = {
        "items": [
            {"visit_id": vb, "day": d(6), "half": "pm"},
            {"visit_id": va, "day": d(6), "half": "am"},
        ]
    }
    r = api.post(f"/projects/{pid}/visits/pick-batch", json=body)
    assert r.status_code == 200, r.text
    rows = {x["visit_id"]: x for x in r.json()["rows"]}
    assert rows[vb]["error"]["code"] and rows[va]["result"]["status"] == "booked"
