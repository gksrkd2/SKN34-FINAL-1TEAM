"""공사 이름: projects.title

Revision ID: 0044_project_title
Revises: 0043_final_quotes
Create Date: 2026-12-03

- 12/2 시안: 손님 채팅 첫 질문 '공사 이름'(비우면 화면이 동 · 공정으로 지어요)
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_project_title"
down_revision: str | Sequence[str] | None = "0043_final_quotes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("title", sa.String(length=20), nullable=True))
    op.create_check_constraint("title", "projects", "title is null or length(btrim(title)) > 0")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_projects_title"), "projects", type_="check")
    op.drop_column("projects", "title")
