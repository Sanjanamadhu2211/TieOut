import random
import re
from dataclasses import dataclass
from typing import Literal

from checker.check import Draft, FailureKind

# Prose naming a wrong company is not caught by the checker yet (see the xfail in
# tests/test_safety.py), so it is kept as its own kind to measure that gap.
MutationKind = FailureKind | Literal["prose_company"]

COMPANIES = ("TCS", "WIPRO", "HCLTECH", "RELIANCE")
METRICS = ("profit_after_tax", "total_assets", "ebitda")


@dataclass(frozen=True)
class Mutant:
    kind: MutationKind
    draft: Draft


def make_mutants(draft: Draft, seed: int) -> list[Mutant]:
    """Wrong versions of the first claim of a correct draft, one per kind."""
    rng = random.Random(seed)
    claim = draft.claims[0]
    mutants = [
        Mutant(
            "wrong_value", _with_claim(draft, value=claim.value + rng.randint(1, 9))
        ),
        Mutant(
            "wrong_company",
            _with_claim(draft, company=rng.choice(_others(COMPANIES, claim.company))),
        ),
        Mutant(
            "wrong_metric",
            _with_claim(draft, metric=rng.choice(_others(METRICS, claim.metric))),
        ),
        Mutant(
            "wrong_period",
            _with_claim(draft, period=_shift_year(claim.period, rng.choice((-1, 1)))),
        ),
        Mutant("wrong_basis", _with_claim(draft, basis=_other_basis(claim.basis))),
        Mutant(
            "wrong_scale",
            _with_claim(draft, scale="crore" if claim.scale == "lakh" else "lakh"),
        ),
        Mutant(
            "untraced",
            draft.model_copy(
                update={"text": f"{draft.text} It was {rng.randint(2, 99)}."}
            ),
        ),
    ]
    if claim.company in draft.text:
        other = rng.choice(_others(COMPANIES, claim.company))
        text = draft.text.replace(claim.company, other, 1)
        mutants.append(Mutant("prose_company", draft.model_copy(update={"text": text})))
    return mutants


def _others(options: tuple[str, ...], current: str) -> tuple[str, ...]:
    return tuple(option for option in options if option != current)


def _shift_year(period: str, delta: int) -> str:
    return re.sub(
        r"\d{4}", lambda match: str(int(match.group()) + delta), period, count=1
    )


def _other_basis(basis: str) -> str:
    return "standalone" if basis == "consolidated" else "consolidated"


def _with_claim(draft: Draft, **changes: object) -> Draft:
    claim = draft.claims[0].model_copy(update=changes)
    return draft.model_copy(update={"claims": [claim, *draft.claims[1:]]})
