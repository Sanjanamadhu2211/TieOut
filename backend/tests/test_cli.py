from pathlib import Path

from ingest.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def test_dry_run_checks_fixture_files() -> None:
    assert main([str(FIXTURES / "data"), "--dry-run"]) == 0


def test_dry_run_can_be_limited_to_companies() -> None:
    assert main([str(FIXTURES / "data"), "--dry-run", "--companies", "TCS"]) == 0


def test_bad_file_makes_the_run_fail(tmp_path: Path) -> None:
    folder = tmp_path / "TCS"
    folder.mkdir()
    (folder / "INTEGRATED_FILING_INDAS_1_01012026000000_WEB.xml").write_text(
        "<not-xbrl/>", encoding="utf-8"
    )

    assert main([str(tmp_path), "--dry-run"]) == 1


def test_unknown_company_folder_is_reported_not_failed(tmp_path: Path) -> None:
    folder = tmp_path / "NOPE"
    folder.mkdir()
    (folder / "results-2026-06-30.pdf").write_bytes(b"not a real pdf")

    assert main([str(tmp_path), "--dry-run"]) == 0
