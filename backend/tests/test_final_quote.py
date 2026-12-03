"""최종견적서(12/2 #286): 업체가 파일 + 칸을 버전으로 올리고, 금액 · 변경 · 합계는 계산 엔진. 권한 · 상태 · 동시 409."""

import asyncio
import uuid
from datetime import timedelta

from app.auth.models import User
from app.calc.common import from_entered
from app.db import SessionLocal
from app.schedule import service
from app.schedule.schemas import FinalQuoteIn
from app.shared.clock import today_seoul
from tests.conftest import query
from tests.helpers import PDF, no_surprises, signup, upload, use
from tests.test_dates import ready
from tests.test_extras import scheduled

TODAY = today_seoul()


def doc(api, name: str = "최종견적서.pdf") -> str:
    r = upload(api, kind="quote_doc", content=PDF, name=name)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def started_in_past(did: str) -> None:
    """공사를 이미 한 확정 건으로 만든다(끝난 날을 오늘까지 고를 수 있게)"""
    query(
        "update deals set start_date = $2, end_date = $3 where id = $1",
        uuid.UUID(did),
        TODAY - timedelta(days=3),
        TODAY - timedelta(days=1),
    )


def body(api, amount: int = 4_050_000, mode: str = "included", **over):
    return {
        "file_ids": [doc(api)],
        "entered_amount": amount,
        "vat_mode": mode,
        "done_on": (TODAY - timedelta(days=1)).isoformat(),
        **over,
    }


def test_send_versions_and_customer_sees_change_and_total(api):
    customer, pid, did = scheduled(api)
    started_in_past(did)
    r = api.post(f"/vendor/deals/{did}/final-quotes", json=body(api))
    assert r.status_code == 201, r.text
    v1 = r.json()
    m = from_entered(4_050_000, "included")
    assert (v1["version"], v1["supply"], v1["vat"], v1["total"]) == (1, m.supply, m.vat, m.total)
    v2 = api.post(f"/vendor/deals/{did}/final-quotes", json=body(api, 3_700_000, "excluded")).json()
    assert v2["version"] == 2 and v2["total"] == from_entered(3_700_000, "excluded").total
    assert [x["version"] for x in api.get(f"/vendor/deals/{did}/final-quotes").json()] == [2, 1]

    use(api, customer)
    out = api.get(f"/projects/{pid}/final-quotes").json()
    (row,) = out["rows"]
    assert row["final"]["version"] == 2
    assert row["change"] == row["final"]["total"] - row["confirmed_total"]
    assert out["final_total"] == row["final"]["total"]
    f = row["final"]["files"][0]["file_id"]
    ok = api.get(f"/projects/{pid}/final-quotes/{v2['id']}/files/{f}")
    assert ok.status_code == 200 and ok.headers["content-type"] == "application/pdf"
    assert api.get(f"/projects/{pid}/final-quotes/{v1['id']}/files/{f}").status_code == 404

    signup(api, "stranger@mitjip.test")
    assert api.get(f"/projects/{pid}/final-quotes").status_code == 404
    assert api.get(f"/projects/{pid}/final-quotes/{v2['id']}/files/{f}").status_code == 404


def test_send_rules_and_permissions(api):
    customer, _, did, _ = ready(api)  # 확정만 · 공사 날짜 아직
    r = api.post(f"/vendor/deals/{did}/final-quotes", json=body(api))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_scheduled"
    b = body(api)  # 업체로 파일을 올려 두고
    use(api, customer)
    assert (
        api.post(f"/vendor/deals/{did}/final-quotes", json=b).status_code == 403
    )  # 고객은 업체 API 못 씀


