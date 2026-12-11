"""change alerts and filing first-seen time

Revision ID: 9d2f6a1e5c7b
Revises: 4c9e1b7d2a80
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "9d2f6a1e5c7b"
down_revision: str | None = "4c9e1b7d2a80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("metric", sa.String(64), nullable=True),
        sa.Column("period", sa.String(32), nullable=False),
        sa.Column("dedupe_key", sa.String(255), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('metric_jump', 'new_risk_text')", name="alerts_kind_valid"
        ),
        sa.UniqueConstraint(
            "company_id", "dedupe_key", name="alerts_company_dedupe_key_key"
        ),
    )
    op.create_index("ix_alerts_company_created", "alerts", ["company_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_alerts_company_created", table_name="alerts")
    op.drop_table("alerts")
    op.drop_column("documents", "first_seen_at")
