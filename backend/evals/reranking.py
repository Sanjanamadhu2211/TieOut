import time
from statistics import mean

from sqlalchemy.orm import Session

from api.config import settings
from evals.schema import PageRef, Question
from evals.scoring import RECALL_DEPTH, Answer, p95, recall_at_5
from retrieval.search import search

Measure = tuple[float, float]


def compare(session: Session, questions: list[Question]) -> str:
    targets = [question for question in questions if question.gold_pages]
    if not targets:
        return "## Re-ranker comparison\n\nNo questions with gold pages.\n"
    runs = {"without re-ranker": [_measure(session, q, rerank=False) for q in targets]}
    if settings.reranker_model is not None:
        runs["with re-ranker"] = [_measure(session, q, rerank=True) for q in targets]
    return _render(targets, runs)


def _measure(session: Session, question: Question, rerank: bool) -> Measure:
    started = time.perf_counter()
    passages = search(session, question.question, limit=RECALL_DEPTH, rerank=rerank)
    latency_ms = (time.perf_counter() - started) * 1000
    answer = Answer(
        retrieved_pages=[PageRef(source=p.source, page=p.page) for p in passages]
    )
    return recall_at_5(question, answer), latency_ms


def _render(questions: list[Question], runs: dict[str, list[Measure]]) -> str:
    header = ["Question"]
    for name in runs:
        header += [f"Recall@5 {name}", f"Latency {name} (ms)"]
    lines = [
        "## Re-ranker comparison",
        "",
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for index, question in enumerate(questions):
        cells = [question.id]
        for measures in runs.values():
            recall, latency_ms = measures[index]
            cells += [f"{recall:.1%}", f"{latency_ms:.1f}"]
        lines.append("| " + " | ".join(cells) + " |")

    summary = ["Mean recall, p95 latency"]
    for measures in runs.values():
        summary += [
            f"{mean(recall for recall, _ in measures):.1%}",
            f"{p95([latency for _, latency in measures]):.1f}",
        ]
    lines.append("| " + " | ".join(summary) + " |")
    return "\n".join(lines) + "\n"