def test_send_date_file_and_other_vendor(api):
    _, _, did = scheduled(api)
    started_in_past(did)
    future = body(api, done_on=(TODAY + timedelta(days=1)).isoformat())
    assert api.post(f"/vendor/deals/{did}/final-quotes", json=future).status_code == 422
    photo = upload(api, kind="work_photo", name="a.jpg").json()["id"]
    bad = body(api) | {"file_ids": [photo]}
    assert api.post(f"/vendor/deals/{did}/final-quotes", json=bad).status_code == 422
    # 같은 파일 두 번은 버전 충돌(409 stale)이 아니라 422(12/3 리뷰)
    f = doc(api)
    twice = body(api) | {"file_ids": [f, f]}
    assert api.post(f"/vendor/deals/{did}/final-quotes", json=twice).status_code == 422
    from tests.test_vendor_profile import approved_vendor

    approved_vendor(api, "other@mitjip.test")
    assert api.post(f"/vendor/deals/{did}/final-quotes", json=body(api)).status_code == 404


def test_two_sends_at_once_one_conflicts(api):
    _, _, did = scheduled(api)
    started_in_past(did)
    files = [doc(api, "a.pdf"), doc(api, "b.pdf")]
    vid = query("select vendor_id from deals where id = $1", uuid.UUID(did))[0]["vendor_id"]

    async def one(fid):
        async with SessionLocal() as s:
            v = await s.get(User, vid)
            data = FinalQuoteIn(
                file_ids=[fid],
                entered_amount=4_050_000,
                vat_mode="included",
                done_on=TODAY - timedelta(days=1),
            )
            return await service.send_final_quote(s, v, uuid.UUID(did), data, TODAY)

    async def both():
        return await asyncio.gather(one(files[0]), one(files[1]), return_exceptions=True)

    results = no_surprises(asyncio.run(both()))
    versions = sorted(r.version for r in results if not isinstance(r, Exception))
    errors = [r for r in results if isinstance(r, Exception)]
    # 같은 번호를 동시에 쓰면 한쪽만 들어가고(409), 따로 들어가면 1 · 2 버전
    assert versions in ([1], [1, 2])
    assert all(getattr(e, "status", None) == 409 for e in errors)
    assert query("select count(*) n from final_quotes where deal_id = $1", uuid.UUID(did))[0][
        "n"
    ] == len(versions)


def test_file_from_other_quote_is_409_same_deal_reuse_ok(api):
    _, _, did = scheduled(api)
    started_in_past(did)
    used = query(
        "select f.file_id from vendor_quote_files f join deals d on d.quote_id = f.quote_id"
        " where d.id = $1 limit 1",
        uuid.UUID(did),
    )[0]["file_id"]
    r = api.post(f"/vendor/deals/{did}/final-quotes", json=body(api) | {"file_ids": [str(used)]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "file_used"
    v1 = api.post(f"/vendor/deals/{did}/final-quotes", json=body(api)).json()
    again = body(api) | {"file_ids": [v1["files"][0]["file_id"]]}
    assert api.post(f"/vendor/deals/{did}/final-quotes", json=again).status_code == 201


def _tax(did: str, kind: str) -> None:
    query(
        "update vendors set tax_kind = $2 where user_id = (select vendor_id from deals where id = $1)",
        uuid.UUID(did),
        kind,
    )


def test_tax_kind_rules_match_quote(api):
    """리뷰 #304: 최종견적서도 실측 견적 · 추가 금액과 같은 과세 규칙(일반 10% · 간이 0% · 면세는 면세만)"""
    _, _, did = scheduled(api)
    started_in_past(did)
    url = f"/vendor/deals/{did}/final-quotes"
    got = lambda mode: api.post(url, json=body(api, 100_000, mode)).json()
    for mode, want in (
        ("included", (90_909, 9_091, 100_000)),
        ("excluded", (100_000, 10_000, 110_000)),
    ):
        r = got(mode)
        assert (r["supply"], r["vat"], r["total"]) == want, mode
    _tax(did, "simplified")
    for mode in ("included", "excluded"):
        r = got(mode)
        assert (r["supply"], r["vat"], r["total"]) == (100_000, 0, 100_000), mode
    _tax(did, "exempt")
    bad = api.post(url, json=body(api, 100_000, "included"))
    assert bad.status_code == 422 and bad.json()["error"]["fields"][0]["loc"] == ["vat_mode"]
    r = got("exempt")
    assert (r["supply"], r["vat"], r["total"]) == (100_000, 0, 100_000)
