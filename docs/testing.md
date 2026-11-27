# Tests

| Layer | Where | Runs in CI |
|---|---|---|
| Unit and integration (real PostgreSQL as the least-privilege role, in-process demo ERP) | `backend/tests`, `scripts/check.sh` | yes, with an 85 % coverage floor |
| Frontend (Vitest, Testing Library) | `frontend/src` | yes |
| Dataset generator, labels, rule contract, scoring, OCR quality | `evals/tests` | yes |
| Browser end to end (Playwright) | `e2e/`, `scripts/e2e.sh` | yes, against the Compose stack in fixture mode |
| API latency under load (k6) | `loadtest/api.js`, `scripts/loadtest.sh` | no: run on the lab host |
| Extraction quality with the real model | `evals/run_extraction.py`, [benchmark.md](benchmark.md) | no: hours on CPU |

## Browser end to end

`scripts/e2e.sh` starts a throwaway copy of the stack (its own Compose project, volumes and
port, removed afterwards) with the deterministic fixture extractor instead of the model, creates
the demo users, seeds the demo ERP and runs `e2e/test_browser.py` with Chromium. The tests
generate their own PDF invoices (a vendor from the dataset's vendor master), so every run
uploads new documents.

| Test | What a user does and what is checked |
|---|---|
| A clean invoice | upload; the document is accepted without review, delivered to the ERP and the webhook, shows `Exported`; selecting a field highlights it on the page image; the documents CSV from the Exports page contains the invoice |
| A changed IBAN | upload an invoice whose (valid) IBAN differs from the vendor master; it waits for review with that reason; the reviewer corrects the IBAN, adds a note and approves; the document is exported and the correction is listed |
| An unknown vendor | the document waits for review ("Unknown vendor"); rejecting without a note is refused with a message; with a note it is rejected and can no longer be approved |
| The same file twice | the second upload is reported as "already uploaded as" the first |
| A viewer | sees documents and values, read-only, with no upload control and no approve button |

Measured on lab host `24.179` (2026-11-27): 5 passed in 30.5 s.

## Load test

`scripts/loadtest.sh` starts another throwaway stack (fixture extractor, so the model does not
bound the test) and runs `loadtest/api.js` with k6 2.3.0 on the same host. Setup uploads 30
invoices and waits until they are extracted; then for 3 minutes, at the same time:

- **browse:** 20 reviewers, each opening the document list and the review queue (in parallel),
  then a document, its extraction, its page text and its deliveries, then pausing one second;
- **intake:** 45 new invoices per minute (below the per-user upload limit of 60).

Thresholds, set before the first run: no more than 1 % failed requests, p95 below 500 ms for
lists and reads and below 1500 ms for uploads. Measured on lab host `24.179` (10 cores, shared),
2026-11-27, between 02:06 and 02:37 UTC; another project ran short single containers (seconds
each) on the same host between 02:10 and 02:38, so runs 1 to 3 may include a little of that
load. Raw k6 summaries in [evaluation/loadtest/](evaluation/loadtest/):

| Run | API container | Requests/s | Failed | List p50 / p95 | Read p50 / p95 | Upload p50 / p95 | Thresholds |
|---|---|---|---|---|---|---|---|
| 1 | 1 CPU | 23.8 | 0 of 8855 | 592 / 1501 ms | 218 / 605 ms | 329 / 1240 ms | list and read missed |
| 2, after the queue fix | 1 CPU | 29.9 | 0 of 11224 | 308 / 607 ms | 219 / 482 ms | 169 / 623 ms | list missed |
| 3, same code | 2 CPUs (`API_CPUS=2`) | 42.1 | 0 of 15604 | 113 / 303 ms | 88 / 212 ms | 49 / 288 ms | all met |

What the runs showed:

- **The review queue loaded every document's whole extraction** (including the stored model
  answers), one query per document: 55 ms for one request on an idle stack, against about
  14 ms for the other endpoints. It now reads only the version, reasons and findings of the
  newest runs in one query; a test checks that the number of queries does not grow with the
  page (`test_the_queue_shows_the_newest_run_with_a_fixed_number_of_queries`).
- **The API is CPU-bound.** Sampled every 5 s during run 2, the API container ran at a median
  83 % of its one CPU (up to 105 %), PostgreSQL at 26 %, nginx at 3 %. With two CPUs (run 3)
  the API used up to 178 % and every threshold was met. The limit is now a setting
  (`API_CPUS`, default 1.0); the default stays at one CPU because the lab host is shared.
- The worker ran at one full core throughout (a single process; documents queue while it is
  busy), which does not slow the API down. With the real model, extraction time is bounded by
  the model, not by the worker ([benchmark.md](benchmark.md)).
