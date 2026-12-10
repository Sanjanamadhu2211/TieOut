import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agent.cache import find, replay, store, usable
from db.models import Answer, Company, Document

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

needs_database = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)

JAN = datetime(2026, 1, 1, tzinfo=UTC)
JUNE = datetime(2026, 6, 1, tzinfo=UTC)
CLAIM: dict[str, Any] = {
    "id": "c1",
    "company": "TCS",
    "metric": "revenue_from_operations",
}


class NoSession:
    """Stands in for a session the rejected paths must never touch."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"session.{name} was used")


def unit(index: int) -> list[float]:
    vector = [0.0] * 384
    vector[index] = 1.0
    return vector


def test_similarity_must_reach_the_threshold() -> None:
    assert usable(0.95, 0.95, JAN, JAN)
    assert not usable(0.94, 0.95, JAN, JAN)


def test_newer_filing_makes_the_answer_stale() -> None:
    assert not usable(0.99, 0.95, JAN, JUNE)
    assert usable(0.99, 0.95, JUNE, JAN)


def test_answer_with_no_filings_at_lookup_is_usable() -> None:
    assert usable(0.99, 0.95, None, None)


def test_answer_without_a_filing_timestamp_is_stale_once_filings_exist() -> None:
    assert not usable(0.99, 0.95, None, JAN)


def test_store_ignores_answers_that_are_not_verified_or_have_no_claims() -> None:
    refused = Answer(verdict="unverified", claims=[CLAIM])
    claimless = Answer(verdict="answered", claims=[])
    store(cast(Session, NoSession()), refused, unit(0), {})
    store(cast(Session, NoSession()), claimless, unit(0), {})
    assert refused.embedding is None
    assert claimless.embedding is None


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


def add_filing(
    session: Session, company: Company, filed_at: datetime, tag: str
) -> None:
    session.add(
        Document(
            company_id=company.id,
            kind="results",
            period="FY2026",
            basis="consolidated",
            filed_at=filed_at,
            source_url=f"tcs/{tag}.pdf",
            sha256=tag.ljust(64, "0"),
        )
    )
    session.commit()


@needs_database
def test_stored_answer_is_found_until_a_newer_filing_arrives(engine: Engine) -> None:
    with Session(engine) as session:
        company = Company(symbol="TCS", name="Tata Consultancy Services Ltd.")
        session.add(company)
        session.commit()
        add_filing(session, company, JAN, "jan")

        answer = Answer(
            question="What was TCS revenue?",
            claims=[CLAIM],
            tool_calls=[],
            verdict="answered",
            failure_types=[],
            cost=0.01,
            latency_ms=1.0,
        )
        session.add(answer)
        session.commit()
        store(session, answer, unit(0), {"segments": []})

        found = find(session, unit(0), 0.95)
        assert found is not None
        assert found.payload == {"segments": []}
        assert find(session, unit(1), 0.95) is None

        add_filing(session, company, JUNE, "june")
        assert find(session, unit(0), 0.95) is None

        replay(session, "TCS revenue please", answer, "simple", 2.0)
        hit = session.query(Answer).filter(Answer.cache_hit.is_(True)).one()
        assert hit.cost == 0.0
        assert hit.claims == [CLAIM]
        assert hit.embedding is None
