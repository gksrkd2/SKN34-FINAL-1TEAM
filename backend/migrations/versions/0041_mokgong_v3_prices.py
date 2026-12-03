"""목공 v3 단가 묶음(mokgong_v3) 허용

Revision ID: 0041_mokgong_v3_prices
Revises: 0040_floor_trade
Create Date: 2026-12-02

- 업체 목공 단가를 표준견적서(시장 단가 견적) 목공 품목과 같은 줄로 받는 묶음(#290)
- 목공 묶음은 mokgong_v1(옛 ㎡ · m 단가) 또는 mokgong_v3
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0041_mokgong_v3_prices"
down_revision: str | Sequence[str] | None = "0040_floor_trade"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_VERS = "'dobae_v2', 'dobae_v3', 'mokgong_v1', 'floor_v1', 'tile_v1'"


def _swap(name: str, check: str) -> None:
    op.drop_constraint(op.f(f"ck_vendor_price_sets_{name}"), "vendor_price_sets", type_="check")
    op.create_check_constraint(name, "vendor_price_sets", check)


def upgrade() -> None:
    _swap("rows_ver", f"rows_ver in ({OLD_VERS}, 'mokgong_v3')")
    _swap("rows_ver_trade", "(trade = 'mokgong') = (rows_ver in ('mokgong_v1', 'mokgong_v3'))")


def downgrade() -> None:
    # 목공 v3 단가 묶음은 옛 줄로 되돌릴 수 없어 지워요(실측 요청이 가리키면 그 칸은 비워요)
    op.execute(
        "update visits set estimate_set_id = null where estimate_set_id in "
        "(select id from vendor_price_sets where rows_ver = 'mokgong_v3')"
    )
    op.execute("delete from vendor_price_sets where rows_ver = 'mokgong_v3'")
    _swap("rows_ver_trade", "(trade = 'mokgong') = (rows_ver = 'mokgong_v1')")
    _swap("rows_ver", f"rows_ver in ({OLD_VERS})")
