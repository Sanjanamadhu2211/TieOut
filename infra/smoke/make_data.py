"""Build the smoke data folder from the INFY fixture filing.

Stdlib only. Copies the fixture XML into <out>/INFY and writes a results PDF
named for the latest revenue period end, printing that revenue in crore, so
the answer claim lands on a real page that can be highlighted.
"""

import argparse
import shutil
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "data" / "INFY"
DEFAULT_OUT = Path(__file__).resolve().parent / "data"


def latest_revenue(xml_path: Path) -> tuple[date, Decimal]:
    root = ElementTree.fromstring(xml_path.read_bytes())
    periods: dict[str, tuple[date | None, date]] = {}
    for element in root:
        if element.tag.rpartition("}")[2] != "context":
            continue
        if any(
            part.tag.rpartition("}")[2] in ("segment", "scenario")
            for part in element.iter()
        ):
            continue
        period = element.find("{*}period")
        if period is None:
            continue
        instant = period.findtext("{*}instant")
        if instant is not None:
            periods[element.get("id", "")] = (None, date.fromisoformat(instant.strip()))
        else:
            start = period.findtext("{*}startDate", "")
            end = period.findtext("{*}endDate", "")
            periods[element.get("id", "")] = (
                date.fromisoformat(start.strip()),
                date.fromisoformat(end.strip()),
            )

    best: tuple[date, Decimal] | None = None
    for element in root:
        if element.tag.rpartition("}")[2] != "RevenueFromOperations":
            continue
        span = periods.get(element.get("contextRef", ""))
        if span is None or span[0] is None:
            continue
        if best is None or span[1] > best[0]:
            best = (span[1], Decimal((element.text or "").strip()))
    if best is None:
        raise ValueError("no revenue_from_operations fact in fixture")
    return best


def indian_whole(whole: str) -> str:
    groups = [whole[-3:]]
    rest = whole[:-3]
    while rest:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    return ",".join(groups)


def in_crore(value: Decimal) -> str:
    crore = (value / Decimal(10_000_000)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    sign = "-" if crore < 0 else ""
    whole, _, cents = f"{abs(crore):f}".partition(".")
    return f"{sign}{indian_whole(whole)}.{cents}"


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_pdf(path: Path, line: str) -> None:
    content = (f"BT /F1 16 Tf 1 0 0 1 72 720 Tm ({escape(line)}) Tj ET\n").encode(
        "ascii"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    path.write_bytes(bytes(out))


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the smoke data directory.")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    xml_files = sorted(args.fixture.glob("*.xml"))
    if not xml_files:
        raise SystemExit(f"no fixture XML in {args.fixture}")
    period_end, value = latest_revenue(xml_files[0])

    folder = args.out / "INFY"
    folder.mkdir(parents=True, exist_ok=True)
    for xml_path in xml_files:
        shutil.copyfile(xml_path, folder / xml_path.name)
    write_pdf(
        folder / f"results-{period_end.isoformat()}.pdf",
        f"Infosys revenue from operations was {in_crore(value)} crore.",
    )
    print(f"wrote {folder} (period end {period_end.isoformat()})")


if __name__ == "__main__":
    main()
