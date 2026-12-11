"""Build re-ranker training pairs from the dev split of a benchmark.

Each line of the output is one (question, positive passage, hard negatives) record.
Hard negatives are the passages on other pages that share the most words with the
question. Only dev questions with gold pages are used, and test-split companies
never reach the passage pool.

    python -m tools.rerank.make_pairs --benchmark evals/benchmark.json --out pairs.jsonl
"""

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.config import settings
from db.models import Chunk, Company, Document
from evals.schema import Benchmark, PageRef, Question

HARD_NEGATIVES = 3
WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Span:
    id: int
    source: str
    page: int
    text: str


@dataclass(frozen=True)
class Pair:
    question_id: str
    question: str
    positive: Span
    negatives: tuple[Span, ...]


def build_pairs(
    questions: list[Question],
    spans: list[Span],
    test_ids: set[str],
    negatives: int = HARD_NEGATIVES,
) -> list[Pair]:
    leaked = sorted({question.id for question in questions} & test_ids)
    if leaked:
        raise ValueError(f"test-split questions in training pairs: {leaked}")

    pairs: list[Pair] = []
    for question in questions:
        query = _words(question.question)
        for gold in question.gold_pages:
            on_page = [span for span in spans if _is_on(span, gold)]
            if not on_page:
                continue
            positive = max(on_page, key=lambda span: (_overlap(query, span), -span.id))
            others = [span for span in spans if not _is_on(span, gold)]
            others.sort(key=lambda span: (-_overlap(query, span), span.id))
            pairs.append(
                Pair(
                    question.id,
                    question.question,
                    positive,
                    tuple(others[:negatives]),
                )
            )
    return pairs


def load_spans(session: Session, excluded_companies: list[str]) -> list[Span]:
    rows = session.execute(
        select(Chunk.id, Document.source_url, Chunk.page, Chunk.text)
        .join(Document, Chunk.document_id == Document.id)
        .join(Company, Company.id == Document.company_id)
        .where(
            Document.revised.is_(False),
            Chunk.page.is_not(None),
            Company.symbol.not_in(excluded_companies),
        )
    )
    return [
        Span(chunk_id, source, page, text)
        for chunk_id, source, page, text in rows
        if page is not None
    ]


def _is_on(span: Span, gold: PageRef) -> bool:
    return span.source == gold.source and span.page == gold.page


def _overlap(query: set[str], span: Span) -> int:
    return len(query & _words(span.text))


def _words(text: str) -> set[str]:
    return set(WORD.findall(text.lower()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build re-ranker training pairs.")
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--negatives", type=int, default=HARD_NEGATIVES)
    args = parser.parse_args(argv)
    if settings.database_url is None:
        parser.error("DATABASE_URL is not set")

    benchmark = Benchmark.model_validate_json(
        args.benchmark.read_text(encoding="utf-8")
    )
    dev = [question for question in benchmark.questions if question.split == "dev"]
    test_ids = {
        question.id for question in benchmark.questions if question.split == "test"
    }

    engine = create_engine(settings.database_url)
    try:
        with Session(engine) as session:
            spans = load_spans(session, benchmark.split.test)
    finally:
        engine.dispose()

    pairs = build_pairs(dev, spans, test_ids, args.negatives)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as file:
        for pair in pairs:
            file.write(json.dumps(asdict(pair)) + "\n")
    print(f"{len(pairs)} pairs from {len(dev)} dev questions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
