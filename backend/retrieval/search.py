from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from fastembed.rerank.cross_encoder import TextCrossEncoder
from sqlalchemy import Select, Text, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import Session

from api.config import settings
from db.models import Chunk, Company, Document
from ingest.pdf import embed
from retrieval.cross_encoder import OnnxCrossEncoder

Scorer = Callable[[str, list[str]], list[float]]

RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
FTS_CONFIG = "english"
CANDIDATES = 20
RRF_K = 60


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    company: str
    kind: str
    period: str
    source: str
    page: int
    bbox: list[float]
    section: str | None
    text: str
    score: float


def search(
    session: Session,
    query: str,
    *,
    company: str | None = None,
    period: str | None = None,
    section: str | None = None,
    limit: int = 5,
    rerank: bool = True,
) -> list[Passage]:
    if not query.strip():
        return []

    # Any word may match: requiring all of them finds nothing for a full question.
    all_words = cast(func.plainto_tsquery(FTS_CONFIG, query), Text)
    keyword_query = cast(func.replace(all_words, "&", "|"), TSQUERY)
    keyword = (
        _scoped(company, period, section)
        .where(Chunk.tsv.bool_op("@@")(keyword_query))
        .order_by(func.ts_rank(Chunk.tsv, keyword_query).desc())
        .limit(CANDIDATES)
    )
    semantic = (
        _scoped(company, period, section)
        .where(Chunk.embedding.is_not(None))
        .order_by(Chunk.embedding.cosine_distance(embed([query])[0]))
        .limit(CANDIDATES)
    )

    passages: dict[int, Passage] = {}
    rankings: list[list[int]] = []
    for statement in (keyword, semantic):
        found = [_passage(row) for row in session.execute(statement)]
        passages.update((passage.chunk_id, passage) for passage in found)
        rankings.append([passage.chunk_id for passage in found])

    candidates = [passages[chunk_id] for chunk_id in fuse(rankings)]
    if not rerank:
        return candidates[:limit]
    return rerank_candidates(query, candidates, _score, limit)


def rerank_candidates(
    query: str, candidates: list[Passage], scorer: Scorer, limit: int
) -> list[Passage]:
    if not candidates:
        return []
    scores = scorer(query, [passage.text for passage in candidates])
    scored = sorted(
        (
            replace(passage, score=score)
            for passage, score in zip(candidates, scores, strict=True)
        ),
        key=lambda passage: passage.score,
        reverse=True,
    )
    return scored[:limit]


def fuse(rankings: list[list[int]], k: int = RRF_K) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (k + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)


@cache
def _reranker() -> TextCrossEncoder:
    return TextCrossEncoder(RERANK_MODEL)


@cache
def _onnx_reranker(model_dir: str) -> OnnxCrossEncoder:
    return OnnxCrossEncoder(Path(model_dir))


def _score(query: str, texts: list[str]) -> list[float]:
    if settings.reranker_model is None:
        return [float(score) for score in _reranker().rerank(query, texts)]
    return _onnx_reranker(settings.reranker_model).score(query, texts)


def _scoped(
    company: str | None, period: str | None, section: str | None
) -> Select[*tuple[Any, ...]]:
    statement: Select[*tuple[Any, ...]] = (
        select(
            Chunk.id,
            Company.symbol,
            Document.kind,
            Document.period,
            Document.source_url,
            Chunk.page,
            Chunk.bbox,
            Chunk.section,
            Chunk.text,
        )
        .join(Document, Chunk.document_id == Document.id)
        .join(Company, Company.id == Document.company_id)
        .where(
            Document.revised.is_(False),
            Chunk.page.is_not(None),
            Chunk.bbox.is_not(None),
        )
    )
    if company is not None:
        statement = statement.where(Company.symbol == company)
    if period is not None:
        statement = statement.where(Document.period == period)
    if section is not None:
        statement = statement.where(Chunk.section == section)
    return statement


def _passage(row: Any) -> Passage:
    chunk_id, company, kind, period, source, page, bbox, section, text = row
    return Passage(
        chunk_id, company, kind, period, source, page, bbox, section, text, 0.0
    )
