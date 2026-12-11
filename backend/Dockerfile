FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.8.2 /uv /usr/local/bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY agent ./agent
COPY alerts ./alerts
COPY api ./api
COPY checker ./checker
COPY db ./db
COPY ingest ./ingest
COPY llm ./llm
COPY retrieval ./retrieval
COPY alembic.ini ./
RUN uv sync --locked --no-dev

FROM python:3.13-slim

RUN useradd --create-home --uid 1000 app

WORKDIR /app

COPY --from=builder --chown=app:app /app /app
# The model reply cache lives in /app/.cache, and /app itself is owned by root.
RUN mkdir /app/.cache && chown app:app /app/.cache

ENV PATH="/app/.venv/bin:$PATH" FASTEMBED_CACHE_PATH="/home/app/.cache/fastembed"

USER app

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
