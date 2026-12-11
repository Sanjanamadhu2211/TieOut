import json
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agent.loop import MAX_STEPS, Model, Result
from api.config import Settings
from api.locate import locate
from api.main import (
    RateLimiter,
    app,
    get_model,
    get_rate_limiter,
    get_runner,
    get_session_factory,
    get_settings,
)
from checker.check import Claim, Draft
from checker.evidence import Evidence
from db.models import Answer, Company, Document, Fact
from retrieval.search import Passage

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
needs_database = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)

F1 = Evidence(
    id="f1",
    company="TCS",
    metric="revenue_from_operations",
    period="FY2026",
    basis="consolidated",
    value=Decimal("1234567800000"),
    unit="INR",
    tolerance=Decimal("5000000"),
    documents=("tcs/filing.xml",),
)
F2 = Evidence(
    id="f2",
    company="TCS",
    metric="revenue_from_operations",
    period="FY2025",
    basis="consolidated",
    value=Decimal("1000000000000"),
    unit="INR",
    tolerance=Decimal("5000000"),
    documents=("tcs/filing-2025.xml",),
)
K1 = Evidence(
    id="k1",
    company="TCS",
    metric="revenue_from_operations",
    period="FY2026",
    basis="consolidated",
    value=Decimal("21.50"),
    unit="percent",
    tolerance=Decimal("0.05"),
    documents=("tcs/filing.xml", "tcs/filing-2025.xml"),
    formula="percent_change(f1, f2)",
)
PASSAGE = Passage(
    chunk_id=1,
    company="TCS",
    kind="results",
    period="2026-03-31",
    source="tcs/results-2026-03-31.pdf",
    page=2,
    bbox=[10.0, 20.0, 110.0, 40.0],
    section=None,
    text="Revenue from operations grew.",
    score=1.0,
)


class FakeScalars:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    def all(self) -> list[Any]:
        return self.rows

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def __iter__(self) -> Iterator[Any]:
        return iter(self.rows)


class FakeSession:
    def __init__(
        self,
        recorded: list[Any] | None = None,
        scalar_result: Any = 0.0,
        fact: Fact | None = None,
        documents: list[Document] | None = None,
    ) -> None:
        self.recorded = recorded if recorded is not None else []
        self.scalar_result = scalar_result
        self.fact = fact
        self.documents = documents or []
        self.closed = False

    def scalar(self, statement: Any) -> Any:
        return self.scalar_result

    def scalars(self, statement: Any) -> FakeScalars:
        return FakeScalars(cast(list[Any], self.documents))

    def get(self, model: Any, ident: Any) -> Any:
        return self.fact

    def add(self, item: Any) -> None:
        self.recorded.append(item)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeRunner:
    def __init__(
        self,
        result: Result | None = None,
        error: Exception | None = None,
        steps: tuple[str, ...] = (),
        delay: float = 0.0,
    ) -> None:
        self.result = result
        self.error = error
        self.steps = steps
        self.delay = delay
        self.calls: list[str] = []
        self.budgets: list[int] = []

    def __call__(
        self,
        session: Session,
        model: Model,
        question: str,
        on_step: Callable[[str], None] | None = None,
        max_steps: int = 10,
    ) -> Result:
        self.calls.append(question)
        self.budgets.append(max_steps)
        for step in self.steps:
            if on_step is not None:
                on_step(step)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql://fake/db",
        "llm_base_url": "https://example.invalid",
        "llm_api_key": "test-key",
        "llm_model": "fake-model",
        "llm_input_price_per_million": 1.0,
        "llm_output_price_per_million": 2.0,
        "rate_limit_per_minute": 10,
        "daily_spend_cap": 1.0,
        "data_dir": "data",
    }
    values.update(overrides)
    return Settings(**values)


def answered_result() -> Result:
    draft = Draft(
        text="Revenue was {c1}, growth {c2} overall.",
        claims=[
            Claim(
                id="c1",
                value=Decimal("123456.78"),
                unit="INR",
                scale="crore",
                metric="revenue_from_operations",
                company="TCS",
                period="FY2026",
                basis="consolidated",
                source="f1",
            ),
            Claim(
                id="c2",
                value=Decimal("21.50"),
                unit="percent",
                scale="actual",
                metric="revenue_from_operations",
                company="TCS",
                period="FY2026",
                basis="consolidated",
                source="k1",
            ),
        ],
        answer_claims=["c1", "c2"],
        passages=[1],
    )
    return Result(
        verdict="answered",
        text="Revenue was ₹1,23,456.78 crore, growth 21.50% overall.",
        draft=draft,
        evidence={"f1": F1, "f2": F2, "k1": K1},
        cited=[PASSAGE],
        retrieved=[PASSAGE],
        failures=[],
        tool_calls=[],
        cost=0.01,
        latency_ms=1.0,
    )


