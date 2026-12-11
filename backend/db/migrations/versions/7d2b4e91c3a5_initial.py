"""initial schema

Revision ID: 7d2b4e91c3a5
Revises:
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision: str = "7d2b4e91c3a5"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FACT_BASIS_CHECK = "basis IN ('standalone', 'consolidated')"
DOCUMENT_BASIS_CHECK = "basis IN ('standalone', 'consolidated', 'unspecified')"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "companies",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("bse_code", sa.String(16), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("sector", sa.String(128), nullable=True),
        sa.UniqueConstraint("symbol", name="companies_symbol_key"),
        sa.UniqueConstraint("bse_code", name="companies_bse_code_key"),
    )

    op.create_table(
        "documents",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("period", sa.String(16), nullable=False),
        sa.Column("basis", sa.String(16), nullable=False),
        sa.Column("filed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column(
            "revised",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.CheckConstraint(DOCUMENT_BASIS_CHECK, name="documents_basis_valid"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.UniqueConstraint("sha256", name="documents_sha256_key"),
    )
    op.create_index(
        "ix_documents_company_kind_period",
        "documents",
        ["company_id", "kind", "period", "basis"],
    )

    op.create_table(
        "facts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("metric", sa.String(64), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("basis", sa.String(16), nullable=False),
        sa.Column("value_inr", sa.Numeric(28, 4), nullable=False),
        sa.Column("unit_raw", sa.String(64), nullable=False),
        sa.Column("scale", sa.String(16), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("xbrl_tag", sa.String(255), nullable=True),
        sa.Column("decimals", sa.String(8), nullable=True),
        sa.CheckConstraint(FACT_BASIS_CHECK, name="facts_basis_valid"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.UniqueConstraint(
            "document_id",
            "metric",
            "period_start",
            "period_end",
            "basis",
            name="facts_document_metric_period_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_facts_company_metric_period",
        "facts",
        ["company_id", "metric", "period_end"],
    )

    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("bbox", sa.ARRAY(sa.Float()), nullable=True),
        sa.Column("section", sa.String(255), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "tsv",
            TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(384), nullable=True),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])
    op.create_index(
        "ix_chunks_tsv",
        "chunks",
        ["tsv"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_tsv", table_name="chunks")
    op.drop_index("ix_chunks_document_id", table_name="chunks")
    op.drop_table("chunks")

    op.drop_index("ix_facts_company_metric_period", table_name="facts")
    op.drop_table("facts")

    op.drop_index("ix_documents_company_kind_period", table_name="documents")
    op.drop_table("documents")

    op.drop_table("companies")

    op.execute("DROP EXTENSION IF EXISTS vector")
