"""업체가 수락한 공사 날짜를 바꾸자고 하면 전 날짜 → 새 날짜로 말하기(12/2 8A)."""

from datetime import date
from types import SimpleNamespace

from app.schedule.service import _flow_text

D1, D2, D3 = date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)


def test_change_text_says_old_and_new_dates():
    change = SimpleNamespace(kind="dates_proposed", trade="dobae", prev=None, day=D2, next_day=D3)
    change.check, change.against, change.who, change.reason = "ok", None, None, None
    deal = SimpleNamespace(vendor_name="마루와벽", status="scheduled", start_date=D1, end_date=D2)
    text = _flow_text(change, {"dobae": deal})
    assert text.startswith("마루와벽이 도배 공사 날짜를 바꾸자고 해요 · 12.08(화) ~ 12.09(수) → ")
    assert "→ 12.09(수) ~ 12.10(목). " in text
