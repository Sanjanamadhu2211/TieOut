# TieOut

TieOut answers questions about Indian listed companies using their NSE and BSE filings. Every figure in an answer is checked against the filing data before you see it. If a figure cannot be checked, the answer says so.

Live demo: TBD

## The problem

Language models get filing numbers wrong. They take a standalone figure for a consolidated one, quote last year's quarter as this year's, or get the crore and lakh scale wrong. A plain answer does not show where a number came from, so the reader has to trust it or look it up again.

TieOut takes the model out of the number path. The model picks facts and writes the sentence around them. The server fills in each figure from the stored filing data, and a checker confirms that each figure matches the fact it cites.

## How it works

```
 NSE/BSE filings: XBRL instance files, results and annual report PDFs
        |  ingest (python -m ingest.cli)
        v
 Postgres 16 + pgvector
   facts    one row per figure, normalised to rupees
   chunks   PDF text with page and bounding box, full-text and vector index
        |
        v
 agent loop (backend/agent/loop.py)            <-- question
   tools: get_facts, calculate, search_docs
   one JSON reply per step, at most 10 steps and 40,000 tokens
        |  draft: text with {c1} placeholders, plus claims
        v
 number checker (backend/checker/check.py)
   binding checks per claim, leak check on the text
   fail: one retry with the reasons; fail again: "could not verify"
        |  pass
        v
 server fills in the numbers and builds the answer segments
        |  SSE: step events, then one answer event
        v
 Next.js UI
   claim chips show the value, company, period, basis and formula
   a chip opens the PDF page with the figure highlighted
```

## The checker

The agent does not write numbers as free text. Its final reply is a draft with three parts: the text, a list of claims, and the ids of the claims that answer the question.

Each claim has an `id`, a `value`, a `unit`, a `scale`, the `metric`, `company`, `period`, `basis` and a `source`. The `source` is the id of a figure the agent was shown in this question. That is either a filing fact or the result of a `calculate` call. The text refers to claims as `{c1}`, and the server replaces each placeholder with the figure from the source, not the value the model wrote.

The checks run on each claim, one field at a time:

- The source must be a figure the agent was shown. Otherwise the failure is `untraced`.
- `company`, `metric`, `period` and `basis` must equal the fields of the source figure. Each mismatch has its own failure kind: `wrong_company`, `wrong_metric`, `wrong_period`, `wrong_basis`.
- `unit` must equal the source unit. A rupee figure with a scale that does not match is `wrong_scale`. The scale must also apply to the unit: rupee figures take crore, lakh, million or actual, and other units take actual only.
- The value, scaled to the claim's scale, must be within the source tolerance. A filed figure has a tolerance of half a unit in the last decimal place the filing reports. Calculated figures carry a tolerance from their inputs. A value that only matches at another scale is `wrong_scale`. Any other miss is `wrong_value`.

The draft is also checked as a whole:

- Each claim id is used once. Each placeholder and each id in `answer_claims` points to a claim. Each passage was returned by `search_docs`.
- The answer cites at least one claim or one passage.
- Leak check: remove the placeholders and the allowed date and period forms (`FY2026`, `Q1FY2026`, `9M`, `H1`, `2026-03-31`, `31 March 2026`, `March 2026`). Any digit left in the text, and any number word such as crore, lakh, million or percent, fails as `untraced`.

The outcome depends on the checks:

1. No failures: the verdict is `answered`, and the text is rendered.
2. Failures: the list of reasons goes back to the model, which gets one retry.
3. A second rejected draft, or the step or token limit: the verdict is `unverified`. The answer reads "I could not verify this figure." and lists up to five figures the agent was shown.
4. The model replies `not_found`: the verdict is `not_found`, with no numbers.

Each failure is stored in `answers.failure_types` with one of these kinds: `untraced`, `wrong_company`, `wrong_metric`, `wrong_period`, `wrong_basis`, `wrong_scale`, `wrong_value`.

The `calculate` tool supports `percent_change`, `difference`, `percent_of`, `ratio` and `sum`. It takes figure ids as inputs and records the formula. The formula is shown with the result, so derived numbers are as traceable as filed ones.

## API

```
GET  /healthz            -> {"status": "ok"}

POST /ask                body: {"question": "..."}, 1 to 500 characters, body at most 4 KB
                         -> text/event-stream with three event types:
                            event: step    {"tool": "get_facts" | "search_docs" | "calculate"}
                            event: answer  {"verdict", "segments", "passages"}
                            event: error   {"message"}

GET  /pdf?source=<path>  -> the PDF file, or 404 {"error": "not_found"}
```

`verdict` is `answered`, `not_found` or `unverified`. Each segment is either `{"type": "text", "text"}` or a claim with `id`, `display`, `company`, `metric`, `period`, `basis`, `formula` and `sources` (a list of `source`, `page` and `bbox`).

Errors that come before the stream starts use plain status codes: `413 too_large`, `422 invalid_question`, `429 rate_limited` (with `Retry-After`), and `503 not_configured` or `503 daily_limit`.

The frontend calls these through `/api/ask` and `/api/pdf`. In production, Caddy strips the `/api` prefix and sends those paths to the backend.

## Running it locally

You need Python 3.12 with uv, Bun 1.4.0 (the version CI uses), and Docker for Postgres.

Start Postgres. The dev Compose file sets the user `tieout`, password `tieout-dev`, database `tieout`, on port 5432:

```
docker compose -f infra/docker-compose.yml up -d db
```

Backend:

```
cd backend
uv sync --locked
export DATABASE_URL=postgresql+psycopg://tieout:tieout-dev@localhost:5432/tieout
uv run alembic upgrade head
uv run uvicorn api.main:app --reload --port 8000
```

