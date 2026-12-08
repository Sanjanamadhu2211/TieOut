import os
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import ingest.load
from api.config import settings
from db.models import Chunk, Document, Fact
from ingest.cli import main

BACKEND = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set")


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[0.0] * 384 for _ in texts]


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "db" / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)
    monkeypatch.setattr(settings, "database_url", DATABASE_URL)
    monkeypatch.setattr(ingest.load, "embed", fake_embed)

    command.upgrade(config, "head")
    db = create_engine(DATABASE_URL)
    try:
        yield db
    finally:
        db.dispose()
        command.downgrade(config, "base")


def count(session: Session, model: type[Document] | type[Fact] | type[Chunk]) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_ingesting_twice_adds_no_duplicates(engine: Engine) -> None:
    data = str(FIXTURES / "data")

    assert main([data]) == 0
    assert main([data]) == 0

    with Session(engine) as session:
        assert count(session, Document) == 2
        assert count(session, Fact) == 14
        revenue = session.scalars(
            select(Fact.value_inr).where(
                Fact.metric == "revenue_from_operations",
                Fact.period_start == date(2026, 4, 1),
                Fact.basis == "consolidated",
            )
        ).all()
        assert revenue == [Decimal("8196860000")]


def test_newer_filing_marks_older_as_revised(engine: Engine) -> None:
    assert main([str(FIXTURES / "data")]) == 0
    assert main([str(FIXTURES / "revised")]) == 0

    with Session(engine) as session:
        documents = session.scalars(
            select(Document)
            .where(Document.basis == "consolidated")
            .order_by(Document.filed_at)
        ).all()
        assert [document.revised for document in documents] == [True, False]
        assert documents[0].period == documents[1].period == "Q1FY2027"


def test_pdf_is_stored_once_with_embedded_chunks(
    engine: Engine, tmp_path: Path
) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    folder = tmp_path / "TCS"
    folder.mkdir()
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Annual report. Revenue grew this year.")
    pdf.save(folder / "annual-report-2026-03-31.pdf")
    pdf.close()

    assert main([str(tmp_path)]) == 0
    assert main([str(tmp_path)]) == 0

    with Session(engine) as session:
        document = session.scalars(select(Document)).one()
        assert (document.kind, document.period, document.basis) == (
            "annual-report",
            "2026-03-31",
            "unspecified",
        )
        chunks = session.scalars(select(Chunk)).all()
        assert chunks
        assert all(len(chunk.embedding or []) == 384 for chunk in chunks)
