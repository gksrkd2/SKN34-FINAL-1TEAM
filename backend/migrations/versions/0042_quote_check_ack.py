"""실측 견적서 포함 칸 2개(짐 옮기기 · 걸레받이)와 고객 확인 시각

Revision ID: 0042_quote_check_ack
Revises: 0041_mokgong_v3_prices
Create Date: 2026-12-02

- 12/2 결정(#286): 포함 체크 4개 = 철거 · 폐기물 · 짐 옮기기 · 걸레받이(앞 둘은 0025에 있음)
- 실측 완료 = 고객이 보낸 견적서를 확인한 때(customer_ack_at). 보낸 버전만 확인할 수 있다
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_quote_check_ack"
down_revision: str | Sequence[str] | None = "0041_mokgong_v3_prices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("vendor_quotes", sa.Column("incl_moving", sa.Boolean(), nullable=True))
    op.add_column("vendor_quotes", sa.Column("incl_baseboard", sa.Boolean(), nullable=True))
    op.add_column(
        "vendor_quotes", sa.Column("customer_ack_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "ack_after_sent", "vendor_quotes", "customer_ack_at is null or sent_at is not null"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_vendor_quotes_ack_after_sent"), "vendor_quotes", type_="check")
    op.drop_column("vendor_quotes", "customer_ack_at")
    op.drop_column("vendor_quotes", "incl_baseboard")
    op.drop_column("vendor_quotes", "incl_moving")
