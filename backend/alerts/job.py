import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alerts.diff import FactRow, Finding, TextPassage, metric_jumps, new_risk_text
from db.models import Alert, Chunk, Company, Document, Fact
from ingest.load import XBRL_KIND, load_file, read_companies, upsert_companies

log = logging.getLogger("alerts")
SUFFIXES = {".xml", ".pdf"}


def batch_for(symbols: list[str], size: int, today: date) -> list[str]:
    if not symbols:
        return []
    start = (today.toordinal() * size) % len(symbols)
    return (symbols[start:] + symbols[:start])[:size]


def ingest_and_alert(
    session_factory: Callable[[], Session],
    data_dir: Path,
    jump_percent: float,
    batch_size: int,
    today: date,
) -> dict[str, int]:
    rows = read_companies()
    with session_factory() as session, session.begin():
        upsert_companies(session, rows)

    loaded = created = 0
    for symbol in batch_for([str(row["symbol"]) for row in rows], batch_size, today):
        try:
            with session_factory() as session, session.begin():
                company_id = session.scalar(
                    select(Company.id).where(Company.symbol == symbol)
                )
                if company_id is None:
                    continue
                folder = data_dir / symbol
                if folder.is_dir():
                    for path in sorted(folder.iterdir()):
                        if path.suffix.lower() in SUFFIXES and load_file(
                            session, company_id, data_dir, path
                        ):
                            loaded += 1
                findings = company_findings(session, company_id, jump_percent)
                created += store(session, company_id, findings)
        except Exception:
            log.exception("alerts failed for %s", symbol)
    return {"filings_loaded": loaded, "alerts_created": created}


def company_findings(
    session: Session, company_id: int, jump_percent: float
) -> list[Finding]:
    fact_rows = session.execute(
        select(
            Fact.id,
            Fact.document_id,
            Fact.metric,
            Fact.basis,
            Fact.period_start,
            Fact.period_end,
            Fact.value_inr,
            Document.revised,
        )
        .join(Document, Document.id == Fact.document_id)
        .where(Fact.company_id == company_id)
        .order_by(Document.filed_at.desc())
    ).all()
    facts = [
        FactRow(
            id=row.id,
            document_id=row.document_id,
            metric=row.metric,
            basis=row.basis,
            period_start=row.period_start,
            period_end=row.period_end,
            value=row.value_inr,
            revised=row.revised,
        )
        for row in fact_rows
    ]
    findings = metric_jumps(facts, jump_percent)

    filings = session.scalars(
        select(Document)
        .where(
            Document.company_id == company_id,
            Document.kind != XBRL_KIND,
            Document.revised.is_(False),
        )
        .order_by(Document.filed_at.desc())
    ).all()
    if not filings:
        return findings
    newest = filings[0]
    previous = next((doc for doc in filings[1:] if doc.kind == newest.kind), None)
    current = [
        TextPassage(chunk.id, newest.id, newest.source_url, chunk.page, chunk.text)
        for chunk in session.execute(
            select(Chunk.id, Chunk.page, Chunk.text).where(
                Chunk.document_id == newest.id
            )
        )
    ]
    earlier: list[str] = []
    if previous is not None:
        earlier = list(
            session.scalars(select(Chunk.text).where(Chunk.document_id == previous.id))
        )
    findings.extend(new_risk_text(current, earlier, newest.period))
    return findings


def store(session: Session, company_id: int, findings: list[Finding]) -> int:
    if not findings:
        return 0
    inserted = session.scalars(
        insert(Alert)
        .values(
            [
                {
                    "company_id": company_id,
                    "document_id": finding.document_id,
                    "kind": finding.kind,
                    "metric": finding.metric,
                    "period": finding.period,
                    "dedupe_key": finding.key,
                    "payload": finding.payload,
                }
                for finding in findings
            ]
        )
        .on_conflict_do_nothing(index_elements=["company_id", "dedupe_key"])
        .returning(Alert.id)
    ).all()
    return len(inserted)
