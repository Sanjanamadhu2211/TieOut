from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db.models import Answer, Company, Document


def find(session: Session, vector: list[float], threshold: float) -> Answer | None:
    distance = Answer.embedding.cosine_distance(vector)
    row = session.execute(
        select(Answer, distance)
        .where(Answer.verdict == "answered", Answer.embedding.is_not(None))
        .order_by(distance)
        .limit(1)
    ).first()
    if row is None:
        return None
    answer: Answer = row[0]
    found: float = row[1]
    newest = _newest_filing(session, answer.claims)
    if not usable(1 - found, threshold, answer.filings_as_of, newest):
        return None
    return answer


def usable(
    similarity: float,
    threshold: float,
    built_from: datetime | None,
    newest: datetime | None,
) -> bool:
    if similarity < threshold:
        return False
    return newest is None or (built_from is not None and built_from >= newest)


def store(
    session: Session, answer: Answer, vector: list[float], payload: dict[str, Any]
) -> None:
    # Claimless answers name no company, so nothing could ever mark them stale.
    if answer.verdict != "answered" or not answer.claims:
        return
    answer.embedding = vector
    answer.payload = payload
    answer.filings_as_of = _newest_filing(session, answer.claims)
    session.commit()


def replay(
    session: Session,
    question: str,
    cached: Answer,
    route: str | None,
    latency_ms: float,
) -> None:
    session.add(
        Answer(
            question=question,
            claims=cached.claims,
            tool_calls=[],
            verdict="answered",
            failure_types=[],
            cost=0.0,
            latency_ms=latency_ms,
            route=route,
            cache_hit=True,
        )
    )
    session.commit()


def _newest_filing(session: Session, claims: list[dict[str, Any]]) -> datetime | None:
    companies = sorted({claim["company"] for claim in claims})
    if not companies:
        return None
    return session.scalar(
        select(func.max(Document.filed_at))
        .join(Company, Company.id == Document.company_id)
        .where(Company.symbol.in_(companies), Document.revised.is_(False))
    )
