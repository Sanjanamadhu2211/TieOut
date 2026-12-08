import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import retrieval.search as search_module
from db.models import Chunk, Company, Document
from retrieval.search import Passage, fuse, search

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set")

BOX = [72.0, 72.0, 300.0, 90.0]
QUERY_VECTOR = [1.0] + [0.0] * 383
OTHER_VECTOR = [0.0, 1.0] + [0.0] * 382


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [QUERY_VECTOR for _ in texts]


def fake_score(query: str, texts: list[str]) -> list[float]:
    return [float(len(text)) for text in texts]


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search_module, "embed", fake_embed)
    monkeypatch.setattr(search_module, "_score", fake_score)


@pytest.fixture
def engine() -> Iterator[Engine]:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "db" / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)

    command.upgrade(config, "head")
    db = create_engine(DATABASE_URL)
    try:
        yield db
    finally:
        db.dispose()
        command.downgrade(config, "base")


def document(
    company_id: int, kind: str, period: str, digest: str, revised: bool = False
) -> Document:
    return Document(
        company_id=company_id,
        kind=kind,
        period=period,
        basis="unspecified",
        filed_at=datetime(2026, 7, 1, tzinfo=UTC),
        source_url=f"{digest}.pdf",
        sha256=digest * 64,
        revised=revised,
    )


def seed(session: Session) -> None:
    tcs = Company(symbol="TCS", name="Tata Consultancy Services")
    infy = Company(symbol="INFY", name="Infosys")
    session.add_all([tcs, infy])
    session.flush()

    annual = document(tcs.id, "annual-report", "2026-03-31", "a")
    results = document(tcs.id, "results", "2026-06-30", "b")
    restated = document(infy.id, "annual-report", "2026-03-31", "c", revised=True)
    current = document(infy.id, "annual-report", "2026-03-31", "d")
    session.add_all([annual, results, restated, current])
    session.flush()

    session.add_all(
        [
            Chunk(
                document_id=annual.id,
                page=1,
                bbox=BOX,
                section="Outlook",
                text="Revenue grew this year.",
                embedding=OTHER_VECTOR,
            ),
            Chunk(
                document_id=annual.id,
                page=2,
                bbox=BOX,
                section="Risks",
                text="Margins are under pressure.",
                embedding=QUERY_VECTOR,
            ),
            Chunk(
                document_id=results.id,
                page=1,
                bbox=BOX,
                section="Outlook",
                text="Revenue fell in the quarter.",
                embedding=OTHER_VECTOR,
            ),
            Chunk(
                document_id=restated.id,
                page=1,
                bbox=BOX,
                section="Outlook",
                text="Revenue was restated.",
                embedding=OTHER_VECTOR,
            ),
            Chunk(
                document_id=current.id,
                page=1,
                bbox=BOX,
                section="Outlook",
                text="Headcount rose.",
                embedding=OTHER_VECTOR,
            ),
        ]
    )
    session.commit()


def texts(passages: list[Passage]) -> list[str]:
    return [passage.text for passage in passages]


def test_rank_fusion_rewards_agreement() -> None:
    assert fuse([[1, 2, 3], [3, 1]]) == [1, 3, 2]


def test_rank_fusion_keeps_hits_from_one_list() -> None:
    assert fuse([[5], [6]]) == [5, 6]
    assert fuse([]) == []


def test_empty_query_returns_nothing(engine: Engine, fakes: None) -> None:
    with Session(engine) as session:
        assert search(session, "   ") == []


def test_keyword_and_vector_hits_are_both_found(
    engine: Engine, fakes: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(search_module, "CANDIDATES", 1)
    with Session(engine) as session:
        seed(session)
        found = texts(search(session, "revenue"))

    assert "Margins are under pressure." in found
    assert any("Revenue" in text for text in found)
    assert "Headcount rose." not in found


def test_a_full_question_matches_by_keyword(engine: Engine, fakes: None) -> None:
    with Session(engine) as session:
        seed(session)
        document_id = session.scalars(select(Document.id)).first()
        assert document_id is not None
        # No embedding, so only the keyword half can find it.
        session.add(
            Chunk(
                document_id=document_id,
                page=3,
                bbox=BOX,
                text="A dividend was declared.",
            )
        )
        session.commit()
        found = texts(search(session, "how much dividend will shareholders receive?"))

    assert "A dividend was declared." in found


def test_filters_narrow_results(engine: Engine, fakes: None) -> None:
    with Session(engine) as session:
        seed(session)
        by_company = search(session, "revenue", company="INFY")
        by_period = search(session, "revenue", period="2026-06-30")
        by_section = search(session, "revenue", section="Risks")

    assert texts(by_company) == ["Headcount rose."]
    assert [passage.company for passage in by_company] == ["INFY"]
    assert texts(by_period) == ["Revenue fell in the quarter."]
    assert texts(by_section) == ["Margins are under pressure."]


def test_revised_documents_are_excluded(engine: Engine, fakes: None) -> None:
    with Session(engine) as session:
        seed(session)
        found = texts(search(session, "restated"))

    assert "Revenue was restated." not in found


def test_odd_query_characters_do_not_raise(engine: Engine, fakes: None) -> None:
    queries = ["'\"()&|!:*<->", "revenue\\", "a OR -- ;DROP TABLE chunks"]
    with Session(engine) as session:
        seed(session)
        for query in queries:
            assert isinstance(search(session, query), list)
