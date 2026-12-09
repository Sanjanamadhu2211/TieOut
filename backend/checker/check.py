import re
from dataclasses import dataclass
from decimal import MAX_EMAX, MIN_EMIN, ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from checker.evidence import Evidence, Unit
from ingest.normalize import SCALES

FailureKind = Literal[
    "untraced",
    "wrong_company",
    "wrong_metric",
    "wrong_period",
    "wrong_basis",
    "wrong_scale",
    "wrong_value",
]

CENT = Decimal("0.01")
PLACEHOLDER = re.compile(r"\{([^{}\s]+)\}")

MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)"
)
ALLOWED = re.compile(
    r"\b(?:"
    r"(?:(?:Q[1-4]|H[12]|9M) ?)?FY ?(?:20\d{2}(?:-\d{2})?|\d{2})"
    r"|Q[1-4]|H[12]|9M"
    r"|20\d{2}-\d{2}-\d{2}"
    rf"|\d{{1,2}} {MONTH} 20\d{{2}}"
    rf"|{MONTH} \d{{1,2}},? 20\d{{2}}"
    rf"|{MONTH} 20\d{{2}}"
    r")\b",
    re.ASCII,
)
# A figure spelled out needs one of these; the server writes units itself.
NUMBER_WORDS = re.compile(
    r"\b(?:hundred|thousand|lakh|lac|crore|million|billion|trillion"
    r"|percent|per cent)s?\b",
    re.IGNORECASE,
)

LABELS: tuple[tuple[str, FailureKind], ...] = (
    ("company", "wrong_company"),
    ("metric", "wrong_metric"),
    ("period", "wrong_period"),
    ("basis", "wrong_basis"),
)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    value: Decimal = Field(allow_inf_nan=False)
    unit: Unit
    scale: str
    metric: str
    company: str
    period: str
    basis: str
    source: str


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    claims: list[Claim]
    answer_claims: list[str] = []
    passages: list[int] = []


@dataclass(frozen=True)
class Failure:
    kind: FailureKind
    detail: str


def check(draft: Draft, evidence: dict[str, Evidence]) -> list[Failure]:
    known = {claim.id for claim in draft.claims}
    failures = _draft_failures(draft, known)
    for claim in draft.claims:
        failures += _claim_failures(claim, evidence)
    return failures


def render(draft: Draft, evidence: dict[str, Evidence]) -> str:
    claims = {claim.id: claim for claim in draft.claims}

    def fill(match: re.Match[str]) -> str:
        claim = claims[match.group(1)]
        item = evidence[claim.source]
        return format_value(item.value, item.unit, claim.scale)

    return PLACEHOLDER.sub(fill, draft.text)


def _draft_failures(draft: Draft, known: set[str]) -> list[Failure]:
    failures: list[Failure] = []
    seen: set[str] = set()
    for claim in draft.claims:
        if claim.id in seen:
            failures.append(
                Failure("untraced", f"claim id {claim.id} is used more than once.")
            )
        seen.add(claim.id)

    for name in dict.fromkeys(PLACEHOLDER.findall(draft.text)):
        if name not in known:
            failures.append(
                Failure(
                    "untraced",
                    f"text has placeholder {{{name}}}, but no claim has that id.",
                )
            )
    for claim_id in draft.answer_claims:
        if claim_id not in known:
            failures.append(
                Failure(
                    "untraced",
                    f"answer_claims lists {claim_id}, but no claim has that id.",
                )
            )

    rest = ALLOWED.sub(" ", PLACEHOLDER.sub(" ", draft.text))
    # isnumeric also catches superscript, circled and Roman numerals.
    leaks = [word for word in rest.split() if any(c.isnumeric() for c in word)]
    leaks += NUMBER_WORDS.findall(rest)
    if leaks:
        failures.append(
            Failure(
                "untraced", f"text has numbers no claim covers: {', '.join(leaks)}."
            )
        )
    return failures


def _claim_failures(claim: Claim, evidence: dict[str, Evidence]) -> list[Failure]:
    item = evidence.get(claim.source)
    if item is None:
        return [
            Failure(
                "untraced", f"{claim.id} cites {claim.source}, which was not shown."
            )
        ]

    failures: list[Failure] = []
    for field, kind in LABELS:
        given, expected = getattr(claim, field), getattr(item, field)
        if given != expected:
            failures.append(
                Failure(kind, f"{claim.id} gives {field} {given!r}, not {expected!r}.")
            )

    if claim.unit != item.unit:
        failures.append(
            Failure("wrong_scale", f"{claim.id} is in {claim.unit}, not {item.unit}.")
        )
    elif claim.scale not in _scales_for(item.unit):
        failures.append(
            Failure("wrong_scale", f"{claim.id} scale {claim.scale!r} does not apply.")
        )
    elif not _matches(_scaled(claim.value, claim.scale), item):
        failures.append(_value_failure(claim, item))
    return failures


def _value_failure(claim: Claim, item: Evidence) -> Failure:
    for scale in _scales_for(item.unit):
        if scale != claim.scale and _matches(_scaled(claim.value, scale), item):
            return Failure(
                "wrong_scale", f"{claim.id} is in {claim.scale}, not {scale}."
            )
    return Failure(
        "wrong_value", f"{claim.id} value {claim.value} {claim.scale} is off."
    )


def _scaled(value: Decimal, scale: str) -> Decimal:
    with localcontext() as ctx:
        ctx.Emax = MAX_EMAX
        ctx.Emin = MIN_EMIN
        ctx.prec = max(28, len(value.as_tuple().digits) + 8)
        return value * SCALES[scale]


def _matches(amount: Decimal, item: Evidence) -> bool:
    with localcontext() as ctx:
        ctx.Emax = MAX_EMAX
        ctx.Emin = MIN_EMIN
        ctx.prec = max(
            28,
            len(amount.as_tuple().digits) + 8,
            len(item.value.as_tuple().digits) + 8,
        )
        return abs(amount - item.value) <= item.tolerance


def _scales_for(unit: Unit) -> list[str]:
    return list(SCALES) if unit == "INR" else ["actual"]


def format_value(value: Decimal, unit: Unit, scale: str) -> str:
    if unit == "INR":
        word = "" if scale == "actual" else f" {scale}"
        return _rupees(value / SCALES[scale]).rstrip("0").rstrip(".") + word
    if unit == "INR_per_share":
        return f"{_rupees(value)} per share"
    if unit == "percent":
        return f"{_fixed(value)}%"
    return f"{_fixed(value)}x"


def _rounded(amount: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = max(28, amount.adjusted() + 4) if amount.is_finite() else 28
        return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _rupees(amount: Decimal) -> str:
    rounded = _rounded(amount)
    whole, _, cents = f"{abs(rounded):f}".partition(".")
    sign = "-" if rounded < 0 else ""
    return f"{sign}₹{_group_indian(whole)}.{cents}"


def _fixed(value: Decimal) -> str:
    return f"{_rounded(value):f}"


def _group_indian(whole: str) -> str:
    groups = [whole[-3:]]
    rest = whole[:-3]
    while rest:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    return ",".join(groups)
