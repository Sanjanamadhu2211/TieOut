"""answers table

Revision ID: e5a1c7f09b2d
Revises: 7d2b4e91c3a5
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "e5a1c7f09b2d"
down_revision: str | None = "7d2b4e91c3a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANSWER_VERDICT_CHECK = "verdict IN ('answered', 'not_found', 'unverified', 'error')"


def upgrade() -> None:
    op.create_table(
        "answers",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("claims", JSONB(), nullable=False),
        sa.Column("tool_calls", JSONB(), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("failure_types", sa.ARRAY(sa.String(32)), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(ANSWER_VERDICT_CHECK, name="answers_verdict_valid"),
    )


def downgrade() -> None:
    op.drop_table("answers")
