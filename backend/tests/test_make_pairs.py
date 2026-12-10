import pytest

from evals.schema import Question
from tools.rerank.make_pairs import Span, build_pairs


def text_question(question_id: str, split: str) -> Question:
    return Question.model_validate(
        {
            "id": question_id,
            "type": "text",
            "question": "What did the company say about margins?",
            "gold": "Margins improved.",
            "unit": "text",
            "gold_pages": [{"source": "a.pdf", "page": 2}],
            "companies": ["AAA"],
            "split": split,
        }
    )


SPANS = [
    Span(1, "a.pdf", 2, "Margins improved this quarter."),
    Span(2, "a.pdf", 2, "Other text on the same page."),
    Span(3, "b.pdf", 5, "Margins fell in the other filing."),
    Span(4, "c.pdf", 1, "Headcount rose."),
    Span(5, "c.pdf", 9, "The company said nothing about margins or the company."),
]


def test_positive_is_on_the_gold_page_and_negatives_are_hard() -> None:
    pairs = build_pairs([text_question("dev-1", "dev")], SPANS, {"test-1"}, negatives=2)

    assert len(pairs) == 1
    assert pairs[0].question_id == "dev-1"
    assert pairs[0].positive.id == 1
    assert [span.id for span in pairs[0].negatives] == [5, 3]


def test_negatives_never_come_from_the_gold_page() -> None:
    pairs = build_pairs([text_question("dev-1", "dev")], SPANS, {"test-1"})

    negative_ids = {span.id for span in pairs[0].negatives}
    assert negative_ids.isdisjoint({1, 2})


def test_test_split_questions_are_refused() -> None:
    questions = [text_question("dev-1", "dev"), text_question("test-1", "test")]

    with pytest.raises(ValueError, match="test-1"):
        build_pairs(questions, SPANS, {"test-1"})
