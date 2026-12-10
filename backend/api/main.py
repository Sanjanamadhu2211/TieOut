import hmac
import json
import logging
import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session

from agent import cache, loop, router
from agent.loop import Model, Result
from agent.tracing import setup_tracing
from alerts.job import ingest_and_alert
from api.config import Settings, settings
from api.locate import filed_facts, locate
from checker.check import PLACEHOLDER, format_value
from checker.evidence import Evidence
from db.models import Alert, Answer, Company, Document
from ingest.pdf import embed
from llm.client import LLMClient

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 4096
MAX_QUESTION_CHARS = 500
MAX_ALERTS = 100
WINDOW_SECONDS = 60.0

app = FastAPI(title="TieOut")
setup_tracing()


class Runner(Protocol):
    def __call__(
        self,
        session: Session,
        model: Model,
        question: str,
        on_step: Callable[[str], None] | None = None,
        max_steps: int = loop.MAX_STEPS,
    ) -> Result: ...


class AlertRunner(Protocol):
    def __call__(
        self, cfg: Settings, factory: Callable[[], Session]
    ) -> dict[str, int]: ...


class RateLimiter:
    # shortcut: counts live in one process, so each instance keeps its own limit. On
    # Vercel every warm instance counts separately, making the real limit weak. Move to
    # shared storage (e.g. Redis) before relying on it.
    def __init__(
        self,
        window_seconds: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window_seconds = window_seconds
        self.clock = clock
        self.hits: dict[str, deque[float]] = {}

    def retry_after(self, key: str, limit: int) -> float | None:
        now = self.clock()
        cutoff = now - self.window_seconds
        if len(self.hits) > 10_000:
            self._sweep(cutoff)
        bucket = self.hits.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if limit <= 0:
            return self.window_seconds
        if len(bucket) >= limit:
            return max(1.0, bucket[0] + self.window_seconds - now)
        bucket.append(now)
        return None

    def _sweep(self, cutoff: float) -> None:
        for key in list(self.hits):
            bucket = self.hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                del self.hits[key]


_rate_limiter = RateLimiter()
_engines: dict[str, Engine] = {}


def get_settings() -> Settings:
    return settings


def get_rate_limiter() -> RateLimiter:
    return _rate_limiter


def get_model(cfg: Annotated[Settings, Depends(get_settings)]) -> LLMClient:
    return LLMClient(cfg)


def get_runner() -> Runner:
    def run_agent(
        session: Session,
        model: Model,
        question: str,
        on_step: Callable[[str], None] | None = None,
        max_steps: int = loop.MAX_STEPS,
    ) -> Result:
        return loop.run(session, model, question, on_step=on_step, max_steps=max_steps)

    return run_agent


def get_session_factory(
    cfg: Annotated[Settings, Depends(get_settings)],
) -> Callable[[], Session] | None:
    if cfg.database_url is None:
        return None
    url = cfg.database_url
    engine = _engines.get(url)
    if engine is None:
        engine = create_engine(url)
        _engines[url] = engine
    return lambda: Session(engine)


def get_alert_runner() -> AlertRunner:
    def run_alerts(cfg: Settings, factory: Callable[[], Session]) -> dict[str, int]:
        return ingest_and_alert(
            factory,
            Path(cfg.data_dir),
            cfg.alert_jump_percent,
            cfg.alert_batch_size,
            datetime.now(UTC).date(),
        )

    return run_alerts


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/internal/ingest-and-alert")
def ingest_and_alert_job(
    request: Request,
    cfg: Annotated[Settings, Depends(get_settings)],
    factory: Annotated[Callable[[], Session] | None, Depends(get_session_factory)],
    run: Annotated[AlertRunner, Depends(get_alert_runner)],
) -> Any:
    if cfg.cron_secret is None or factory is None:
        return JSONResponse({"error": "not_configured"}, status_code=503)
    expected = f"Bearer {cfg.cron_secret.get_secret_value()}".encode()
    given = request.headers.get("authorization", "").encode()
    if not hmac.compare_digest(given, expected):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return run(cfg, factory)


@app.get("/alerts")
def list_alerts(
    factory: Annotated[Callable[[], Session] | None, Depends(get_session_factory)],
    company: str | None = None,
    limit: int = 20,
) -> Any:
    if factory is None:
        return JSONResponse({"error": "not_configured"}, status_code=503)
    statement = select(Alert, Company.symbol).join(
        Company, Company.id == Alert.company_id
    )
    if company is not None:
        statement = statement.where(Company.symbol == company)
    statement = statement.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(
        min(max(limit, 1), MAX_ALERTS)
    )
    session = factory()
    try:
        rows = session.execute(statement).all()
    finally:
        session.close()
    return {"alerts": [_alert_row(alert, symbol) for alert, symbol in rows]}


@app.post("/ask")
async def ask(
    request: Request,
    cfg: Annotated[Settings, Depends(get_settings)],
    factory: Annotated[Callable[[], Session] | None, Depends(get_session_factory)],
    model: Annotated[Model, Depends(get_model)],
    runner: Annotated[Runner, Depends(get_runner)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Any:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return JSONResponse({"error": "too_large"}, status_code=413)
    question = _question(body)
    if question is None:
        return JSONResponse({"error": "invalid_question"}, status_code=422)

    client = request.client.host if request.client is not None else "unknown"
    retry = limiter.retry_after(client, cfg.rate_limit_per_minute)
    if retry is not None:
        return JSONResponse(
            {"error": "rate_limited"},
            status_code=429,
            headers={"Retry-After": str(math.ceil(retry))},
        )

    if factory is None or not _configured(cfg):
        return JSONResponse({"error": "not_configured"}, status_code=503)

    session = factory()
    try:
        spent = _today_spend(session)
        asked = _today_questions(session)
    finally:
        session.close()
    if spent >= cfg.daily_spend_cap or asked >= cfg.daily_question_cap:
        return JSONResponse({"error": "daily_limit"}, status_code=503)

    events: queue.Queue[tuple[str, Any] | None] = queue.Queue()
    data_dir = Path(cfg.data_dir)

    def work() -> None:
        own: Session | None = None
        try:
            started = time.perf_counter()
            own = factory()
            route: str | None = None
            steps = loop.MAX_STEPS
            if cfg.router_enabled:
                route, steps = router.route(question)
            vector = _embed(question) if cfg.semantic_cache_enabled else None
            cached = _lookup(own, vector, cfg.semantic_cache_threshold)
            if cached is not None:
                payload = cached.payload
                try:
                    cache.replay(
                        own,
                        question,
                        cached,
                        route,
                        (time.perf_counter() - started) * 1000,
                    )
                except Exception:
                    logger.exception("failed to record cache hit")
                events.put(("answer", payload))
                return
            result = runner(
                own,
                model,
                question,
                on_step=lambda tool: events.put(("step", tool)),
                max_steps=steps,
            )
            answer: Answer | None = None
            try:
                answer = loop.record(own, question, result, route)
            except Exception:
                logger.exception("failed to record answer")
            try:
                payload = _answer_payload(result, own, data_dir)
            except Exception:
                logger.exception("failed to build answer")
                payload = _answer_payload(result, None, data_dir)
            if answer is not None and vector is not None:
                _keep(own, answer, vector, payload)
            events.put(("answer", payload))
        except Exception:
            logger.exception("ask failed")
            events.put(("error", None))
        finally:
            if own is not None:
                own.close()
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream() -> Iterator[str]:
        while True:
            item = events.get()
            if item is None:
                return
            kind, data = item
            if kind == "step":
                yield _frame("step", {"tool": data})
            elif kind == "answer":
                yield _frame("answer", data)
            else:
                yield _frame("error", {"message": "Something went wrong."})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/pdf")
def pdf(
    request: Request,
    cfg: Annotated[Settings, Depends(get_settings)],
    factory: Annotated[Callable[[], Session] | None, Depends(get_session_factory)],
) -> Any:
    source = request.query_params.get("source", "")
    path = _pdf_path(cfg, factory, source)
    if path is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return FileResponse(path, media_type="application/pdf")


def _embed(question: str) -> list[float] | None:
    try:
        return embed([question])[0]
    except Exception:
        logger.exception("could not embed the question")
        return None


def _lookup(
    session: Session, vector: list[float] | None, threshold: float
) -> Answer | None:
    if vector is None:
        return None
    try:
        return cache.find(session, vector, threshold)
    except Exception:
        session.rollback()
        logger.exception("semantic cache lookup failed")
        return None


def _keep(
    session: Session, answer: Answer, vector: list[float], payload: dict[str, Any]
) -> None:
    try:
        cache.store(session, answer, vector, payload)
    except Exception:
        session.rollback()
        logger.exception("failed to cache answer")


def _configured(cfg: Settings) -> bool:
    return (
        cfg.database_url is not None
        and cfg.llm_base_url is not None
        and cfg.llm_api_key is not None
        and cfg.llm_model is not None
        and cfg.llm_input_price_per_million is not None
        and cfg.llm_output_price_per_million is not None
    )


def _question(body: bytes) -> str | None:
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"question"}:
        return None
    value = data["question"]
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not 1 <= len(text) <= MAX_QUESTION_CHARS:
        return None
    return text


def _today_start() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _today_spend(session: Session) -> float:
    statement = (
        select(func.coalesce(func.sum(Answer.cost), 0.0))
        .where(Answer.created_at >= _today_start())
        .select_from(Answer)
    )
    return float(session.scalar(statement) or 0.0)


def _today_questions(session: Session) -> int:
    statement = select(func.count()).where(Answer.created_at >= _today_start())
    return int(session.scalar(statement.select_from(Answer)) or 0)


def _answer_payload(
    result: Result, session: Session | None, data_dir: Path
) -> dict[str, Any]:
    passages = [
        {
            "source": passage.source,
            "page": passage.page,
            "bbox": list(passage.bbox),
            "text": passage.text,
        }
        for passage in result.cited
    ]
    if result.verdict != "answered" or result.draft is None:
        return {
            "verdict": result.verdict,
            "segments": [{"type": "text", "text": result.text}],
            "passages": passages,
        }
    claims = {claim.id: claim for claim in result.draft.claims}
    segments: list[dict[str, Any]] = []
    pos = 0
    for match in PLACEHOLDER.finditer(result.draft.text):
        if match.start() > pos:
            segments.append(
                {"type": "text", "text": result.draft.text[pos : match.start()]}
            )
        claim = claims.get(match.group(1))
        item = result.evidence.get(claim.source) if claim is not None else None
        if claim is None or item is None:
            segments.append({"type": "text", "text": match.group(0)})
        else:
            segments.append(
                {
                    "type": "claim",
                    "id": claim.id,
                    "display": format_value(item.value, item.unit, claim.scale),
                    "company": claim.company,
                    "metric": claim.metric,
                    "period": claim.period,
                    "basis": claim.basis,
                    "formula": item.formula,
                    "sources": _sources(item, result.evidence, session, data_dir),
                }
            )
        pos = match.end()
    if pos < len(result.draft.text):
        segments.append({"type": "text", "text": result.draft.text[pos:]})
    return {"verdict": result.verdict, "segments": segments, "passages": passages}


def _sources(
    item: Evidence,
    evidence: dict[str, Evidence],
    session: Session | None,
    data_dir: Path,
) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = [
        {"source": source, "page": None, "bbox": None} for source in item.documents
    ]
    if session is None:
        return sources
    for fact in filed_facts(item, evidence):
        try:
            found = locate(session, data_dir, fact)
        except Exception:
            logger.exception("failed to locate figure")
            found = None
        if found is not None and found not in sources:
            sources.append(found)
    return sources


def _pdf_path(
    cfg: Settings, factory: Callable[[], Session] | None, source: str
) -> Path | None:
    if not source or not source.lower().endswith(".pdf") or factory is None:
        return None
    session = factory()
    try:
        document = session.scalar(select(Document).where(Document.source_url == source))
    finally:
        session.close()
    if document is None:
        return None
    root = Path(cfg.data_dir).resolve()
    path = (root / source).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path


def _alert_row(alert: Alert, company: str) -> dict[str, Any]:
    return {
        "id": alert.id,
        "company": company,
        "kind": alert.kind,
        "metric": alert.metric,
        "period": alert.period,
        "created_at": alert.created_at.isoformat(),
        "payload": alert.payload,
    }


def _frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
