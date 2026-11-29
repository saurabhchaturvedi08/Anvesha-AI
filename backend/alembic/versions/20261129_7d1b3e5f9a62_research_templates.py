"""Research templates: projects choose one, and each run records the one it used.

Revision ID: 7d1b3e5f9a62
Revises: 4e2a9d71c3b5
Create Date: 2026-11-29 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d1b3e5f9a62"
down_revision: str | None = "4e2a9d71c3b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("template", sa.String(length=32), server_default="general", nullable=False),
    )
    op.add_column(
        "runs",
        sa.Column("template", sa.String(length=32), server_default="general", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("runs", "template")
    op.drop_column("projects", "template")
