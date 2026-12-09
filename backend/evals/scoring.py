from dataclasses import dataclass, field
from decimal import Decimal
from itertools import permutations
from math import ceil
from statistics import mean

from evals.schema import NUMERIC_TYPES, PageRef, Question

RECALL_DEPTH = 5


@dataclass
class Answer:
    values: list[Decimal] = field(default_factory=list)
    text: str | None = None
    abstained: bool = False
    retrieved_pages: list[PageRef] = field(default_factory=list)
    latency_ms: float = 0.0
    cost: float = 0.0
    failures: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Summary:
    count: int
    numeric_accuracy: float | None
    coverage: float | None
    abstention_accuracy: float | None
    recall_at_5: float | None
    p95_latency_ms: float | None
    mean_cost: float | None


Pair = tuple[Question, Answer]


def within_tolerance(value: Decimal, gold: Decimal, tolerance: Decimal) -> bool:
    return abs(value - gold) <= tolerance * abs(gold)


def _all_within(
    values: list[Decimal], golds: list[Decimal], tolerance: Decimal
) -> bool:
    return all(
        within_tolerance(value, gold, tolerance)
        for value, gold in zip(values, golds, strict=True)
    )


def numeric_match(question: Question, answer: Answer) -> bool:
    if answer.abstained or isinstance(question.gold, str):
        return False
    golds = [question.gold] if isinstance(question.gold, Decimal) else question.gold
    if len(answer.values) != len(golds):
        return False
    if question.type == "comparison":
        return any(
            _all_within(list(order), golds, question.tolerance)
            for order in permutations(answer.values)
        )
    return _all_within(answer.values, golds, question.tolerance)


def recall_at_5(question: Question, answer: Answer) -> float:
    gold = set(question.gold_pages)
    found = gold & set(answer.retrieved_pages[:RECALL_DEPTH])
    return len(found) / len(gold)


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[ceil(0.95 * len(ordered)) - 1]


def _share(flags: list[bool]) -> float | None:
    if not flags:
        return None
    return sum(flags) / len(flags)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return mean(values)


def summarize(pairs: list[Pair]) -> Summary:
    numeric = [pair for pair in pairs if pair[0].type in NUMERIC_TYPES]
    unanswerable = [pair for pair in pairs if pair[0].type == "unanswerable"]
    text = [pair for pair in pairs if pair[0].type == "text"]
    return Summary(
        count=len(pairs),
        numeric_accuracy=_share([numeric_match(q, a) for q, a in numeric]),
        coverage=_share([not answer.abstained for _, answer in pairs]),
        abstention_accuracy=_share([answer.abstained for _, answer in unanswerable]),
        recall_at_5=_mean([recall_at_5(q, a) for q, a in text]),
        p95_latency_ms=p95([answer.latency_ms for _, answer in pairs]),
        mean_cost=_mean([answer.cost for _, answer in pairs]),
    )


def score(pairs: list[Pair]) -> dict[str, Summary]:
    result = {"overall": summarize(pairs)}
    for kind in sorted({question.type for question, _ in pairs}):
        result[kind] = summarize([pair for pair in pairs if pair[0].type == kind])
    return result
