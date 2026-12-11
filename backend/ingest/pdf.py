from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import NamedTuple

import pymupdf
from fastembed import TextEmbedding

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
MAX_CHARS = 1500
HEADING_RATIO = 1.2
HEADING_MAX_CHARS = 120

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Chunk:
    page: int
    bbox: Box
    section: str | None
    text: str


class _Piece(NamedTuple):
    bbox: Box
    text: str


class _Block(NamedTuple):
    bbox: Box
    size: float
    lines: list[_Piece]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def chunk_pdf(path: Path) -> list[Chunk]:
    try:
        doc = pymupdf.open(path)
    except pymupdf.FileDataError as error:
        raise ValueError(f"{path} is not a readable PDF") from error
    with doc:
        if doc.needs_pass:
            raise ValueError(f"{path} is encrypted")
        pages = [_read_blocks(page) for page in doc.pages()]

    body = _body_size(pages)
    chunks: list[Chunk] = []
    section: str | None = None
    for number, blocks in enumerate(pages, start=1):
        run: list[_Block] = []
        for block in blocks:
            if _is_heading(block, body):
                chunks += _pack(number, run, section)
                run = []
                section = " ".join(block.text.split())
            run.append(block)
        chunks += _pack(number, run, section)
    return chunks


def embed(texts: list[str]) -> list[list[float]]:
    return [list(map(float, vector)) for vector in _model().embed(texts)]


@cache
def _model() -> TextEmbedding:
    return TextEmbedding(EMBEDDING_MODEL)


def _read_blocks(page: pymupdf.Page) -> list[_Block]:
    blocks: list[_Block] = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        lines = [
            _Piece(
                tuple(line["bbox"]),
                "".join(span["text"] for span in line["spans"]).strip(),
            )
            for line in block["lines"]
        ]
        lines = [line for line in lines if line.text]
        if not lines:
            continue
        sizes = [
            span["size"]
            for line in block["lines"]
            for span in line["spans"]
            if span["text"].strip()
        ]
        blocks.append(_Block(tuple(block["bbox"]), round(max(sizes), 1), lines))
    return blocks


def _body_size(pages: list[list[_Block]]) -> float:
    weight: Counter[float] = Counter()
    for blocks in pages:
        for block in blocks:
            weight[block.size] += len(block.text)
    return max(weight, key=weight.__getitem__, default=0.0)


def _is_heading(block: _Block, body: float) -> bool:
    return block.size >= body * HEADING_RATIO and len(block.text) <= HEADING_MAX_CHARS


def _pack(number: int, blocks: list[_Block], section: str | None) -> list[Chunk]:
    chunks: list[Chunk] = []
    group: list[_Piece] = []
    for block in blocks:
        for piece in _fit(block):
            if group and len("\n".join(p.text for p in [*group, piece])) > MAX_CHARS:
                chunks.append(_chunk(number, group, section))
                group = []
            group.append(piece)
    if group:
        chunks.append(_chunk(number, group, section))
    return chunks


def _fit(block: _Block) -> list[_Piece]:
    if len(block.text) <= MAX_CHARS:
        return [_Piece(block.bbox, block.text)]
    return [
        _Piece(line.bbox, line.text[start : start + MAX_CHARS])
        for line in block.lines
        for start in range(0, len(line.text), MAX_CHARS)
    ]


def _chunk(number: int, pieces: list[_Piece], section: str | None) -> Chunk:
    bbox = (
        min(piece.bbox[0] for piece in pieces),
        min(piece.bbox[1] for piece in pieces),
        max(piece.bbox[2] for piece in pieces),
        max(piece.bbox[3] for piece in pieces),
    )
    return Chunk(number, bbox, section, "\n".join(piece.text for piece in pieces))
