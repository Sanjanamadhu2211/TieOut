import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TABLES = {"companies", "documents", "facts", "chunks", "answers"}


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set")
def test_migrations_upgrade_and_downgrade() -> None:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "db" / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)
    engine = create_engine(DATABASE_URL)

    try:
        command.upgrade(config, "head")
        assert TABLES <= set(inspect(engine).get_table_names())

        command.downgrade(config, "base")
        assert not TABLES & set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            vector = connection.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()
        assert vector == 0
    finally:
        engine.dispose()
