import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

RISK_WORDS = re.compile(
    r"\b(litigation|penalty|default|qualified opinion|going concern|fraud"
    r"|notice from|show cause)\b",
    re.IGNORECASE,
)
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
WORD = re.compile(r"[a-z0-9]+")
SIMILAR_AT = 0.8


@dataclass(frozen=True)
class FactRow:
    id: int
    document_id: int
    metric: str
    basis: str
    period_start: date | None
    period_end: date
    value: Decimal
    revised: bool


@dataclass(frozen=True)
class TextPassage:
    id: int
    document_id: int
    source: str
    page: int | None
    text: str


@dataclass(frozen=True)
class Finding:
    kind: str
    key: str
    metric: str | None
    period: str
    document_id: int
    payload: dict[str, Any]


def months(fact: FactRow) -> int | None:
    if fact.period_start is None:
        return None
    end, start = fact.period_end, fact.period_start
    return (end.year - start.year) * 12 + end.month - start.month + 1


def metric_jumps(facts: Iterable[FactRow], jump_percent: float) -> list[Finding]:
    # Facts come newest filing first, so the first one seen for a period is kept.
    series: dict[tuple[str, str, int | None], dict[date, FactRow]] = defaultdict(dict)
    for fact in facts:
        if fact.revised:
            continue
        periods = series[(fact.metric, fact.basis, months(fact))]
        periods.setdefault(fact.period_end, fact)

    findings: list[Finding] = []
    for (metric, basis, _), periods in series.items():
        if len(periods) < 2:
            continue
        ordered = sorted(periods.values(), key=lambda fact: fact.period_end)
        old, new = ordered[-2], ordered[-1]
        if old.value == 0:
            continue
        change = (new.value - old.value) / abs(old.value) * 100
        if abs(change) <= jump_percent:
            continue
        period = new.period_end.isoformat()
        findings.append(
            Finding(
                kind="metric_jump",
                key=f"metric_jump|{metric}|{basis}|{period}",
                metric=metric,
                period=period,
                document_id=new.document_id,
                payload={
                    "basis": basis,
                    "percent_change": round(float(change), 2),
                    "old": _fact_citation(old),
                    "new": _fact_citation(new),
                },
            )
        )
    return findings


def _fact_citation(fact: FactRow) -> dict[str, Any]:
    return {
        "fact_id": fact.id,
        "period_end": fact.period_end.isoformat(),
        "value": str(fact.value),
    }


def sentence_set(text: str) -> frozenset[str]:
    sentences = (
        " ".join(WORD.findall(part.lower())) for part in SENTENCE_BREAK.split(text)
    )
    return frozenset(sentence for sentence in sentences if sentence)


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def new_risk_text(
    current: Sequence[TextPassage], previous: Sequence[str], period: str
) -> list[Finding]:
    earlier = [sentence_set(text) for text in previous]
    findings: list[Finding] = []
    for passage in current:
        if RISK_WORDS.search(passage.text) is None:
            continue
        sentences = sentence_set(passage.text)
        if any(jaccard(sentences, other) >= SIMILAR_AT for other in earlier):
            continue
        findings.append(
            Finding(
                kind="new_risk_text",
                key=f"new_risk_text|{passage.id}",
                metric=None,
                period=period,
                document_id=passage.document_id,
                payload={
                    "chunk_id": passage.id,
                    "source": passage.source,
                    "page": passage.page,
                    "text": passage.text,
                },
            )
        )
    return findings
