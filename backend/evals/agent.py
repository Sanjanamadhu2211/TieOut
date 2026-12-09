from decimal import Decimal

from sqlalchemy.orm import Session

from agent import loop
from checker.evidence import Evidence
from evals.schema import PageRef, Question
from evals.scoring import Answer
from ingest.normalize import SCALES
from llm.client import LLMClient


def answer(session: Session, client: LLMClient, question: Question) -> Answer:
    result = loop.run(session, client, question.question)
    loop.record(session, question.question, result)
    return Answer(
        values=_values(result),
        text=result.text,
        abstained=result.verdict != "answered",
        retrieved_pages=[
            PageRef(source=passage.source, page=passage.page)
            for passage in result.retrieved
        ],
        latency_ms=result.latency_ms,
        cost=result.cost,
        failures=[failure.kind for failure in result.failures],
    )


def _values(result: loop.Result) -> list[Decimal]:
    if result.verdict != "answered" or result.draft is None:
        return []
    sources = {claim.id: claim.source for claim in result.draft.claims}
    return [
        _crore(result.evidence[sources[claim_id]])
        for claim_id in result.draft.answer_claims
    ]


def _crore(item: Evidence) -> Decimal:
    if item.unit == "INR":
        return item.value / SCALES["crore"]
    return item.value
