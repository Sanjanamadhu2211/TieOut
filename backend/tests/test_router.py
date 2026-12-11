import pytest

from agent.loop import MAX_STEPS
from agent.router import FULL, SIMPLE, SIMPLE_STEPS, route


@pytest.mark.parametrize(
    "question",
    [
        "What was TCS revenue in FY2026?",
        "What was Infosys profit in Q1FY2026?",
        "What were Reliance EPS in FY 2025?",
        "what was tcs revenue in fy26",
    ],
)
def test_single_fact_questions_take_the_short_path(question: str) -> None:
    assert route(question) == (SIMPLE, SIMPLE_STEPS)


@pytest.mark.parametrize(
    "question",
    [
        "How much did TCS revenue grow from FY2025 to FY2026?",
        "What was TCS revenue in FY2026 vs FY2025?",
        "Compare TCS revenue in FY2026 with its FY2025 figure",
        "What was TCS margin in FY2026?",
        "What is the ratio of TCS debt to equity in FY2026?",
        "What was the change in TCS revenue in FY2026?",
        "What was TCS and INFY revenue in FY2026?",
        "What was TCS revenue and profit in FY2026?",
        "What was TCS revenue in FY2025 and FY2026?",
        "What was TCS revenue?",
    ],
)
def test_other_questions_take_the_full_path(question: str) -> None:
    assert route(question) == (FULL, MAX_STEPS)
