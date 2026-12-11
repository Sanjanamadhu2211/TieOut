import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from xml.parsers import expat

from ingest.metrics import local_name, metric_for_tag
from ingest.normalize import period_label

log = logging.getLogger(__name__)

XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
BASIS_TAG = "NatureOfReportStandaloneConsolidated"
BASES = ("standalone", "consolidated")


@dataclass(frozen=True)
class Fact:
    metric: str
    xbrl_tag: str
    period_start: date | None
    period_end: date
    value: Decimal
    unit: str
    decimals: str | None


@dataclass(frozen=True)
class Instance:
    basis: str
    period: str
    facts: list[Fact]


def parse_instance(data: bytes) -> Instance:
    _reject_dtd(data)
    root = ElementTree.fromstring(data)

    periods: dict[str, tuple[date | None, date]] = {}
    dimensional: set[str] = set()
    for element in root:
        if local_name(element.tag) != "context":
            continue
        context_id = element.get("id")
        if context_id is None:
            raise ValueError("context without id")
        if any(
            local_name(part.tag) in ("segment", "scenario") for part in element.iter()
        ):
            dimensional.add(context_id)
        else:
            periods[context_id] = _period(element)

    facts: dict[tuple[str, date | None, date], Fact] = {}
    basis_text = ""
    for element in root:
        context_id = element.get("contextRef")
        if context_id is None or context_id in dimensional:
            continue
        if context_id not in periods:
            raise ValueError(f"fact uses unknown context {context_id!r}")
        if element.get(XSI_NIL) == "true":
            continue

        tag = local_name(element.tag)
        unit = element.get("unitRef")
        if unit is None:
            if tag == BASIS_TAG:
                basis_text = (element.text or "").strip().lower()
            continue

        metric = metric_for_tag(tag)
        if metric is None:
            continue
        value = _decimal(element.text)
        if value is None:
            log.warning("non-numeric value skipped: %s", tag)
            continue

        period_start, period_end = periods[context_id]
        fact = Fact(
            metric, tag, period_start, period_end, value, unit, element.get("decimals")
        )
        key = (metric, period_start, period_end)
        existing = facts.setdefault(key, fact)
        if (existing.value, existing.unit, existing.decimals) != (
            fact.value,
            fact.unit,
            fact.decimals,
        ):
            raise ValueError(f"conflicting values for {metric} in {period_end}")

    if basis_text not in BASES:
        raise ValueError(f"unknown basis: {basis_text!r}")
    durations = [(start, end) for start, end in periods.values() if start is not None]
    if not durations:
        raise ValueError("no duration context")
    # Shortest span wins; among equal spans, the latest one is the current period.
    start, end = min(
        durations, key=lambda span: ((span[1] - span[0]).days, -span[1].toordinal())
    )
    return Instance(basis_text, period_label(start, end), list(facts.values()))


def _reject_dtd(data: bytes) -> None:
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _refuse_doctype
    parser.Parse(data, True)


def _refuse_doctype(*_: object) -> None:
    raise ValueError("XBRL files with a DTD are refused")


def _period(context: ElementTree.Element) -> tuple[date | None, date]:
    period = context.find("{*}period")
    if period is None:
        raise ValueError("context without period")
    instant = period.findtext("{*}instant")
    if instant is not None:
        return None, date.fromisoformat(instant.strip())
    start = period.findtext("{*}startDate", "")
    end = period.findtext("{*}endDate", "")
    return date.fromisoformat(start.strip()), date.fromisoformat(end.strip())


def _decimal(text: str | None) -> Decimal | None:
    try:
        value = Decimal((text or "").strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None
