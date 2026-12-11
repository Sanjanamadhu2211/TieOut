import argparse
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from checker.check import Claim, Draft, check, render
from checker.evidence import Evidence
from evals.judge import Judge
from evals.mutations import make_mutants
from evals.schema import Benchmark, Question
from ingest.normalize import SCALES, period_label
from llm.client import LLMClient

CORRECT = "correct"
# Rupees of slack on a filing figure, as the checker tests use.
EVIDENCE_TOLERANCE = Decimal("0.5")


@dataclass(frozen=True)
class Outcome:
    kind: str
    checker_accepts: bool
    judge_accepts: bool


@dataclass(frozen=True)
class Row:
    kind: str
    cases: int
    checker_accepts: int
    judge_accepts: int

    @property
    def checker_rate(self) -> float | None:
        return self._rate(self.checker_accepts)

    @property
    def judge_rate(self) -> float | None:
        return self._rate(self.judge_accepts)

    def _rate(self, accepts: int) -> float | None:
        if not self.cases:
            return None
        # For correct answers the error is rejecting them, not accepting wrong ones.
        wrong = self.cases - accepts if self.kind == CORRECT else accepts
        return wrong / self.cases


def lookup_case(question: Question) -> tuple[Draft, dict[str, Evidence]] | None:
    if question.type != "lookup" or not isinstance(question.gold, Decimal):
        return None
    fact = question.gold_facts[0]
    period = period_label(fact.period_start, fact.period_end)
    item = Evidence(
        id="e1",
        company=fact.company,
        metric=fact.metric,
        period=period,
        basis=fact.basis,
        value=question.gold * SCALES["crore"],
        unit="INR",
        tolerance=EVIDENCE_TOLERANCE,
        documents=(),
    )
    claim = Claim(
        id="c1",
        value=question.gold,
        unit="INR",
        scale="crore",
        metric=fact.metric,
        company=fact.company,
        period=period,
        basis=fact.basis,
        source="e1",
    )
    text = f"{fact.company} {fact.metric} {period} was {{c1}}."
    return Draft(text=text, claims=[claim]), {"e1": item}


def run(benchmark: Benchmark, judge: Judge, seed: int) -> list[Outcome]:
    outcomes = []
    for index, question in enumerate(benchmark.questions):
        built = lookup_case(question)
        if built is None:
            continue
        draft, evidence = built
        cases = [(CORRECT, draft)]
        cases += [(m.kind, m.draft) for m in make_mutants(draft, seed + index)]
        for kind, case in cases:
            verdict = judge.check(
                question.question, render(case, evidence), list(evidence.values())
            )
            outcomes.append(Outcome(kind, not check(case, evidence), verdict.supported))
    return outcomes


def summarize(outcomes: list[Outcome]) -> list[Row]:
    rows: dict[str, Row] = {}
    for outcome in outcomes:
        row = rows.get(outcome.kind, Row(outcome.kind, 0, 0, 0))
        rows[outcome.kind] = Row(
            outcome.kind,
            row.cases + 1,
            row.checker_accepts + outcome.checker_accepts,
            row.judge_accepts + outcome.judge_accepts,
        )
    return list(rows.values())


def markdown(rows: list[Row], judge_calls: int) -> str:
    lines = [
        "| Case | Cases | Checker | Judge |",
        "|---|---:|---:|---:|",
    ]
    for row in rows:
        label = "correct answers (false rejects)" if row.kind == CORRECT else row.kind
        lines.append(
            f"| {label} | {row.cases} | {_percent(row.checker_rate)}"
            f" | {_percent(row.judge_rate)} |"
        )
    lines.append("")
    lines.append(f"LLM calls: checker 0, judge {judge_calls}.")
    return "\n".join(lines)


def to_json(rows: list[Row], judge_calls: int, seed: int) -> dict[str, Any]:
    return {
        "seed": seed,
        "llm_calls": {"checker": 0, "judge": judge_calls},
        "rows": [
            {
                "kind": row.kind,
                "cases": row.cases,
                "checker_rate": row.checker_rate,
                "judge_rate": row.judge_rate,
            }
            for row in rows
        ],
    }


def _percent(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.1%}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare the number checker with an LLM judge on wrong answers."
    )
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--offline", action="store_true", help="use cached judge replies only"
    )
    parser.add_argument("--json", type=Path, help="also write the results here")
    args = parser.parse_args(argv)

    benchmark = Benchmark.model_validate_json(
        args.benchmark.read_text(encoding="utf-8")
    )
    judge = Judge(LLMClient(offline=args.offline))
    rows = summarize(run(benchmark, judge, args.seed))
    print(markdown(rows, judge.calls))
    if args.json:
        args.json.write_text(
            json.dumps(to_json(rows, judge.calls, args.seed), indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
