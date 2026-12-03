"""최종견적서: 공사가 끝나고 업체가 올리는 파일 + 칸(버전으로 쌓음)

Revision ID: 0043_final_quotes
Revises: 0042_quote_check_ack
Create Date: 2026-12-02

- 12/2 #286: 업체가 자기 양식 파일 + 낼 금액 · 부가세 방식 · 끝난 날을 확정 건마다 버전으로 올린다
- 공급가 · 부가세 · 합계는 계산 엔진이 만든다(CHECK로 합계 = 공급가 + 부가세)
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043_final_quotes"
down_revision: str | Sequence[str] | None = "0042_quote_check_ack"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "final_quotes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("deal_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.SmallInteger(), nullable=False),
        sa.Column("entered_amount", sa.BigInteger(), nullable=False),
        sa.Column("vat_mode", sa.String(length=10), nullable=False),
        sa.Column("supply", sa.BigInteger(), nullable=False),
        sa.Column("vat", sa.BigInteger(), nullable=False),
        sa.Column("total", sa.BigInteger(), nullable=False),
        sa.Column("done_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_final_quotes_version")),
        sa.CheckConstraint(
            "vat_mode in ('included', 'excluded', 'exempt')", name=op.f("ck_final_quotes_vat_mode")
        ),
        sa.CheckConstraint("entered_amount >= 0", name=op.f("ck_final_quotes_entered_amount")),
        sa.CheckConstraint(
            "supply >= 0 and vat >= 0 and total = supply + vat", name=op.f("ck_final_quotes_money")
        ),
        sa.CheckConstraint(
            "note is null or length(btrim(note)) > 0", name=op.f("ck_final_quotes_note")
        ),
        sa.ForeignKeyConstraint(
            ["deal_id"],
            ["deals.id"],
            name=op.f("fk_final_quotes_deal_id_deals"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["by_id"], ["users.id"], name=op.f("fk_final_quotes_by_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_final_quotes")),
        sa.UniqueConstraint("deal_id", "version", name="uq_final_quotes_version"),
    )
    op.create_index(op.f("ix_final_quotes_deal_id"), "final_quotes", ["deal_id"], unique=False)
    op.create_table(
        "final_quote_files",
        sa.Column("final_quote_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("sort", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("sort between 0 and 9", name=op.f("ck_final_quote_files_sort")),
        sa.ForeignKeyConstraint(
            ["final_quote_id"],
            ["final_quotes.id"],
            name=op.f("fk_final_quote_files_final_quote_id_final_quotes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name=op.f("fk_final_quote_files_file_id_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("final_quote_id", "file_id", name=op.f("pk_final_quote_files")),
    )
    op.create_index(
        op.f("ix_final_quote_files_file_id"), "final_quote_files", ["file_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_final_quote_files_file_id"), table_name="final_quote_files")
    op.drop_table("final_quote_files")
    op.drop_index(op.f("ix_final_quotes_deal_id"), table_name="final_quotes")
    op.drop_table("final_quotes")
