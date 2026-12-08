import csv
import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from db.models import Chunk, Company, Document, Fact
from ingest.normalize import Filing, superseded
from ingest.pdf import chunk_pdf, embed
from ingest.xbrl import parse_instance

COMPANIES_CSV = Path(__file__).with_name("companies.csv")
IST = ZoneInfo("Asia/Kolkata")
FILED_AT = re.compile(r"_(\d{14})_")
PDF_NAME = re.compile(r"(annual-report|results)-(\d{4}-\d{2}-\d{2})\.pdf")
XBRL_KIND = "integrated-filing"
PDF_BASIS = "unspecified"


def read_companies() -> list[dict[str, str | None]]:
    with COMPANIES_CSV.open(encoding="utf-8", newline="") as handle:
        return [
            {
                "symbol": row["symbol"],
                "bse_code": row["bse_code"] or None,
                "name": row["name"],
                "sector": row["sector"] or None,
            }
            for row in csv.DictReader(handle)
        ]


def upsert_companies(session: Session, rows: list[dict[str, str | None]]) -> None:
    statement = insert(Company).values(rows)
    statement = statement.on_conflict_do_update(
        index_elements=["symbol"],
        set_={
            "bse_code": statement.excluded.bse_code,
            "name": statement.excluded.name,
            "sector": statement.excluded.sector,
        },
    )
    session.execute(statement)


def pdf_kind_and_period(path: Path) -> tuple[str, str]:
    match = PDF_NAME.fullmatch(path.name)
    if match is None:
        raise ValueError(f"unrecognised PDF name: {path.name}")
    period = match.group(2)
    date.fromisoformat(period)
    return match.group(1), period


def filed_at(path: Path) -> datetime:
    match = FILED_AT.search(path.name)
    if match is None:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC)
    return datetime.strptime(match.group(1), "%d%m%Y%H%M%S").replace(tzinfo=IST)


def load_file(session: Session, company_id: int, data_dir: Path, path: Path) -> bool:
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if session.scalar(select(Document.id).where(Document.sha256 == digest)) is not None:
        return False

    source = path.relative_to(data_dir).as_posix()
    if path.suffix.lower() == ".xml":
        instance = parse_instance(data)
        document = Document(
            company_id=company_id,
            kind=XBRL_KIND,
            period=instance.period,
            basis=instance.basis,
            filed_at=filed_at(path),
            source_url=source,
            sha256=digest,
        )
        session.add(document)
        session.flush()
        session.add_all(
            Fact(
                company_id=company_id,
                metric=fact.metric,
                period_start=fact.period_start,
                period_end=fact.period_end,
                basis=instance.basis,
                value_inr=fact.value,
                unit_raw=fact.unit,
                scale="actual",
                document_id=document.id,
                xbrl_tag=fact.xbrl_tag,
                decimals=fact.decimals,
            )
            for fact in instance.facts
        )
    else:
        kind, period = pdf_kind_and_period(path)
        document = Document(
            company_id=company_id,
            kind=kind,
            period=period,
            basis=PDF_BASIS,
            filed_at=filed_at(path),
            source_url=source,
            sha256=digest,
        )
        session.add(document)
        session.flush()
        chunks = chunk_pdf(path)
        texts = [chunk.text for chunk in chunks]
        vectors = embed(texts) if texts else []
        session.add_all(
            Chunk(
                document_id=document.id,
                page=chunk.page,
                bbox=list(chunk.bbox),
                section=chunk.section,
                text=chunk.text,
                embedding=vector,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )

    mark_revisions(session, document)
    return True


def mark_revisions(session: Session, document: Document) -> None:
    group = session.scalars(
        select(Document).where(
            Document.company_id == document.company_id,
            Document.kind == document.kind,
            Document.period == document.period,
            Document.basis == document.basis,
        )
    ).all()
    apply_revisions(group)


def apply_revisions(group: Sequence[Document]) -> None:
    older = superseded(Filing(item.sha256, item.filed_at) for item in group)
    for item in group:
        item.revised = item.sha256 in older
