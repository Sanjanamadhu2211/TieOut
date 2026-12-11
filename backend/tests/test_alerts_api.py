from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr

from api.config import Settings
from api.main import (
    app,
    get_alert_runner,
    get_session_factory,
    get_settings,
)

SECRET = "cron-secret"


class FakeResult:
    def all(self) -> list[Any]:
        return []


class FakeAlertSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []
        self.closed = False

    def execute(self, statement: Any) -> FakeResult:
        self.statements.append(statement)
        return FakeResult()

    def close(self) -> None:
        self.closed = True


class FakeRunner:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, cfg: Settings, factory: Any) -> dict[str, int]:
        self.calls += 1
        return {"filings_loaded": 0, "alerts_created": 0}


@contextmanager
def make_client(
    secret: str | None,
    session: FakeAlertSession | None = None,
    runner: FakeRunner | None = None,
    database: bool = True,
) -> Iterator[TestClient]:
    cfg = Settings(cron_secret=None if secret is None else SecretStr(secret))
    session = session or FakeAlertSession()
    runner = runner or FakeRunner()
    app.dependency_overrides[get_settings] = lambda: cfg
    factory = (lambda: session) if database else None
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_alert_runner] = lambda: runner
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_cron_runs_with_the_right_bearer_token() -> None:
    runner = FakeRunner()
    with make_client(SECRET, runner=runner) as client:
        response = client.get(
            "/internal/ingest-and-alert",
            headers={"Authorization": f"Bearer {SECRET}"},
        )

    assert response.status_code == 200
    assert response.json() == {"filings_loaded": 0, "alerts_created": 0}
    assert runner.calls == 1


def test_cron_rejects_missing_or_wrong_token() -> None:
    runner = FakeRunner()
    with make_client(SECRET, runner=runner) as client:
        missing = client.get("/internal/ingest-and-alert")
        wrong = client.get(
            "/internal/ingest-and-alert",
            headers={"Authorization": "Bearer nope"},
        )
        bare = client.get(
            "/internal/ingest-and-alert", headers={"Authorization": SECRET}
        )

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert bare.status_code == 401
    assert runner.calls == 0


def test_cron_is_unavailable_without_a_secret() -> None:
    runner = FakeRunner()
    with make_client(None, runner=runner) as client:
        response = client.get(
            "/internal/ingest-and-alert",
            headers={"Authorization": f"Bearer {SECRET}"},
        )

    assert response.status_code == 503
    assert runner.calls == 0


def test_alerts_limit_is_capped_at_100() -> None:
    session = FakeAlertSession()
    with make_client(SECRET, session=session) as client:
        response = client.get("/alerts?limit=500")

    assert response.status_code == 200
    assert response.json() == {"alerts": []}
    compiled = str(
        session.statements[0].compile(compile_kwargs={"literal_binds": True})
    )
    assert "LIMIT 100" in compiled
    assert session.closed


def test_alerts_limit_has_a_floor_of_one() -> None:
    session = FakeAlertSession()
    with make_client(SECRET, session=session) as client:
        client.get("/alerts?limit=0")

    compiled = str(
        session.statements[0].compile(compile_kwargs={"literal_binds": True})
    )
    assert "LIMIT 1" in compiled


def test_alerts_without_a_database_is_unavailable() -> None:
    with make_client(SECRET, database=False) as client:
        response = client.get("/alerts")

    assert response.status_code == 503
