import argparse
import logging
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.config import settings
from db.models import Company
from ingest.load import load_file, pdf_kind_and_period, read_companies, upsert_companies
from ingest.xbrl import parse_instance

log = logging.getLogger("ingest")
SUFFIXES = {".xml", ".pdf"}


def check_file(path: Path) -> None:
    if path.suffix.lower() == ".xml":
        parse_instance(path.read_bytes())
    else:
        pdf_kind_and_period(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load filings from <data dir>/<SYMBOL>/ folders."
    )
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--companies", help="comma-separated symbols, e.g. TCS,INFY")
    parser.add_argument(
        "--dry-run", action="store_true", help="check the files and write nothing"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not args.data_dir.is_dir():
        parser.error(f"not a directory: {args.data_dir}")

    rows = read_companies()
    known = {row["symbol"] for row in rows}
    wanted = (
        {name.strip() for name in args.companies.split(",")} if args.companies else None
    )

    engine = None
    if not args.dry_run:
        if settings.database_url is None:
            parser.error("DATABASE_URL is not set")
        engine = create_engine(settings.database_url)
        with Session(engine) as session, session.begin():
            upsert_companies(session, rows)

    loaded = skipped = failed = 0
    for folder in sorted(path for path in args.data_dir.iterdir() if path.is_dir()):
        symbol = folder.name
        if wanted is not None and symbol not in wanted:
            continue
        if symbol not in known:
            log.warning("unknown company folder, not loaded: %s", folder)
            continue

        for path in sorted(p for p in folder.iterdir() if p.suffix.lower() in SUFFIXES):
            try:
                if engine is None:
                    check_file(path)
                    loaded += 1
                    log.info("would load: %s", path)
                    continue
                with Session(engine) as session, session.begin():
                    company_id = session.execute(
                        select(Company.id).where(Company.symbol == symbol)
                    ).scalar_one()
                    if load_file(session, company_id, args.data_dir, path):
                        loaded += 1
                        log.info("loaded: %s", path)
                    else:
                        skipped += 1
                        log.info("already loaded: %s", path)
            except Exception:
                failed += 1
                log.exception("failed: %s", path)

    if engine is not None:
        engine.dispose()
    log.info("%d loaded, %d already loaded, %d failed", loaded, skipped, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