def simple_result(verdict: str, text: str) -> Result:
    return Result(
        verdict=cast(Any, verdict),
        text=text,
        draft=None,
        evidence={},
        cited=[],
        retrieved=[],
        failures=[],
        tool_calls=[],
        cost=0.01,
        latency_ms=1.0,
    )


@contextmanager
def make_client(
    runner: FakeRunner,
    cfg: Settings | None = None,
    factory: Callable[[], Any] | None = None,
    limiter: RateLimiter | None = None,
) -> Iterator[TestClient]:
    cfg = cfg or make_settings()
    factory = factory or (lambda: FakeSession())
    limiter = limiter or RateLimiter()
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_model] = lambda: object()
    app.dependency_overrides[get_runner] = lambda: runner
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def events(text: str) -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    name = ""
    for line in text.splitlines():
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: "):
            found.append((name, json.loads(line.removeprefix("data: "))))
    return found


def test_router_gives_simple_questions_fewer_steps() -> None:
    runner = FakeRunner(simple_result("not_found", "x"))
    with make_client(runner, make_settings(router_enabled=True)) as client:
        client.post("/ask", json={"question": "What was TCS revenue in FY2026?"})
        client.post("/ask", json={"question": "How did TCS revenue grow in FY2026?"})
    assert runner.budgets == [4, MAX_STEPS]


def test_router_off_keeps_the_default_budget() -> None:
    runner = FakeRunner(simple_result("not_found", "x"))
    with make_client(runner) as client:
        client.post("/ask", json={"question": "What was TCS revenue in FY2026?"})
    assert runner.budgets == [MAX_STEPS]


def test_healthz() -> None:
    with make_client(FakeRunner(simple_result("not_found", "x"))) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": "hi", "extra": 1},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": 42},
        {"question": None},
    ],
)
def test_invalid_question(body: Any) -> None:
    with make_client(FakeRunner(simple_result("not_found", "x"))) as client:
        response = client.post("/ask", json=body)
    assert response.status_code == 422
    assert response.json() == {"error": "invalid_question"}


def test_invalid_json_is_invalid_question() -> None:
    with make_client(FakeRunner(simple_result("not_found", "x"))) as client:
        response = client.post(
            "/ask", content=b"{not json", headers={"content-type": "application/json"}
        )
    assert response.status_code == 422
    assert response.json() == {"error": "invalid_question"}


def test_too_large_body() -> None:
    body = b'{"question": "hi"}' + b" " * 5000
    with make_client(FakeRunner(simple_result("not_found", "x"))) as client:
        response = client.post(
            "/ask", content=body, headers={"content-type": "application/json"}
        )
    assert response.status_code == 413
    assert response.json() == {"error": "too_large"}


def test_rate_limit_counts_a_new_client_when_the_table_is_full() -> None:
    now = [1000.0]
    limiter = RateLimiter(window_seconds=60.0, clock=lambda: now[0])
    for index in range(10_001):
        assert limiter.retry_after(f"client-{index}", 1) is None
    assert limiter.retry_after("newcomer", 1) is None
    assert limiter.retry_after("newcomer", 1) is not None


def test_rate_limit_window_and_forwarded_for_ignored() -> None:
    now = [1000.0]
    limiter = RateLimiter(window_seconds=60.0, clock=lambda: now[0])
    runner = FakeRunner(
        simple_result("not_found", "I could not find this in the filings.")
    )
    cfg = make_settings(rate_limit_per_minute=2)
    with make_client(runner, cfg=cfg, limiter=limiter) as client:
        assert client.post("/ask", json={"question": "hi"}).status_code == 200
        assert client.post("/ask", json={"question": "hi"}).status_code == 200
        blocked = client.post(
            "/ask", json={"question": "hi"}, headers={"X-Forwarded-For": "9.9.9.9"}
        )
        assert blocked.status_code == 429
        assert blocked.json() == {"error": "rate_limited"}
        assert blocked.headers["retry-after"] == "60"
        now[0] += 61
        assert client.post("/ask", json={"question": "hi"}).status_code == 200