Settings come from environment variables or `backend/.env`, which is ignored by git. `/ask` returns `503 not_configured` until all of these are set: `DATABASE_URL`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_INPUT_PRICE_PER_MILLION` and `LLM_OUTPUT_PRICE_PER_MILLION`. Two more are optional: `RATE_LIMIT_PER_MINUTE` (default 10) and `DAILY_SPEND_CAP` (default 1.0). `DATA_DIR` (default `data`) is where the PDFs are read from.

Load filings. Each company has a folder named by its symbol, holding `.xml` and `.pdf` files:

```
uv run python -m ingest.cli data --dry-run
uv run python -m ingest.cli data --companies TCS,INFY
```

Checks:

```
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest --ignore=tests/test_safety.py
uv run pytest tests/test_safety.py
```

The database tests read `TEST_DATABASE_URL`, which CI sets to the Postgres service.

Frontend:

```
cd frontend
bun install --frozen-lockfile
bun run dev
```

The app runs on http://localhost:3000 and sends `/api` requests to `BACKEND_URL`, which defaults to http://localhost:8000. Before a change is merged, run `bun run lint`, `bun run typecheck`, `bun run format:check` and `bun run build`. `bun run e2e` runs the Playwright smoke test against a running stack, with `PLAYWRIGHT_BASE_URL` set as in CI.

Compose:

- `infra/docker-compose.yml` starts Postgres, the backend and the frontend on localhost ports 5432, 8000 and 3000. It does not set any LLM variables, so `/ask` returns `not_configured`.
- To run the whole app without a real model, use the smoke stack. It adds a fake LLM and sample data:

  ```
  python3 infra/smoke/make_data.py
  docker compose -f infra/docker-compose.yml -f infra/docker-compose.smoke.yml up -d --build
  docker compose -f infra/docker-compose.yml -f infra/docker-compose.smoke.yml exec backend python -m ingest.cli /data
  ```

- `infra/docker-compose.prod.yml` adds Caddy for TLS and sets the production variables. It needs `POSTGRES_PASSWORD`, `FILINGS_DIR` and `SITE_ADDRESS`. It is not meant for local use.

## Running the benchmark

The benchmark is built from the facts in the database, so load the filings first. Then:

```
cd backend
uv run python -m evals.generate --out evals/data/indiafinqa.json --version bench-v1.0 --seed 0
uv run python -m evals.schema evals/data/indiafinqa.json
uv run python -m evals.run --system tieout --split test --benchmark evals/data/indiafinqa.json --out evals/results/tieout-test.json
uv run python -m evals.run --system baseline --split test --benchmark evals/data/indiafinqa.json --out evals/results/baseline-test.json
```

`evals.run` needs `DATABASE_URL` and the LLM settings. Pass `--offline` to reuse cached model replies from `.cache/llm`. An offline run fails on any question that has no cached reply. Each run writes a JSON file of answers and a markdown report next to it, with one row per question type and a table of checker failures.

`--seed` fixes the company split and the comparison pairs. Use the dev split while tuning, and report on the test split.

Metrics:

- **Numeric accuracy:** the answer values match the gold values within the question tolerance, which is relative (0.5% by default). Comparison answers may give the two values in either order.
- **Coverage:** the share of questions that got an answer.
- **Correct abstention:** the share of unanswerable questions where the system said "not found".
- **Recall@5:** the share of gold pages in the top five retrieved pages, for text questions.
- **p95 latency** and **mean cost** per question.

### Results

Baseline is plain RAG, which searches the PDFs and lets the model answer. TieOut is the agent with the checker.

| Question type | Questions | Baseline accuracy | TieOut accuracy | Baseline coverage | TieOut coverage |
|---|---|---|---|---|---|
| Lookup | TBD | TBD | TBD | TBD | TBD |
| Growth | TBD | TBD | TBD | TBD | TBD |
| Ratio | TBD | TBD | TBD | TBD | TBD |
| Comparison | TBD | TBD | TBD | TBD | TBD |
| Trend | TBD | TBD | TBD | TBD | TBD |
| Text | TBD | TBD | TBD | TBD | TBD |
| Unanswerable | TBD | TBD | TBD | TBD | TBD |
| Overall | TBD | TBD | TBD | TBD | TBD |

### Error breakdown

The baseline does not run the checker, so this table covers TieOut only.

| Checker failure | Count |
|---|---|
| untraced | TBD |
| wrong_value | TBD |
| wrong_scale | TBD |
| wrong_period | TBD |
| wrong_company | TBD |
| wrong_metric | TBD |
| wrong_basis | TBD |

## Limits

- The checker cannot catch a correct number placed in a sentence that names the wrong company. The claim has the right company, but the sentence around it does not.
- A PDF highlight can land on the same value in another row or column of the table. The highlight takes the first page where the printed figure appears.
- The rate limiter is in memory, so it works for one backend instance only.
- The daily spend cap can overshoot a little when several questions run at once.
- A number spelled out in words, with no unit word such as crore or lakh, is not caught by the leak check.
- Personal and educational use only. This is not investment advice.

## Status

- The benchmark has not been published, and no results run has been recorded yet.
- `eval.yml` only validates benchmark files on pull requests. The gate that compares a pull request against the last result is not built.
- The nightly run is on a schedule, but it only runs when the repository variable `NIGHTLY_ENABLED` is `true`.
- There is no release or deploy workflow in the repository yet, and no benchmark tags.

## Related work

VeriFin, NumTrace, Fin-RATE.
