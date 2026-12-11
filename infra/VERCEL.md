# Deploying TieOut on Vercel

One Vercel project runs two services from `vercel.json` at the repo root:

- `frontend` (Next.js, root `frontend/`) serves `/`.
- `backend` (FastAPI, root `backend/`, entrypoint `api.main:app`) serves `/api/*`.
  The `/api` prefix is stripped by a service rewrite, so `/api/ask` reaches the app as `/ask`.

Services is in Beta on all plans. Both services ship in one deployment.

## 1. Create the project

1. Import the Git repository in the Vercel dashboard and keep the root directory at the repo root.
2. Leave the framework and build settings on auto. Vercel reads `vercel.json`.
3. Do not deploy yet. The database and variables come first.

## 2. Link the Neon database

1. In the project, open Storage (or Marketplace) and add **Neon** (Vercel-managed integration).
2. Connect it to Production and Preview.
3. The integration sets `DATABASE_URL` (pooled) and `DATABASE_URL_UNPOOLED` (direct).
   The app accepts `postgres://` and `postgresql://` and rewrites them to `postgresql+psycopg://`.
4. The migration sets up pgvector with `CREATE EXTENSION vector`, so the Neon project must allow it.

## 3. Environment variables

Set these in Project Settings, Environment Variables. Names come from `backend/api/config.py`.

| Variable | Required | Notes |
| --- | --- | --- |
| `DATABASE_URL` | yes | Injected by Neon. Do not copy it by hand. |
| `LLM_BASE_URL` | yes | OpenAI-compatible base URL. For OpenRouter: `https://openrouter.ai/api/v1`. |
| `LLM_API_KEY` | yes | Mark as Sensitive. |
| `LLM_MODEL` | yes | Model name at that endpoint. |
| `LLM_FALLBACK_MODEL` | no | Tried when the main model fails, for example a free model that went away. |
| `LLM_INPUT_PRICE_PER_MILLION` | yes | USD per million input tokens, used for the spend cap. Set `0` for a `:free` model. |
| `LLM_OUTPUT_PRICE_PER_MILLION` | yes | USD per million output tokens. |
| `DAILY_SPEND_CAP` | no | Default `1.0` USD per UTC day. |
| `DAILY_QUESTION_CAP` | no | Default `200` questions per UTC day. Free models cost nothing, so this is the cap that matters. |
| `CRON_SECRET` | yes for alerts | Bearer secret for the daily `/api/internal/ingest-and-alert` cron. Without it the endpoint returns 503. |
| `RATE_LIMIT_PER_MINUTE` | no | Default `10`. Per instance only, so weak on Vercel. |
| `LLM_CACHE_DIR` | yes on Vercel | Set to `/tmp/llm-cache`. The function filesystem is read-only except `/tmp`. |
| `FASTEMBED_CACHE_PATH` | yes on Vercel | Set to `/tmp/fastembed`. Models download at first use. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | Tracing, off when unset. |
| `OTEL_EXPORTER_OTLP_HEADERS` | no | Tracing headers. |

Do not set `BACKEND_URL`. The `frontend` service gets it from the service binding in `vercel.json`.

## 4. Run migrations against Neon

Run from a terminal, with the direct connection string from the Neon dashboard (or `DATABASE_URL_UNPOOLED` from `vercel env pull`):

```bash
cd backend
DATABASE_URL='postgresql://<user>:<password>@<host>/<db>?sslmode=require' uv run alembic upgrade head
```

Run this before the first deploy and before any deploy that adds a migration. Migrations are not run by the build.

## 5. Ingest filings into Neon

The PDFs and XBRL files are not in the repo (`/data/` is ignored) and are not bundled into the functions. Ingest runs on your machine against Neon:

```bash
cd backend
DATABASE_URL='postgresql://<user>:<password>@<host>/<db>?sslmode=require' uv run python -m ingest.cli ../data
```

Add `--companies TCS,INFY` to load a subset, or `--dry-run` to check files without writing.
The first run downloads the embedding models to `FASTEMBED_CACHE_PATH` on your machine.

## 6. Streaming `/ask` duration

`vercel.json` sets `maxDuration: 300` on `api/main.py` for the backend service.
300 seconds is the default and maximum on Hobby.
On Pro or Enterprise you can raise it to 800 seconds in `vercel.json`.
Durations above 800 seconds are a Pro/Enterprise beta and must be set per function, not as a project default.

## 7. Deploy and roll back

- Push to the production branch to deploy, or run `vercel deploy --prod` from the repo root.
- To roll back, open the project overview, choose **Instant Rollback** on the Production Deployment tile, pick the deployment, and confirm.
  Domains point back to it at once. Hobby can roll back only to the previous deployment.
- To undo a rollback, promote the newer deployment with `vercel promote <url>` or the **Manage** button on the production tile.
- Only one rollback or promotion can run per project at a time.

## 8. Check it works

- `https://<domain>/api/healthz` returns `{"status":"ok"}`.
- Ask a question on `/`. Answers stream in. Source PDFs return 404 from `/api/pdf` until PDFs are bundled or moved to storage (see `infra/VERCEL.md` section 9).
- Backend logs: Dashboard, Deployments, then the Functions tab.

## 9. Known gaps

- `/api/pdf` and the page-location step in `/ask` need the PDF files at `DATA_DIR`. They are not on Vercel, so source PDFs and page highlights do not work there. Answers and figure checks still work.
- The rate limit is per instance. It is not a real global limit on Vercel.
- The Next.js route handlers in `frontend/app/api/` are not used on Vercel, because the top-level rewrite sends `/api/*` to the backend.