def test_not_configured() -> None:
    runner = FakeRunner(simple_result("not_found", "x"))
    for cfg in (
        make_settings(database_url=None),
        make_settings(llm_model=None),
        make_settings(llm_api_key=None),
        make_settings(llm_input_price_per_million=None),
    ):
        with make_client(runner, cfg=cfg) as client:
            response = client.post("/ask", json={"question": "hi"})
        assert response.status_code == 503
        assert response.json() == {"error": "not_configured"}
    assert runner.calls == []


def test_daily_limit() -> None:
    runner = FakeRunner(simple_result("not_found", "x"))

    def factory() -> FakeSession:
        return FakeSession(scalar_result=5.0)

    with make_client(runner, factory=factory) as client:
        response = client.post("/ask", json={"question": "hi"})
    assert response.status_code == 503
    assert response.json() == {"error": "daily_limit"}
    assert runner.calls == []


def test_daily_question_limit() -> None:
    runner = FakeRunner(simple_result("not_found", "x"))
    cfg = make_settings(daily_question_cap=3)

    def factory() -> FakeSession:
        return FakeSession(scalar_result=3)

    with make_client(runner, cfg=cfg, factory=factory) as client:
        response = client.post("/ask", json={"question": "hi"})
    assert response.status_code == 503
    assert response.json() == {"error": "daily_limit"}
    assert runner.calls == []


