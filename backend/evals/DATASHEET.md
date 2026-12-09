# Datasheet: IndiaFinQA v1.0

Benchmark version: `bench-v1.0` (not yet tagged; see Versioning)

## Motivation

IndiaFinQA tests question answering over Indian listed companies' filings. Most open financial QA benchmarks use US SEC filings. Indian filings have their own traps: crore and lakh scales, standalone and consolidated figures, Indian financial year quarters (April to March), and revised filings. IndiaFinQA is meant to measure whether a system gets these right, and whether it says so when it cannot answer.

The benchmark was built for TieOut, a question answering system with a number checker. It is also usable for any other system that answers over the same filings.

## Composition

### Files

A benchmark is one JSON file, validated by `backend/evals/schema.py`. It holds:

- `version`: the version string given to the generator.
- `split`: the lists of company symbols in the `dev` and `test` splits.
- `questions`: a list of questions.

Each question has an `id`, a `type`, the question text, a `gold` answer, a `unit`, a `tolerance`, the `gold_facts` or `gold_pages` it was made from, the `companies` it is about, and its `split`.

### Question types

The schema defines seven types. Five are generated from filing facts by `backend/evals/generate.py`. Two are not generated.

| Type | Made by | What it asks | Gold |
|---|---|---|---|
| `lookup` | generated | One figure for one company, period and basis | One value, in rupees crore |
| `growth` | generated | Percent change from an earlier period | One percent value. Quarters get quarter-on-quarter and year-on-year. Other periods get year-on-year |
| `ratio` | generated | Profit before tax or profit after tax as a percent of revenue from operations | One percent value |
| `comparison` | generated | The same figure for two companies in the same period and basis | Two values, in rupees crore |
| `trend` | generated | One company's figure for 4 or 8 consecutive quarters, oldest first | 4 or 8 values, in rupees crore |
| `text` | hand-written, planned | A question answered from passage text such as risks, guidance or segment commentary | A text answer and the gold pages |
| `unanswerable` | hand-written, planned | Missing periods, wrong numbers in the question, or companies not covered | The marker `unanswerable` |

The generator covers these metrics. Flow metrics: revenue from operations, total income, total expenses, finance costs, profit before tax and profit after tax. Stock metrics: total assets, total equity and cash and cash equivalents. Margins use profit before tax and profit after tax over revenue from operations.

The `text` and `unanswerable` questions are not produced by the generator. As of this version they are not in the repository, so the counts for those types are `TBD`.

### Counts

- Total questions: `TBD`
- Per type: `TBD`
- Per split: `TBD`

The counts depend on which companies and periods were loaded into the database, so they cannot be known without running the generator on the database used for v1.0. The build plan set a target of about 400 questions. That is a target, not a measured count.

### Splits

Splits are by company, not by question. The generator sorts the companies that have facts, shuffles them with the seed (default 0), and puts 70% in `dev` and the rest in `test`. For 50 companies, that is 35 dev and 15 test, if all 50 have facts. Each question is in the split of its company. A comparison question has two companies, and both must be in the same split. Tuning should use the dev companies only.

The company list is the 50 NIFTY 50 constituents in `backend/ingest/companies.csv`. The split counts in v1.0 are `TBD`.

## Collection process

### Filings

The gold answers come from filings. The loader reads two kinds of file:

- XBRL instance files in the NSE Integrated Filing format. These give the facts: one value per metric, company, period and basis, with the unit and the decimals.
- PDFs of results and annual reports. These give the page and location of each figure, used for citations and text questions.

How the v1.0 filings were downloaded: `TBD`. The project's source notes say that NSE's terms of use prohibit automated data collection, and that BSE's terms are unverified. The collection method and its permission must be written here before this dataset is published.

The build plan targets the last eight quarters and the latest annual report for each company. The date range actually loaded for v1.0: `TBD`.

Revised filings are marked. When a company files a newer version of the same figures, the older facts are kept and marked revised. The generator skips revised facts and uses the latest filing for each key.

### Gold answers

Gold answers for generated questions are computed from the stored facts. They are not written by hand and not produced by a model.

- Rupee values are stored normalised to rupees. The gold value for a question in crore is the rupee value divided by 10,000,000.
- `growth` gold is `(new - base) / base * 100`, using the base and new facts. Facts with a base of zero or less are skipped.
- `ratio` gold is `value / revenue_from_operations * 100`. Facts with a revenue of zero or less are skipped.
- `comparison` and `trend` gold are the lists of the stored values, in the order the question asks.

Question text is a fixed template, one wording per type and metric. The generator does not paraphrase. Hand-checks of the wording: `TBD`.

### Tolerance

The default tolerance is 0.005. This is relative: a value matches if it is within 0.5% of the gold value. The evaluation code reads it that way, and the tolerance is stored in each question.

## Intended use

- Measuring question answering over Indian listed company filings: numeric accuracy, coverage, abstention on unanswerable questions, and retrieval recall for text questions.
- Comparing systems on the same split and the same benchmark version.
- Finding which types of error a system makes: wrong scale, wrong period, wrong company, wrong basis, or an untraced number.
- Development: use the `dev` split while tuning, and report on the `test` split.

Scores are only comparable within one benchmark version.

Not intended for: investment advice, price prediction, or any use that treats the answers as the company's official figures. The benchmark is not a source of financial data. Use the filings themselves.

## Limits and biases

- **Coverage of companies.** The benchmark covers NIFTY 50 companies only. These are large listed companies. Results for small and mid-cap companies may differ.
- **Coverage of periods.** Only the periods that were loaded are covered. Older periods and periods not in the filings used are absent.
- **Question form.** Generated questions use one template per type. Real users ask in many forms, so these questions test the system's handling of a fixed wording more than its handling of varied language.
- **Language.** Questions and passages are in English. Filings in other languages are not covered.
- **Scope of the gold.** Generated gold reflects only the facts in the database. If a figure is filed in a different XBRL tag than the metric map uses, it is absent. Tags the metric map does not know are not guessed.
- **Standalone and consolidated.** Both bases are included, and each question states its basis. A system that uses the wrong basis but the right number can still pass a question that does not check the basis.
- **Relative tolerance.** The 0.5% tolerance is generous for large figures and tight for small ones. A system can pass a value that is wrong by a small amount in the last digits.
- **Comparison order.** Comparison answers match in either order. A system is not penalised for listing the two companies in a different order from the question.
- **Mixed sources.** The XBRL facts and the PDFs come from the same filings, but a PDF figure can be printed differently (for example, rounded or in a different table) from the XBRL value.
- **Source licence.** The filings belong to the companies and are published by the exchanges. The licence and terms for redistributing them are `TBD`.

## License

`TBD`

The question text, gold answers and split files are the benchmark. The filings they are built from are not covered by this licence.

## Citation

`TBD`

## Versioning

- Benchmark versions are tagged `bench-vX.Y`, separate from app release tags (`vX.Y.Z`). The first tag for this dataset is `bench-v1.0`. No benchmark tags exist in the repository yet.
- Any change to questions, gold answers or the company split makes a new benchmark version.
- Each generated file records its `version`. Each evaluation report names the app version and the benchmark version.
- Scores are compared only within the same benchmark version.
- The generator is deterministic for a given database and seed (`--seed`, default 0). Regenerate from the same database to get the same file.
