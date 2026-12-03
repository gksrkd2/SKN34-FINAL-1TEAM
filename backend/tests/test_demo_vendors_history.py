"""목업 업체 지난 공사(#289 리뷰): 견적서 금액이 그 공사 범위(면적 · 짐 · 벽지 · 목공 할 곳 · 마루 자재)를
지금 계산 엔진으로 다시 센 고객 가견적과 같고, 공급가 · 부가세 · 합계가 맞아요."""

import asyncio
import copy

from sqlalchemy import select

from app import demo_vendors
from app.calc.common import from_entered
from app.db import SessionLocal
from app.project import service as project_service
from app.quote import service as quote_service
from app.quote.models import VendorQuote
from app.schedule.models import Deal
from app.vendor import service as vendor_service

DONE = 6  # CI가 빠르게: 업체마다 지난 공사 수


async def mismatches(s) -> tuple[int, list[str]]:
    """목업 업체 끝낸 공사 전부를 지금 계산으로 다시 세어 다른 것. (본 수, 다른 것 목록)"""
    rows = (
        await s.execute(
            select(Deal, VendorQuote)
            .join(VendorQuote, VendorQuote.id == Deal.quote_id)
            .where(Deal.status == "done", Deal.vendor_name.is_not(None))
        )
    ).all()
    bad: list[str] = []
    for d, q in rows:
        p = await project_service.get_out(s, d.project_id)
        v3 = (
            await vendor_service.estimate_v3_for(s, vendor_id=d.vendor_id, project=p, trade=d.trade)
            if d.trade in vendor_service.V3_OF
            else None
        )
        if v3 is not None:  # 도배 · 목공 v3 단가 업체
            want, tax = v3.total, v3.tax_kind
        else:
            lines = next(t.lines for t in quote_service.calc_trades(p) if t.trade == d.trade)
            cp = (await vendor_service.confirmed_prices(s, [d.vendor_id], d.trade))[d.vendor_id]
            e = vendor_service.estimate_out(
                d.trade, lines, cp.prices, grade=None, tax_kind=cp.tax_kind, sources={}
            )
            want, tax = e.total, cp.tax_kind
        money = (
            from_entered(q.entered_amount, "exempt")
            if tax == "exempt"
            else from_entered(
                q.entered_amount, "included", **({"rate": 0} if tax == "simplified" else {})
            )
        )
        if (
            q.entered_amount != want
            or q.supply + q.vat != q.total
            or (q.supply, q.vat, q.total) != (money.supply, money.vat, money.total)
        ):
            bad.append(f"{d.vendor_name} {d.trade} {q.entered_amount} != {want}")
    return len(rows), bad


def _small_spec() -> dict:
    spec = copy.deepcopy(demo_vendors.load_spec())
    for v in spec["vendors"]:
        h = v["history"]
        h["done"] = min(h["done"], DONE)
        h["stars"] = [min(h["done"], 3), 0, 0, 0, 0] if h["done"] else [0, 0, 0, 0, 0]
        v["calendar"] = None
    return spec


def test_history_quotes_follow_each_job(api):
    from app.demo import demo_password

    made = asyncio.run(demo_vendors.build(demo_password(), spec=_small_spec()))
    assert made["vendors"] == 12 and made["jobs"] > 0

    async def go():
        async with SessionLocal() as s:
            return await mismatches(s)

    n, bad = asyncio.run(go())
    assert n == made["jobs"] and bad == [], bad[:5]