def test_answered_stream_shape_and_segments() -> None:
    runner = FakeRunner(answered_result(), steps=("get_facts", "calculate"))
    with make_client(runner) as client:
        response = client.post("/ask", json={"question": "What was TCS revenue?"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    found = events(response.text)
    assert [name for name, _ in found] == ["step", "step", "answer"]
    assert found[0][1] == {"tool": "get_facts"}
    assert found[1][1] == {"tool": "calculate"}
    answer = found[2][1]
    assert answer["verdict"] == "answered"
    assert answer["passages"] == [
        {
            "source": "tcs/results-2026-03-31.pdf",
            "page": 2,
            "bbox": [10.0, 20.0, 110.0, 40.0],
            "text": "Revenue from operations grew.",
        }
    ]
    segments = answer["segments"]
    assert segments[0] == {"type": "text", "text": "Revenue was "}
    assert segments[1]["type"] == "claim"
    assert segments[1]["id"] == "c1"
    assert segments[1]["display"] == "₹1,23,456.78 crore"
    assert segments[1]["company"] == "TCS"
    assert segments[1]["metric"] == "revenue_from_operations"
    assert segments[1]["period"] == "FY2026"
    assert segments[1]["basis"] == "consolidated"
    assert segments[1]["formula"] is None
    assert segments[1]["sources"] == [
        {"source": "tcs/filing.xml", "page": None, "bbox": None}
    ]
    assert segments[2] == {"type": "text", "text": ", growth "}
    assert segments[3]["display"] == "21.50%"
    assert segments[3]["formula"] == "percent_change(f1, f2)"
    assert segments[3]["sources"] == [
        {"source": "tcs/filing.xml", "page": None, "bbox": None},
        {"source": "tcs/filing-2025.xml", "page": None, "bbox": None},
    ]
    assert segments[4] == {"type": "text", "text": " overall."}
    assert runner.calls == ["What was TCS revenue?"]


@pytest.mark.parametrize(
    ("verdict", "text"),
    [
        ("not_found", "I could not find this in the filings."),
        ("unverified", "I could not verify this figure."),
    ],
)
def test_other_verdicts_are_single_text_segment(verdict: str, text: str) -> None:
    runner = FakeRunner(simple_result(verdict, text), steps=("search_docs",))
    with make_client(runner) as client:
        response = client.post("/ask", json={"question": "hi"})
    found = events(response.text)
    assert [name for name, _ in found] == ["step", "answer"]
    assert found[1][1] == {
        "verdict": verdict,
        "segments": [{"type": "text", "text": text}],
        "passages": [],
    }


def test_error_event_does_not_leak_exception_text() -> None:
    runner = FakeRunner(
        error=RuntimeError("secret-token-xyz at C:/private/path exploded"),
        steps=("get_facts",),
    )
    with make_client(runner) as client:
        response = client.post("/ask", json={"question": "hi"})
    assert response.status_code == 200
    assert "secret-token-xyz" not in response.text
    assert "C:/private" not in response.text
    found = events(response.text)
    assert found[-1] == ("error", {"message": "Something went wrong."})


def test_answer_is_recorded_even_if_client_disconnects() -> None:
    recorded: list[Any] = []
    runner = FakeRunner(
        simple_result("not_found", "I could not find this in the filings."),
        steps=("search_docs",),
        delay=0.2,
    )

    def factory() -> FakeSession:
        return FakeSession(recorded=recorded)

    with make_client(runner, factory=factory) as client:
        with client.stream("POST", "/ask", json={"question": "hi"}) as response:
            lines = response.iter_lines()
            assert next(lines).startswith("event:")
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not recorded:
        time.sleep(0.02)
    assert any(isinstance(item, Answer) for item in recorded)


def make_document(
    source: str, kind: str = "results", revised: bool = False
) -> Document:
    return Document(
        company_id=1,
        kind=kind,
        period="2026-03-31",
        basis="unspecified",
        filed_at=datetime(2026, 5, 1, tzinfo=UTC),
        source_url=source,
        sha256="a" * 64,
        revised=revised,
    )


def test_pdf_serves_known_document(tmp_path: Path) -> None:
    data = tmp_path / "data" / "tcs"
    data.mkdir(parents=True)
    payload = b"%PDF-fake"
    (data / "results-2026-03-31.pdf").write_bytes(payload)
    source = "tcs/results-2026-03-31.pdf"

    def factory() -> FakeSession:
        return FakeSession(scalar_result=make_document(source))

    cfg = make_settings(data_dir=str(tmp_path / "data"))
    runner = FakeRunner(simple_result("not_found", "x"))
    with make_client(runner, cfg=cfg, factory=factory) as client:
        response = client.get("/pdf", params={"source": source})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == payload


def test_pdf_rejects_traversal_absolute_non_pdf_unknown_and_missing(
    tmp_path: Path,
) -> None:
    root = tmp_path / "data"
    (root / "tcs").mkdir(parents=True)
    (root / "tcs" / "file.xml").write_bytes(b"<xml/>")
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"secret")
    cfg = make_settings(data_dir=str(root))
    runner = FakeRunner(simple_result("not_found", "x"))
    cases = [
        ("../secret.pdf", make_document("../secret.pdf")),
        (str(secret), make_document(str(secret))),
        ("tcs/file.xml", make_document("tcs/file.xml")),
        ("tcs/missing.pdf", make_document("tcs/missing.pdf")),
        ("tcs/unknown.pdf", None),
    ]
    for source, document in cases:

        def factory(document: Document | None = document) -> FakeSession:
            return FakeSession(scalar_result=document)

        with make_client(runner, cfg=cfg, factory=factory) as client:
            response = client.get("/pdf", params={"source": source})
        assert response.status_code == 404, source
        assert response.content != b"secret"


def write_pdf(path: Path, pages: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()


def make_fact() -> Fact:
    return Fact(
        id=7,
        company_id=1,
        metric="revenue_from_operations",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        basis="consolidated",
        value_inr=Decimal("1234567800000"),
        unit_raw="INR",
        scale="actual",
        document_id=1,
    )


def fact_evidence(value: str = "1234567800000", unit: str = "INR") -> Evidence:
    return Evidence(
        id="f7",
        company="TCS",
        metric="revenue_from_operations",
        period="FY2026",
        basis="consolidated",
        value=Decimal(value),
        unit=cast(Any, unit),
        tolerance=Decimal("0"),
        documents=("tcs/filing.xml",),
    )


def test_locate_finds_indian_crore_on_second_page(tmp_path: Path) -> None:
    source = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / source, ["Nothing here.", "Revenue 1,23,456.78 crore"])
    session = FakeSession(fact=make_fact(), documents=[make_document(source)])
    found = locate(cast(Session, session), tmp_path, fact_evidence())
    assert found is not None
    assert found["source"] == source
    assert found["page"] == 2
    assert len(found["bbox"]) == 4


def test_locate_finds_a_crore_figure_with_three_whole_digits(tmp_path: Path) -> None:
    source = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / source, ["Revenue 819.69 crore"])
    fact = make_fact()
    fact.value_inr = Decimal("8196860000")
    session = FakeSession(fact=fact, documents=[make_document(source)])
    found = locate(cast(Session, session), tmp_path, fact_evidence("8196860000"))
    assert found is not None and found["page"] == 1


