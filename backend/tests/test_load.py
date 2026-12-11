from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from db.models import Document
from ingest.load import apply_revisions, filed_at, pdf_kind_and_period, read_companies

IST = ZoneInfo("Asia/Kolkata")


def document(sha: str, filed: datetime, revised: bool = False) -> Document:
    item = Document(sha256=sha, filed_at=filed, revised=revised)
    return item


def test_filed_at_reads_nse_timestamp_as_ist() -> None:
    path = Path("INTEGRATED_FILING_INDAS_1702930_28072026033426_WEB.xml")

    assert filed_at(path) == datetime(2026, 7, 28, 3, 34, 26, tzinfo=IST)


def test_newer_filing_marks_older_as_revised() -> None:
    older = document("a" * 64, datetime(2026, 7, 28, tzinfo=UTC))
    newer = document("b" * 64, datetime(2026, 7, 30, tzinfo=UTC))

    apply_revisions([newer, older])

    assert older.revised is True
    assert newer.revised is False


def test_older_filing_arriving_late_is_the_revised_one() -> None:
    newer = document("b" * 64, datetime(2026, 7, 30, tzinfo=UTC))
    late = document("a" * 64, datetime(2026, 7, 28, tzinfo=UTC))

    apply_revisions([newer, late])

    assert late.revised is True
    assert newer.revised is False


def test_pdf_name_gives_kind_and_period_end() -> None:
    assert pdf_kind_and_period(Path("annual-report-2026-03-31.pdf")) == (
        "annual-report",
        "2026-03-31",
    )
    assert pdf_kind_and_period(Path("results-2026-06-30.pdf")) == (
        "results",
        "2026-06-30",
    )


def test_unknown_pdf_name_is_refused() -> None:
    with pytest.raises(ValueError, match="unrecognised PDF name"):
        pdf_kind_and_period(Path("notes-2026-06-30.pdf"))


def test_companies_csv_maps_empty_bse_code_to_none() -> None:
    rows = {row["symbol"]: row for row in read_companies()}

    assert rows["INFY"]["bse_code"] is None
    assert rows["INFY"]["name"]
