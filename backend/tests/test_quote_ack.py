"""견적서 확인 = 실측 완료 · 포함 체크 4개(12/2 #286): 보낸 버전에 한 번 · 이력 행 · 남의 집 404."""

import asyncio
import uuid

from app.db import SessionLocal
from app.quote import service as quote_service
from app.shared.clock import now_utc
from tests.conftest import query
from tests.helpers import signup, use
from tests.test_quote_compare import quote, three
from tests.test_vendor_quote import FULL, doc, url
from tests.test_visit_inbox import login


def test_quote_carries_four_checks_and_ack_once(api):
    customer, p, va, vb, _ = three(api)
    login(api, "maru@mitjip.test")
    sent = quote(
        api,
        va,
        3_080_000,
        incl_removal=True,
        incl_waste=False,
        incl_moving=True,
        incl_baseboard=False,
    )["sent"][0]
    assert (
        sent["incl_removal"],
        sent["incl_waste"],
        sent["incl_moving"],
        sent["incl_baseboard"],
    ) == (
        True,
        False,
        True,
        False,
    )
    assert sent["customer_ack_at"] is None
    login(api, "gyeol@mitjip.test")
    draft = api.put(url(vb), json={**FULL, "file_ids": [doc(api, "임시.pdf")]}).json()["draft"]

    use(api, customer)
    base = f"/projects/{p['id']}/quotes"
    r = api.post(f"{base}/{sent['id']}/ack")
    assert r.status_code == 200, r.text
    assert r.json()["visit_id"] == va
    again = api.post(f"{base}/{sent['id']}/ack")
    assert again.status_code == 409 and again.json()["error"]["code"] == "already"
    assert api.post(f"{base}/{draft['id']}/ack").status_code == 409  # 안 보낸 임시 저장본
    assert api.post(f"{base}/{uuid.uuid4()}/ack").status_code == 404
    rows = query(
        "select count(*) n from visit_events where visit_id = $1 and code = 'quote_ack'",
        uuid.UUID(va),
    )
    assert rows[0]["n"] == 1

    signup(api, "stranger@mitjip.test")
    assert api.post(f"{base}/{sent['id']}/ack").status_code == 404  # 남의 집
    login(api, "maru@mitjip.test")
    assert api.post(f"{base}/{sent['id']}/ack").status_code == 403  # 업체는 고객 API 못 씀


def test_ack_twice_at_once_only_one_wins(api):
    _, _, va, _, _ = three(api)
    login(api, "maru@mitjip.test")
    qid = uuid.UUID(quote(api, va, 3_080_000)["sent"][0]["id"])

    async def one():
        async with SessionLocal() as s:
            ok = await quote_service.ack(s, qid, now_utc())
            await s.commit()
            return ok

    async def both():
        return await asyncio.gather(one(), one())

    assert sorted(asyncio.run(both())) == [False, True]


def test_old_version_cannot_be_acked_after_new_one_is_sent(api):
    """업체가 v2를 보낸 뒤 옛 탭에서 v1을 확인하면 409, v2는 확인됨(12/3 리뷰)"""
    customer, p, va, _, _ = three(api)
    login(api, "maru@mitjip.test")
    v1 = quote(api, va, 3_080_000)["sent"][0]
    v2 = quote(api, va, 3_150_000, name="견적2.pdf")["sent"][0]
    assert v2["version"] == v1["version"] + 1
    use(api, customer)
    base = f"/projects/{p['id']}/quotes"
    old = api.post(f"{base}/{v1['id']}/ack")
    assert old.status_code == 409 and old.json()["error"]["code"] == "stale"
    assert api.post(f"{base}/{v2['id']}/ack").status_code == 200
