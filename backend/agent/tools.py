from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from checker.evidence import Evidence
from db.models import Company, Document, Fact
from ingest.metrics import METRICS
from ingest.normalize import period_label
from retrieval.search import Passage, search

BASES = ("standalone", "consolidated")
METRIC_NAMES = frozenset(METRICS.values())
FACT_LIMIT = 60
PERCENT_TOLERANCE = Decimal("0.05")
OPERATIONS = ("percent_change", "difference", "percent_of", "ratio", "sum")


class ToolError(Exception):
    pass


class Toolbox:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.evidence: dict[str, Evidence] = {}
        self.passages: dict[int, Passage] = {}
        self._calculated = 0

    def get_facts(
        self,
        companies: list[str],
        metrics: list[str],
        periods: list[str] | None = None,
        basis: str = "consolidated",
    ) -> list[Evidence]:
        if basis not in BASES:
            raise ToolError(f"Unknown basis {basis!r}; use standalone or consolidated.")
        known = set(
            self.session.scalars(
                select(Company.symbol).where(Company.symbol.in_(companies))
            )
        )
        for symbol in companies:
            if symbol not in known:
                raise ToolError(f"Unknown company {symbol!r}.")
        for metric in metrics:
            if metric not in METRIC_NAMES:
                raise ToolError(f"Unknown metric {metric!r}.")

        statement = (
            select(Fact, Company.symbol, Document.source_url)
            .join(Company, Company.id == Fact.company_id)
            .join(Document, Document.id == Fact.document_id)
            .where(
                Company.symbol.in_(companies),
                Fact.metric.in_(metrics),
                Fact.basis == basis,
                Document.revised.is_(False),
            )
            # Newest first, so setdefault keeps the latest filing for each figure.
            .order_by(
                Company.symbol,
                Fact.metric,
                Fact.period_end,
                Document.filed_at.desc(),
            )
        )
        found: dict[tuple[str, str, date | None, date], Evidence] = {}
        for fact, symbol, source_url in self.session.execute(statement):
            try:
                period = period_label(fact.period_start, fact.period_end)
            except ValueError:
                continue
            if periods is not None and period not in periods:
                continue
            found.setdefault(
                (symbol, fact.metric, fact.period_start, fact.period_end),
                Evidence(
                    id=f"f{fact.id}",
                    company=symbol,
                    metric=fact.metric,
                    period=period,
                    basis=fact.basis,
                    value=fact.value_inr,
                    unit="INR_per_share" if "eps" in fact.metric else "INR",
                    tolerance=_tolerance(fact.decimals),
                    documents=(source_url,),
                ),
            )

        if len(found) > FACT_LIMIT:
            raise ToolError(
                f"The request matches {len(found)} figures; narrow the companies, "
                "metrics or periods."
            )
        results = list(found.values())
        self.evidence.update((item.id, item) for item in results)
        return results

    def calculate(self, op: str, inputs: list[str]) -> Evidence:
        if op not in OPERATIONS:
            raise ToolError(
                f"Unknown operation {op!r}; use one of {', '.join(OPERATIONS)}."
            )
        operands = [self._known(evidence_id) for evidence_id in inputs]
        if op == "sum":
            if len(operands) < 2:
                raise ToolError("sum needs at least two inputs.")
        elif len(operands) != 2:
            raise ToolError(f"{op} needs exactly two inputs, got {len(operands)}.")

        if op in ("percent_change", "difference"):
            shared = ("company", "metric", "basis", "unit")
        else:
            shared = ("company", "period", "basis", "unit")
        for field in shared:
            if len({getattr(item, field) for item in operands}) > 1:
                raise ToolError(f"The inputs of {op} differ in {field}.")

        # A swapped pair would give a believable change with the wrong sign and period.
        if op in ("percent_change", "difference"):
            first, second = (_chronology(item.period) for item in operands)
            if first[0] != second[0] or first >= second:
                raise ToolError(
                    f"{op} needs the earlier period first, then a later one "
                    "of the same length."
                )
        elif len(set(inputs)) != len(inputs):
            raise ToolError(f"The inputs of {op} must be different figures.")

        if op == "percent_change":
            old, new = operands
            if old.value <= 0:
                raise ToolError(
                    "percent_change needs a positive old value, "
                    f"but {old.id} is {old.value}."
                )
            derived = replace(
                new,
                value=(new.value - old.value) / old.value * 100,
                unit="percent",
                tolerance=PERCENT_TOLERANCE,
            )
        elif op == "difference":
            old, new = operands
            derived = replace(
                new,
                value=new.value - old.value,
                tolerance=old.tolerance + new.tolerance,
            )
        elif op == "percent_of":
            part, whole = operands
            if whole.value == 0:
                raise ToolError(f"Cannot take a percent of {whole.id}, which is zero.")
            derived = replace(
                part,
                value=part.value / whole.value * 100,
                unit="percent",
                tolerance=PERCENT_TOLERANCE,
            )
        elif op == "ratio":
            numerator, denominator = operands
            if denominator.value == 0:
                raise ToolError(f"Cannot divide by {denominator.id}, which is zero.")
            derived = replace(
                numerator,
                value=numerator.value / denominator.value,
                unit="times",
                tolerance=PERCENT_TOLERANCE,
            )
        else:
            derived = replace(
                operands[0],
                metric="+".join(item.metric for item in operands),
                value=sum((item.value for item in operands), Decimal(0)),
                tolerance=sum((item.tolerance for item in operands), Decimal(0)),
            )

        self._calculated += 1
        documents = tuple(
            dict.fromkeys(document for item in operands for document in item.documents)
        )
        result = replace(
            derived,
            id=f"k{self._calculated}",
            documents=documents,
            formula=f"{op}({', '.join(inputs)})",
        )
        self.evidence[result.id] = result
        return result

    def search_docs(self, query: str, company: str | None = None) -> list[Passage]:
        passages = search(self.session, query, company=company)
        self.passages.update((passage.chunk_id, passage) for passage in passages)
        return passages

    def _known(self, evidence_id: str) -> Evidence:
        found = self.evidence.get(evidence_id)
        if found is None:
            raise ToolError(
                f"Unknown evidence id {evidence_id!r}; "
                "use only ids returned by earlier calls."
            )
        return found


def _chronology(period: str) -> tuple[bool, int, str]:
    quarter, year = period.split("FY")
    return bool(quarter), int(year), quarter


def _tolerance(decimals: str | None) -> Decimal:
    if decimals is None or decimals == "INF":
        return Decimal(0)
    return Decimal("0.5") * Decimal(10) ** -int(decimals)
