import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from checker.evidence import Evidence
from db.models import Document, Fact
from ingest.normalize import SCALES

PDF_KINDS = ("results", "annual-report")
CENT = Decimal("0.01")
WHOLE = Decimal("1")


def locate(session: Session, data_dir: Path, item: Evidence) -> dict[str, Any] | None:
    if not item.id.startswith("f") or not item.id[1:].isdigit():
        return None
    fact = session.get(Fact, int(item.id[1:]))
    if fact is None:
        return None
    candidates = amounts(item.value, item.unit)
    if not candidates:
        return None
    root = data_dir.resolve()
    documents = session.scalars(
        select(Document).where(
            Document.company_id == fact.company_id,
            Document.period == fact.period_end.isoformat(),
        )
    ).all()
    for document in documents:
        if document.kind not in PDF_KINDS or document.revised:
            continue
        if not document.source_url.lower().endswith(".pdf"):
            continue
        path = (root / document.source_url).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        found = _find(path, candidates)
        if found is not None:
            page, bbox = found
            return {"source": document.source_url, "page": page, "bbox": bbox}
    return None


def filed_facts(item: Evidence, evidence: dict[str, Evidence]) -> list[Evidence]:
    found: list[Evidence] = []
    seen: set[str] = set()

    def visit(current: Evidence) -> None:
        if current.id in seen:
            return
        seen.add(current.id)
        if current.id.startswith("f") and current.id[1:].isdigit():
            found.append(current)
            return
        if current.formula:
            for name in re.findall(r"[fk]\d+", current.formula):
                step = evidence.get(name)
                if step is not None:
                    visit(step)

    visit(item)
    return found


def amounts(value: Decimal, unit: str) -> list[str]:
    scales = (
        [SCALES["crore"], SCALES["lakh"], SCALES["million"]]
        if unit == "INR"
        else [SCALES["actual"]]
    )
    found: list[str] = []
    for scale in scales:
        with localcontext() as ctx:
            ctx.prec = max(28, value.adjusted() + 8) if value.is_finite() else 28
            scaled = value / scale
        if unit != "INR" and len(str(abs(int(scaled)))) < 4:
            continue
        for cents in (True, False):
            rounded = _rounded(scaled, CENT if cents else WHOLE)
            whole, _, fraction = f"{abs(rounded):f}".partition(".")
            for grouped in (_indian(whole), _western(whole)):
                text = grouped + (f".{fraction}" if cents else "")
                # Short printed numbers match unrelated figures.
                if sum(char.isdigit() for char in text) < 4:
                    continue
                if rounded < 0:
                    found.append(f"-{text}")
                    found.append(f"({text})")
                else:
                    found.append(text)
    return list(dict.fromkeys(found))


def _find(path: Path, candidates: list[str]) -> tuple[int, list[float]] | None:
    try:
        doc = pymupdf.open(path)
    except Exception:
        return None
    with doc:
        if doc.needs_pass:
            return None
        for candidate in candidates:
            for number, page in enumerate(doc.pages(), start=1):
                rects = page.search_for(candidate)
                if rects:
                    rect = rects[0]
                    return number, [
                        float(rect.x0),
                        float(rect.y0),
                        float(rect.x1),
                        float(rect.y1),
                    ]
    return None


def _rounded(amount: Decimal, quantum: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = max(28, amount.adjusted() + 4) if amount.is_finite() else 28
        return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def _western(whole: str) -> str:
    groups: list[str] = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return ",".join(groups)


def _indian(whole: str) -> str:
    groups = [whole[-3:]]
    rest = whole[:-3]
    while rest:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    return ",".join(groups)
