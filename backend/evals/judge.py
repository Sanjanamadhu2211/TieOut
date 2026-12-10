import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from checker.evidence import Evidence
from llm.client import Completion

SYSTEM_PROMPT = (
    "You check a figure-based answer about an Indian company against the filing "
    "evidence rows it cites. Every figure in the answer must be backed by a row with "
    "the same company, metric, period, basis and value. Reply with one JSON object "
    'and nothing else: {"supported": true or false, "reason": "one short sentence"}.'
)
EXPECTED_KEYS = {"supported", "reason"}


class ChatModel(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> Completion: ...


@dataclass(frozen=True)
class Verdict:
    supported: bool
    reason: str


UNPARSEABLE = Verdict(False, "the judge reply was not the expected JSON object")


class Judge:
    def __init__(self, model: ChatModel) -> None:
        self.model = model
        self.calls = 0

    def check(
        self, question: str, answer: str, evidence: Sequence[Evidence]
    ) -> Verdict:
        self.calls += 1
        completion = self.model.complete(_messages(question, answer, evidence))
        return parse_verdict(completion.text)


def parse_verdict(text: str) -> Verdict:
    try:
        data: Any = json.loads(text)
    except ValueError:
        return UNPARSEABLE
    if not isinstance(data, dict) or set(data) != EXPECTED_KEYS:
        return UNPARSEABLE
    supported, reason = data["supported"], data["reason"]
    if not isinstance(supported, bool) or not isinstance(reason, str):
        return UNPARSEABLE
    return Verdict(supported, reason)


def _messages(
    question: str, answer: str, evidence: Sequence[Evidence]
) -> list[dict[str, str]]:
    rows = "\n".join(_row(item) for item in evidence)
    user = f"Question: {question}\nAnswer: {answer}\nEvidence rows:\n{rows}"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def _row(item: Evidence) -> str:
    return (
        f"{item.id}: {item.company}, {item.metric}, {item.period}, {item.basis},"
        f" {item.value} {item.unit} (tolerance {item.tolerance})"
    )
