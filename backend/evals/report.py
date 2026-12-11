import argparse
import json
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.schema import Benchmark, PageRef
from evals.scoring import Answer, Pair, Summary, score

COLUMNS = (
    "Questions",
    "Numeric accuracy",
    "Coverage",
    "Correct abstention",
    "Recall@5",
    "p95 latency (ms)",
    "Mean cost",
)


def load_results(path: Path) -> list[Pair]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    benchmark = Benchmark.model_validate_json(
        (path.parent / raw["benchmark"]).read_text(encoding="utf-8")
    )
    answers = {item["id"]: _answer(item) for item in raw["answers"]}
    known = {question.id for question in benchmark.questions}
    unknown = sorted(set(answers) - known)
    if unknown:
        raise ValueError(f"answers for unknown questions: {unknown}")
    return [
        (question, answers[question.id])
        for question in benchmark.questions
        if question.id in answers
    ]


def _answer(item: dict[str, Any]) -> Answer:
    return Answer(
        values=[Decimal(value) for value in item.get("values", [])],
        text=item.get("text"),
        abstained=item.get("abstained", False),
        retrieved_pages=[
            PageRef.model_validate(page) for page in item.get("pages", [])
        ],
        latency_ms=float(item["latency_ms"]),
        cost=float(item["cost"]),
        failures=item.get("failures", []),
    )


def failure_kinds(pairs: list[Pair]) -> list[str]:
    return [kind for _, answer in pairs for kind in answer.failures]


def _cell(value: float | None, spec: str = ".1%") -> str:
    if value is None:
        return "-"
    return format(value, spec)


def _row(name: str, summary: Summary) -> str:
    cells = [
        str(summary.count),
        _cell(summary.numeric_accuracy),
        _cell(summary.coverage),
        _cell(summary.abstention_accuracy),
        _cell(summary.recall_at_5),
        _cell(summary.p95_latency_ms, ".1f"),
        _cell(summary.mean_cost, ".4f"),
    ]
    return f"| {name} | " + " | ".join(cells) + " |"


def render(scores: dict[str, Summary], failures: Sequence[str] = ()) -> str:
    header = "| Type | " + " | ".join(COLUMNS) + " |"
    divider = "|" + "---|" * (len(COLUMNS) + 1)
    lines = ["# Benchmark report", "", header, divider]
    lines.append(_row("overall", scores["overall"]))
    for name in sorted(scores):
        if name != "overall":
            lines.append(_row(name, scores[name]))
    if failures:
        lines += ["", "## Checker failures", "", "| Kind | Count |", "|---|---|"]
        for kind, count in sorted(Counter(failures).items()):
            lines.append(f"| {kind} | {count} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a results file as markdown.")
    parser.add_argument("results", type=Path)
    args = parser.parse_args(argv)
    pairs = load_results(args.results)
    print(render(score(pairs), failure_kinds(pairs)), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
