"""semantic cache and route columns on answers

Revision ID: 4c9e1b7d2a80
Revises: e5a1c7f09b2d
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "4c9e1b7d2a80"
down_revision: str | None = "e5a1c7f09b2d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "answers",
        sa.Column("embedding", pgvector.sqlalchemy.Vector(384), nullable=True),
    )
    op.add_column("answers", sa.Column("payload", JSONB(), nullable=True))
    op.add_column(
        "answers",
        sa.Column("filings_as_of", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("answers", sa.Column("route", sa.String(16), nullable=True))
    op.add_column(
        "answers",
        sa.Column("cache_hit", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("answers", "cache_hit")
    op.drop_column("answers", "route")
    op.drop_column("answers", "filings_as_of")
    op.drop_column("answers", "payload")
    op.drop_column("answers", "embedding")
