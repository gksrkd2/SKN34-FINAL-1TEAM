"""업체가 안 옴 · 기한까지 답 없음 · 못 받음 → 재재가 먼저 말하고 새 업체로(12/2 6B)."""

from datetime import UTC, date

from app.calc.progress import flow, progress
from app.schedule.service import _flow_text
from tests.helpers import use
from tests.test_calc_flow import NOW, TODAY, asked, dealt, facts
from tests.test_v3_visit_kit import WISH, add, customer, d, vendor, visit_of
from tests.test_visit_inbox import login

D1 = date(2026, 12, 8)


def _flow(*fs):
    return flow([(f, progress(f, TODAY, NOW)) for f in fs], TODAY)


def test_lost_visit_is_said_before_deal_only():
    lost = {"lost_vendor": "솔로도배", "lost_kind": "no_show", "lost_on": date(2026, 12, 6)}
    got = [e for e in _flow(asked("dobae", **lost)) if e.kind == "visit_lost"]
    assert len(got) == 1 and got[0].who == "솔로도배" and got[0].reason == "no_show"
    # 확정한 공정은 말하지 않음
    assert not [e for e in _flow(dealt("dobae", "confirmed", **lost)) if e.kind == "visit_lost"]
    assert not [e for e in _flow(facts("dobae")) if e.kind == "visit_lost"]


def test_lost_text():
    e = next(
        e
        for e in _flow(asked("dobae", lost_vendor="솔로도배", lost_kind="reply", lost_on=D1))
        if e.kind == "visit_lost"
    )
    assert _flow_text(e, {}) == (
        "솔로도배가 기한까지 답하지 않아 도배 실측 요청이 닫혔어요. 다른 도배 업체를 담아 다시 요청해 주세요"
    )


def _ask(api, pid, vids):
    body = {"trade": "dobae", "vendor_ids": vids, "wish_start": d(WISH[0]), "wish_end": d(WISH[1])}
    return api.post(f"/projects/{pid}/visits", json=body)


def test_declined_visit_is_said_in_overview_flow(api):
    a = vendor(api, "maru@mitjip.test", "마루와벽")
    token, pid = customer(api)
    assert add(api, pid, a).status_code == 201
    assert _ask(api, pid, [a]).status_code == 201
    login(api, "maru@mitjip.test")
    r = api.post(f"/vendor/visits/{visit_of(pid, a)}/decline", json={"code": "full"})
    assert r.status_code == 200, r.text
    use(api, token)
    lines = api.get(f"/projects/{pid}/overview").json()["flow"]
    lost = [x for x in lines if x["kind"] == "visit_lost"]
    assert len(lost) == 1 and lost[0]["who"] == "마루와벽" and lost[0]["trade"] == "dobae"
    assert "다른 도배 업체를 담아" in lost[0]["text"]


def test_lost_is_only_the_newest_closed_visit():
    """A가 거절 → B에 다시 요청 → B는 고객이 날짜를 안 골라 기한 지남: 옛 A 얘기를 하지 않는다(12/3 리뷰)"""
    from datetime import datetime
    from types import SimpleNamespace as V

    from app.visit.service import _lost

    t = lambda h: datetime(2026, 12, 1, h, tzinfo=UTC)
    a = V(id=1, status="declined", expired_reason=None, vendor_name="A", created_at=t(1))
    b = V(id=2, status="expired", expired_reason="pick", vendor_name="B", created_at=t(2))
    assert _lost([a, b], {1: t(3), 2: t(5)}) == {}
    # A가 더 나중에 닫혔으면 A를 말한다
    got = _lost([a, b], {1: t(6), 2: t(5)})
    assert got["lost_vendor"] == "A" and got["lost_kind"] == "declined"
