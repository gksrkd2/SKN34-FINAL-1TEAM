"""업체 고르기 정렬(12/2 A안): 가견적 낮은 순(기본) · 평점 · 리뷰 수 · 답 빠른 순. 같은 값이면 가견적 · 상호 순."""

import uuid
from datetime import timedelta
from decimal import Decimal

from app.calc import visit_view
from app.visit.schemas import VendorCardOut
from app.visit.service import sort_cards
from tests.helpers import signup
from tests.test_v3_mokgong_prices import _project, mok_vendor


def _card(name, est, rating=None, reviews=0, reply=None):
    return VendorCardOut(
        vendor_id=uuid.uuid4(),
        name=name,
        sgg="서대문구",
        estimate_total=est,
        vs_standard_pct=None,
        rating=Decimal(str(rating)) if rating is not None else None,
        review_count=reviews,
        done_count=0,
        visit_fee=0,
        instant_badge=False,
        reply_hours=reply,
        state="ok",
        shortlisted=False,
    )


A = _card("바른목공", 1_350_000, 4.2, 33, 1)
B = _card("새솜목공", 1_282_500, 4.8, 6, 3)
C = _card("품격목공", 1_755_000, 4.9, 45, None)
D = _card("한값목공", 1_215_000, 3.3, 34, 18)
E = _card("준비목공", None, None, 0, None)  # 가견적 준비 중


def names(sort):
    return [c.name for c in sort_cards([A, B, C, D, E], sort)]


def test_sort_estimate_is_default_order():
    assert names("estimate") == ["한값목공", "새솜목공", "바른목공", "품격목공", "준비목공"]


def test_sort_rating_reviews_reply():
    assert names("rating") == ["품격목공", "새솜목공", "바른목공", "한값목공", "준비목공"]
    assert names("reviews") == ["품격목공", "한값목공", "바른목공", "새솜목공", "준비목공"]
    # 답한 적 없는 업체는 맨 뒤, 그 안에서는 가견적 낮은 순
    assert names("reply") == ["바른목공", "새솜목공", "한값목공", "품격목공", "준비목공"]


def test_sort_ties_keep_estimate_then_name():
    x, y = _card("가나목공", 1_000_000, 4.5, 10, 2), _card("다라목공", 900_000, 4.5, 10, 2)
    for sort in ("rating", "reviews", "reply"):
        assert [c.name for c in sort_cards([x, y], sort)] == ["다라목공", "가나목공"]


def test_reply_hours_is_median_rounded_up():
    assert visit_view.reply_hours([]) is None
    assert visit_view.reply_hours([timedelta(minutes=10)]) == 1
    assert (
        visit_view.reply_hours(
            [timedelta(hours=1, minutes=1), timedelta(hours=5), timedelta(hours=30)]
        )
        == 5
    )


def test_vendors_api_sort_param_and_reply_field(api):
    mok_vendor(api)
    pid = _project(api, ["molding", "base"])
    for sort in ("estimate", "rating", "reviews", "reply"):
        r = api.get(f"/projects/{pid}/vendors", params={"trade": "mokgong", "sort": sort})
        assert r.status_code == 200, r.text
        assert all("reply_hours" in c for c in r.json()["local"])
    assert (
        api.get(
            f"/projects/{pid}/vendors", params={"trade": "mokgong", "sort": "cheap"}
        ).status_code
        == 422
    )


def test_vendors_api_other_customer_is_404(api):
    pid = _project(api, ["molding"])
    signup(api, "other@mitjip.test")
    assert (
        api.get(
            f"/projects/{pid}/vendors", params={"trade": "mokgong", "sort": "rating"}
        ).status_code
        == 404
    )


def test_reply_waits_many_matches_single_and_trims_in_db(api):
    import asyncio

    from app.db import SessionLocal
    from app.visit import repository as repo
    from tests.helpers import use
    from tests.test_v3_visit_kit import WISH, add, answer, customer, d, vendor, visit_of
    from tests.test_visit_inbox import login

    a = vendor(api, "maru@mitjip.test", "마루와벽")
    b = vendor(api, "solo@mitjip.test", "솔로도배")
    for n in range(2):  # 고객 두 명이 a에게 요청 · a가 둘 다 답함
        token, pid = customer(api, f"home{n}@mitjip.test")
        assert add(api, pid, a).status_code == 201
        item = {
            "trade": "dobae",
            "vendor_ids": [a],
            "wish_start": d(WISH[0]),
            "wish_end": d(WISH[1]),
        }
        assert api.post(f"/projects/{pid}/visits", json=item).status_code == 201
        login(api, "maru@mitjip.test")
        assert answer(api, visit_of(pid, a)).status_code == 200
        use(api, token)

    async def run():
        async with SessionLocal() as s:
            ids = [uuid.UUID(a), uuid.UUID(b)]
            return (
                await repo.reply_waits_many(s, ids, limit=1),
                await repo.reply_waits(s, uuid.UUID(a), limit=1),
                await repo.reply_waits_many(s, ids),
            )

    one, single, all_ = asyncio.run(run())
    assert one[uuid.UUID(a)] == single and len(single) == 1
    assert len(all_[uuid.UUID(a)]) == 2 and all_[uuid.UUID(b)] == []
