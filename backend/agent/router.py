import re

from agent.loop import MAX_STEPS
from ingest.load import read_companies

SIMPLE = "simple"
FULL = "full"
SIMPLE_STEPS = 4

CALCULATION = re.compile(
    r"\b(growth|grow|grew|change|changed|compare|compared|comparison|ratio|margin"
    r"|vs|versus|between|difference|trend|percent|per cent)\b",
    re.IGNORECASE,
)
METRIC = re.compile(
    r"\b(revenue|sales|profit|income|expenses?|earnings|eps|ebitda|assets|liabilities"
    r"|equity|debt|cash|dividends?)\b",
    re.IGNORECASE,
)
PERIOD = re.compile(
    r"\b(?:(?:Q[1-4]|H[12]|9M)\s?)?FY\s?(?:20\d{2}|\d{2})\b", re.IGNORECASE
)
# A company is named by its symbol or by the first word of its name. Two
# companies sharing a first word both match, which sends the question to the
# full path; that is the safe side to err on.
COMPANIES = [
    re.compile(
        rf"\b(?:{re.escape(str(row['symbol']))}|"
        rf"{re.escape(str(row['name']).split()[0])})\b",
        re.IGNORECASE,
    )
    for row in read_companies()
]


def route(question: str) -> tuple[str, int]:
    if _is_simple(question):
        return SIMPLE, SIMPLE_STEPS
    return FULL, MAX_STEPS


def _is_simple(question: str) -> bool:
    if CALCULATION.search(question):
        return False
    companies = sum(1 for pattern in COMPANIES if pattern.search(question))
    metrics = {match.lower() for match in METRIC.findall(question)}
    periods = {re.sub(r"\s", "", match.upper()) for match in PERIOD.findall(question)}
    return companies == 1 and len(metrics) == 1 and len(periods) == 1
