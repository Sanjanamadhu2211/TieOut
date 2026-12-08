from collections.abc import Callable
from pathlib import Path

import pymupdf
import pytest

from ingest import pdf
from ingest.pdf import MAX_CHARS, chunk_pdf


def _write(tmp_path: Path, build: Callable[[pymupdf.Document], None]) -> Path:
    doc = pymupdf.open()
    build(doc)
    path = tmp_path / "report.pdf"
    doc.save(path)
    doc.close()
    return path


def test_chunks_carry_page_numbers(tmp_path: Path) -> None:
    def build(doc: pymupdf.Document) -> None:
        for word in ("First", "Second"):
            page = doc.new_page()
            page.insert_text((72, 100), f"{word} page text", fontsize=10)

    chunks = chunk_pdf(_write(tmp_path, build))

    assert [(c.page, c.text) for c in chunks] == [
        (1, "First page text"),
        (2, "Second page text"),
    ]


def test_bbox_covers_the_text(tmp_path: Path) -> None:
    def build(doc: pymupdf.Document) -> None:
        doc.new_page().insert_text((72, 100), "Revenue from operations", fontsize=10)

    (chunk,) = chunk_pdf(_write(tmp_path, build))

    x0, y0, x1, y1 = chunk.bbox
    assert x0 <= 72 <= x1
    assert y0 < 100 < y1


def test_headings_set_the_section(tmp_path: Path) -> None:
    body = "Revenue grew steadily across all segments during the year. " * 2

    def build(doc: pymupdf.Document) -> None:
        page = doc.new_page()
        page.insert_text((72, 80), "Overview", fontsize=20)
        page.insert_textbox(pymupdf.Rect(72, 110, 540, 250), body, fontsize=10)
        page.insert_text((72, 300), "Financials", fontsize=20)
        page.insert_textbox(pymupdf.Rect(72, 330, 540, 470), body, fontsize=10)

    chunks = chunk_pdf(_write(tmp_path, build))

    sections = {c.text.split("\n")[0]: c.section for c in chunks}
    assert sections["Overview"] == "Overview"
    assert sections["Financials"] == "Financials"
    assert {c.section for c in chunks if "Revenue" in c.text} == {
        "Overview",
        "Financials",
    }


def test_text_before_any_heading_has_no_section(tmp_path: Path) -> None:
    def build(doc: pymupdf.Document) -> None:
        doc.new_page().insert_text((72, 100), "Plain opening line", fontsize=10)

    (chunk,) = chunk_pdf(_write(tmp_path, build))

    assert chunk.section is None


def test_long_block_is_split_and_stays_on_its_page(tmp_path: Path) -> None:
    text = " ".join(f"word{i}" for i in range(400))

    def build(doc: pymupdf.Document) -> None:
        doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 540, 780), text, fontsize=10)

    chunks = chunk_pdf(_write(tmp_path, build))

    assert len(chunks) > 1
    assert all(c.page == 1 for c in chunks)
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    assert "word0 " in chunks[0].text
    assert "word399" in chunks[-1].text


def test_empty_pages_produce_no_chunks(tmp_path: Path) -> None:
    def build(doc: pymupdf.Document) -> None:
        doc.new_page()
        doc.new_page().insert_text((72, 100), "Only text here", fontsize=10)
        doc.new_page()

    chunks = chunk_pdf(_write(tmp_path, build))

    assert [c.page for c in chunks] == [2]


def test_encrypted_pdf_is_rejected(tmp_path: Path) -> None:
    def build(doc: pymupdf.Document) -> None:
        doc.new_page().insert_text((72, 100), "Secret", fontsize=10)

    path = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    build(doc)
    doc.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,  # type: ignore[attr-defined]
        owner_pw="owner",
        user_pw="user",
    )
    doc.close()

    with pytest.raises(ValueError, match="encrypted"):
        chunk_pdf(path)


def test_broken_pdf_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf")

    with pytest.raises(ValueError, match="not a readable PDF"):
        chunk_pdf(path)


def test_embed_returns_one_vector_per_text(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeModel:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.5] * 384 for _ in texts]

    monkeypatch.setattr(pdf, "_model", FakeModel)

    vectors = pdf.embed(["revenue", "margin"])

    assert len(vectors) == 2
    assert all(len(vector) == 384 for vector in vectors)
