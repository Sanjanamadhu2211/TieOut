from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

FACT_BASIS_CHECK = "basis IN ('standalone', 'consolidated')"
DOCUMENT_BASIS_CHECK = "basis IN ('standalone', 'consolidated', 'unspecified')"
ANSWER_VERDICT_CHECK = "verdict IN ('answered', 'not_found', 'unverified', 'error')"
ALERT_KIND_CHECK = "kind IN ('metric_jump', 'new_risk_text')"


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), unique=True)
    bse_code: Mapped[str | None] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    sector: Mapped[str | None] = mapped_column(String(128))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(DOCUMENT_BASIS_CHECK, name="documents_basis_valid"),
        Index(
            "ix_documents_company_kind_period", "company_id", "kind", "period", "basis"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"))
    kind: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(16))
    basis: Mapped[str] = mapped_column(String(16))
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    revised: Mapped[bool] = mapped_column(Boolean, server_default=false())
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Fact(Base):
    __tablename__ = "facts"
    __table_args__ = (
        CheckConstraint(FACT_BASIS_CHECK, name="facts_basis_valid"),
        UniqueConstraint(
            "document_id",
            "metric",
            "period_start",
            "period_end",
            "basis",
            name="facts_document_metric_period_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_facts_company_metric_period", "company_id", "metric", "period_end"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"))
    metric: Mapped[str] = mapped_column(String(64))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    basis: Mapped[str] = mapped_column(String(16))
    value_inr: Mapped[Decimal] = mapped_column(Numeric(28, 4))
    unit_raw: Mapped[str] = mapped_column(String(64))
    scale: Mapped[str] = mapped_column(String(16))
    document_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("documents.id"))
    xbrl_tag: Mapped[str | None] = mapped_column(String(255))
    decimals: Mapped[str | None] = mapped_column(String(8))


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_document_id", "document_id"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("documents.id"))
    page: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    section: Mapped[str | None] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))


class Answer(Base):
    __tablename__ = "answers"
    __table_args__ = (
        CheckConstraint(ANSWER_VERDICT_CHECK, name="answers_verdict_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    claims: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    verdict: Mapped[str] = mapped_column(String(16))
    failure_types: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    cost: Mapped[float] = mapped_column(Float)
    latency_ms: Mapped[float] = mapped_column(Float)
    route: Mapped[str | None] = mapped_column(String(16))
    cache_hit: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # set only on answers that can be served from the cache
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    filings_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(ALERT_KIND_CHECK, name="alerts_kind_valid"),
        UniqueConstraint(
            "company_id", "dedupe_key", name="alerts_company_dedupe_key_key"
        ),
        Index("ix_alerts_company_created", "company_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"))
    document_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("documents.id"))
    kind: Mapped[str] = mapped_column(String(32))
    metric: Mapped[str | None] = mapped_column(String(64))
    period: Mapped[str] = mapped_column(String(32))
    dedupe_key: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
