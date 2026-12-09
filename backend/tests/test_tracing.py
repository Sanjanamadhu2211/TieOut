import json
import threading
from collections.abc import Iterator

import pytest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from sqlalchemy.orm import Session
from test_agent import (
    FACTS,
    NOT_FOUND,
    PASSAGE,
    SEARCH,
    FakeToolbox,
    Scripted,
    answer,
    claim,
)

from agent.loop import Result, run
from agent.tracing import setup_tracing
from llm.client import Completion

QUESTION = "What was TCS revenue ZZQUESTION?"
ANSWER_TEXT = "ZZANSWERWORDING {c1}."


class Boom:
    def complete(self, messages: list[dict[str, str]]) -> Completion:
        raise RuntimeError("boom ZZEXCEPTION")


@pytest.fixture(scope="module")
def traced() -> Iterator[tuple[InMemorySpanExporter, TracerProvider]]:
    exporter = InMemorySpanExporter()
    provider = setup_tracing(exporter)
    assert provider is not None
    try:
        yield exporter, provider
    finally:
        provider.shutdown()
        exporter.shutdown()


def finished(traced: tuple[InMemorySpanExporter, TracerProvider]) -> list[ReadableSpan]:
    exporter, provider = traced
    provider.force_flush()
    return list(exporter.get_finished_spans())


def dumped(traced: tuple[InMemorySpanExporter, TracerProvider]) -> str:
    rows = []
    for span in finished(traced):
        events = [(event.name, dict(event.attributes or {})) for event in span.events]
        rows.append(
            (
                span.name,
                dict(span.attributes or {}),
                events,
                span.status.description,
            )
        )
    return repr(rows)


def by_name(
    traced: tuple[InMemorySpanExporter, TracerProvider], name: str
) -> list[ReadableSpan]:
    return [span for span in finished(traced) if span.name == name]


def test_ask_span_tree_and_attributes(
    traced: tuple[InMemorySpanExporter, TracerProvider],
) -> None:
    exporter, _ = traced
    exporter.clear()
    model = Scripted(
        SEARCH,
        FACTS,
        answer(
            ANSWER_TEXT,
            [claim("c1", "f1", "123456.78", "FY2025")],
            ["c1"],
            passages=[1],
        ),
    )
    outcome: list[Result] = []

    def work() -> None:
        outcome.append(run(Session(), model, QUESTION, FakeToolbox(Session())))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    assert outcome[0].verdict == "answered"

    spans = finished(traced)
    asks = [span for span in spans if span.name == "ask"]
    assert len(asks) == 1
    ask = asks[0]
    assert ask.parent is None
    for span in spans:
        if span is not ask:
            assert span.parent is not None
            assert span.parent.span_id == ask.context.span_id

    models = [span for span in spans if span.name == "model"]
    assert len(models) == 3
    for span in models:
        attributes = span.attributes or {}
        assert attributes["input_tokens"] == 1
        assert attributes["output_tokens"] == 0
        assert attributes["cost"] == pytest.approx(0.01)
        assert attributes["latency_ms"] == pytest.approx(5.0)

    tools = [span for span in spans if span.name.startswith("tool ")]
    assert [span.name for span in tools] == ["tool search_docs", "tool get_facts"]
    for span in tools:
        attributes = span.attributes or {}
        assert attributes["tool_name"] == span.name.removeprefix("tool ")
        assert attributes["error"] is False

    attributes = ask.attributes or {}
    assert attributes["verdict"] == "answered"
    assert attributes["cost"] == pytest.approx(0.03)
    latency = attributes["latency_ms"]
    assert isinstance(latency, float) and latency >= 15.0
    assert attributes["failure_kinds"] == ()
    assert attributes["tool_call_count"] == 2

    text = dumped(traced)
    assert QUESTION not in text
    assert "ZZQUESTION" not in text
    assert "ZZANSWERWORDING" not in text
    assert PASSAGE.text not in text


def test_checker_failures_land_on_the_ask_span(
    traced: tuple[InMemorySpanExporter, TracerProvider],
) -> None:
    exporter, _ = traced
    exporter.clear()
    wrong = answer("Revenue was {c1}.", [claim("c1", "f1", "99", "FY2025")], ["c1"])
    model = Scripted(
        FACTS,
        wrong,
        answer(
            ANSWER_TEXT,
            [claim("c1", "f1", "123456.78", "FY2025")],
            ["c1"],
        ),
    )

    result = run(Session(), model, QUESTION, FakeToolbox(Session()))

    assert result.verdict == "answered"
    asks = by_name(traced, "ask")
    assert len(asks) == 1
    attributes = asks[0].attributes or {}
    assert attributes["failure_kinds"] == ("wrong_value",)
    assert attributes["tool_call_count"] == 1


def test_tool_error_marks_the_tool_span(
    traced: tuple[InMemorySpanExporter, TracerProvider],
) -> None:
    exporter, _ = traced
    exporter.clear()
    nope = json.dumps(
        {
            "tool": "get_facts",
            "args": {"companies": ["NOPE"], "metrics": [], "basis": "consolidated"},
        }
    )
    model = Scripted(nope, NOT_FOUND)

    result = run(Session(), model, QUESTION, FakeToolbox(Session()))

    assert result.tool_calls[0]["error"] == "Unknown company 'NOPE'."
    tools = [span for span in finished(traced) if span.name.startswith("tool ")]
    assert len(tools) == 1
    assert (tools[0].attributes or {})["error"] is True
    asks = by_name(traced, "ask")
    attributes = asks[0].attributes or {}
    assert attributes["verdict"] == "not_found"
    assert attributes["tool_call_count"] == 1
    assert "Unknown company" not in dumped(traced)


def test_model_exception_text_stays_out_of_spans(
    traced: tuple[InMemorySpanExporter, TracerProvider],
) -> None:
    exporter, _ = traced
    exporter.clear()

    with pytest.raises(RuntimeError, match="boom"):
        run(Session(), Boom(), QUESTION, FakeToolbox(Session()))

    spans = finished(traced)
    assert [span.name for span in spans] == ["model", "ask"]
    for span in spans:
        assert span.events == ()
    assert "ZZEXCEPTION" not in dumped(traced)


def test_tracing_stays_off_without_an_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    assert setup_tracing() is None
