import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from api.config import settings
from evals import agent, baseline, reranking
from evals.report import failure_kinds, load_results, render
from evals.schema import Benchmark, Question
from evals.scoring import Answer, score
from llm.client import LLMClient

System = Callable[[Session, LLMClient, Question], Answer]

SYSTEMS: dict[str, System] = {"baseline": baseline.answer, "tieout": agent.answer}
SPLITS = ("dev", "test")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a system over a benchmark split.")
    parser.add_argument("--system", choices=sorted(SYSTEMS), required=True)
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--split", choices=SPLITS, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rerank-compare", action="store_true")
    args = parser.parse_args(argv)
    if settings.database_url is None:
        parser.error("DATABASE_URL is not set")
    if args.rerank_compare and args.split != "dev":
        parser.error("--rerank-compare runs on the dev split")

    benchmark = Benchmark.model_validate_json(
        args.benchmark.read_text(encoding="utf-8")
    )
    questions = [
        question for question in benchmark.questions if question.split == args.split
    ]
    if args.limit is not None:
        questions = questions[: args.limit]

    system = SYSTEMS[args.system]
    client = LLMClient(settings, offline=args.offline)
    engine = create_engine(settings.database_url)
    try:
        with Session(engine) as session:
            rows = [
                _run_one(system, session, client, question) for question in questions
            ]
            comparison = (
                reranking.compare(session, questions) if args.rerank_compare else None
            )
    finally:
        engine.dispose()

    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    benchmark_ref = os.path.relpath(args.benchmark.resolve(), out.parent.resolve())
    results = {
        "system": args.system,
        "split": args.split,
        "benchmark": Path(benchmark_ref).as_posix(),
        "answers": rows,
    }
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    pairs = load_results(out)
    report = render(score(pairs), failure_kinds(pairs))
    if comparison is not None:
        report += "\n" + comparison
    out.with_suffix(".md").write_text(report, encoding="utf-8")
    print(report, end="")

    failed = sum("error" in row for row in rows)
    if failed:
        print(f"{failed} of {len(rows)} questions failed", file=sys.stderr)
    return 1 if failed else 0


def _run_one(
    system: System, session: Session, client: LLMClient, question: Question
) -> dict[str, Any]:
    try:
        result = system(session, client, question)
    except Exception as error:
        session.rollback()
        print(f"{question.id}: {error}", file=sys.stderr)
        return {
            "id": question.id,
            "error": f"{type(error).__name__}: {error}",
            "values": [],
            "abstained": False,
            "pages": [],
            "latency_ms": 0.0,
            "cost": 0.0,
            "failures": [],
        }
    return {
        "id": question.id,
        "values": [str(value) for value in result.values],
        "text": result.text,
        "abstained": result.abstained,
        "pages": [page.model_dump() for page in result.retrieved_pages],
        "latency_ms": result.latency_ms,
        "cost": result.cost,
        "failures": result.failures,
    }


if __name__ == "__main__":
    raise SystemExit(main())
