import logging

import pytest

from ingest.metrics import local_name, metric_for_tag


@pytest.mark.parametrize(
    "tag",
    [
        "RevenueFromOperations",
        "in-capmkt:RevenueFromOperations",
        "{http://www.example.com/ind-as}RevenueFromOperations",
    ],
)
def test_namespace_is_ignored(tag: str) -> None:
    assert local_name(tag) == "RevenueFromOperations"
    assert metric_for_tag(tag) == "revenue_from_operations"


def test_eps_tags_map_to_one_metric() -> None:
    assert metric_for_tag("BasicEarningsLossPerShare") == "basic_eps"
    assert metric_for_tag("DilutedEarningsLossPerShare") == "diluted_eps"


def test_unknown_tag_is_logged_not_guessed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="ingest.metrics"):
        assert metric_for_tag("in-capmkt:SomeCompanySpecificLine") is None

    assert "SomeCompanySpecificLine" in caplog.text