def test_locate_finds_western_and_whole_number(tmp_path: Path) -> None:
    western = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / western, ["Revenue 123,456.78"])
    session = FakeSession(fact=make_fact(), documents=[make_document(western)])
    found = locate(cast(Session, session), tmp_path, fact_evidence())
    assert found is not None and found["page"] == 1

    whole_source = "tcs/annual-report-2026-03-31.pdf"
    write_pdf(tmp_path / whole_source, ["Revenue 1,50,000"])
    fact = make_fact()
    fact.value_inr = Decimal("1500000000000")
    session = FakeSession(
        fact=fact, documents=[make_document(whole_source, kind="annual-report")]
    )
    found = locate(
        cast(Session, session), tmp_path, fact_evidence(value="1500000000000")
    )
    assert found is not None and found["source"] == whole_source


def test_locate_skips_tiny_numbers_revised_wrong_kind_and_missing_files(
    tmp_path: Path,
) -> None:
    source = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / source, ["EPS 45.50 per share"])
    session = FakeSession(fact=make_fact(), documents=[make_document(source)])
    assert (
        locate(
            cast(Session, session), tmp_path, fact_evidence("45.50", "INR_per_share")
        )
        is None
    )

    write_pdf(tmp_path / "tcs/good.pdf", ["Revenue 1,23,456.78"])
    documents = [
        make_document(source, revised=True),
        make_document("tcs/other.pdf", kind="integrated-filing"),
        make_document("tcs/missing.pdf"),
        make_document("tcs/good.pdf"),
    ]
    session = FakeSession(fact=make_fact(), documents=documents)
    found = locate(cast(Session, session), tmp_path, fact_evidence())
    assert found is not None
    assert found["source"] == "tcs/good.pdf"


def test_locate_ignores_a_figure_inside_a_longer_number(tmp_path: Path) -> None:
    source = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / source, ["Revenue 1,819.69 crore"])
    fact = make_fact()
    fact.value_inr = Decimal("8196860000")
    session = FakeSession(fact=fact, documents=[make_document(source)])
    found = locate(cast(Session, session), tmp_path, fact_evidence("8196860000"))
    assert found is None


def test_locate_returns_none_without_a_hit(tmp_path: Path) -> None:
    source = "tcs/results-2026-03-31.pdf"
    write_pdf(tmp_path / source, ["Revenue 999.99"])
    session = FakeSession(fact=make_fact(), documents=[make_document(source)])
    assert locate(cast(Session, session), tmp_path, fact_evidence()) is None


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


def add_answer(engine: Engine, cost: float, when: datetime) -> None:
    with Session(engine) as session:
        session.add(
            Answer(
                question="hi",
                claims=[],
                tool_calls=[],
                verdict="not_found",
                failure_types=[],
                cost=cost,
                latency_ms=1.0,
                created_at=when,
            )
        )
        session.commit()


@needs_database
def test_daily_cap_sums_only_today(engine: Engine) -> None:
    now = datetime.now(UTC)
    add_answer(engine, 100.0, now - timedelta(days=1))
    add_answer(engine, 0.25, now)
    runner = FakeRunner(
        simple_result("not_found", "I could not find this in the filings.")
    )

    def factory() -> Session:
        return Session(engine)

    cfg = make_settings(database_url=DATABASE_URL, daily_spend_cap=1.0)
    with make_client(runner, cfg=cfg, factory=factory) as client:
        assert client.post("/ask", json={"question": "hi"}).status_code == 200
    cfg = make_settings(database_url=DATABASE_URL, daily_spend_cap=0.1)
    with make_client(runner, cfg=cfg, factory=factory) as client:
        response = client.post("/ask", json={"question": "hi"})
    assert response.status_code == 503
    assert response.json() == {"error": "daily_limit"}


@needs_database
def test_pdf_lookup_uses_document_row(engine: Engine, tmp_path: Path) -> None:
    source = "tcs/results-2026-03-31.pdf"
    path = tmp_path / "data" / source
    path.parent.mkdir(parents=True)
    path.write_bytes(b"%PDF-db")
    with Session(engine) as session:
        company = Company(symbol="TCS", name="Tata Consultancy Services")
        session.add(company)
        session.flush()
        session.add(
            Document(
                company_id=company.id,
                kind="results",
                period="2026-03-31",
                basis="unspecified",
                filed_at=datetime(2026, 5, 1, tzinfo=UTC),
                source_url=source,
                sha256="b" * 64,
            )
        )
        session.commit()
    runner = FakeRunner(simple_result("not_found", "x"))
    cfg = make_settings(database_url=DATABASE_URL, data_dir=str(tmp_path / "data"))
    with make_client(runner, cfg=cfg, factory=lambda: Session(engine)) as client:
        response = client.get("/pdf", params={"source": source})
    assert response.status_code == 200
    assert response.content == b"%PDF-db"
