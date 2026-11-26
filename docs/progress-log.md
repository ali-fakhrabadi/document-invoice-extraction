# Progress log

## 2026-11-26: plan and inspection

- Plan approved ([implementation-plan.md](implementation-plan.md)). Cloud providers (Claude,
  OpenAI) will be implemented and contract-tested but not run on the benchmark (reported as
  NOT RUN); no local vision model.
- Both lab hosts inspected read-only over SSH with strict host-key checking; nothing changed.
  `24.179` has about 6 GiB of free memory next to four other lab stacks; `24.176` serves the
  shared Ollama (`llama3.1` 8B) on the LAN.

## 2026-11-26: phase 1, foundation

- FastAPI service with the same core as the previous reference projects (settings from
  environment and secret files, structured errors, JSON logs with redaction, Argon2id, JWT access
  and rotating refresh tokens, PostgreSQL rate limits).
- Schema (Alembic `0001`): users, refresh tokens, documents, document pages, jobs, audit events,
  rate-limit buckets. Uniqueness that prevents duplicates is in constraints: one document per
  SHA-256, one queued or running job per document and kind.
- Intake: type by content (PDF, PNG, JPEG, TIFF), size limit while streaming, content-addressed
  storage written via temporary file and rename, job queued in the same transaction.
- Worker: PostgreSQL queue with leases, retries with capped exponential backoff and jitter,
  dead jobs, lost-worker handling, heartbeat for the container health check, graceful SIGTERM.
  Parsing in a spawned child process with `RLIMIT_AS`, `RLIMIT_CPU` and a wall-clock timeout.
- Compose stack (project `invoice-extraction`): PostgreSQL 17.11 with an owner role for
  migrations and a non-owner role for the app, one-shot migration, API, worker, nginx entry
  point; read-only root filesystems, no capabilities; the API has no outbound network, the
  worker reaches only the model host.
- Measured on lab host `24.179`:
  - `scripts/check.sh`: ruff and format clean, mypy `--strict` clean, **81 tests passed**,
    **90 %** coverage (the sandbox child's own lines run in another process and are not counted).
  - `docker compose up -d --wait`: 16.8 s with built images; image build from scratch 2 min 21 s.
  - Smoke test through the web entry point passed; the first document was preprocessed in
    1.7 s of worker time (child process start included), 3.1 s from upload to the client seeing
    `preprocessed` (0.5 s polling).
  - Memory after start: API 174 MiB, worker 60 MiB, PostgreSQL 54 MiB, web 9 MiB.
- CI workflow written (backend checks with a PostgreSQL service, secret scan, image build,
  Trivy, stack + smoke test); not run yet because the GitHub repository does not exist yet.
- Found while testing: `2 ** n` is typed as `Any` by mypy (backoff now uses `2.0 ** n`).

## 2026-11-26: phase 2, synthetic labelled dataset

- Generator (`evals/datasetgen`): fictional master data (4 buyer companies, 25 vendors in the
  vendor master, 4 vendors outside it, 45 purchase orders with goods receipts), document specs
  from one seed, HTML templates for 10 invoice layouts and 5 other document types, a reference
  implementation of 15 validation rule codes that labels the expected findings.
- Renderer: Chromium (Playwright image) prints each document; Pillow and pypdfium2 turn pages
  into scans, 1-bit faxes, phone photos or PNG exports with recorded parameters.
- Result: 200 documents, 208 pages, 16.8 MiB; 41 dev / 159 test; 65 must be reviewed; contact
  sheet in `assets/dataset/`, statistics in `docs/evaluation/dataset-stats.md`.
- Measured on lab host `24.179`: rendering all 200 files 43 s; re-rendering one document per
  channel gave byte-identical files; `build_dataset.py --check` passes on the server and on the
  workstation after copying.
- Tests: 214 generator tests pass, including one per document that checks every labelled value
  (numbers, dates and amounts in the locale's format, IDs, IBANs, line items) appears in the
  printed document. The checks found two template bugs before any label was used: the
  monospace layout printed wrapped descriptions after the figures, and the US layout dropped the
  customer's tax ID.
- Found while building: repeated catalogue items produced odd "batch 2" lines (items are now
  drawn without repetition, repeats on long invoices read "delivery 2"); receipts were measured
  against the viewport and got a long blank tail.

## 2026-11-26: phase 3, extraction pipeline

- Text reading: PDF text layer (pdfplumber words) or Tesseract 5 (`eng+deu`, `--psm 6`) on a
  300 dpi rendering, in the sandboxed child process; lines keep boxes and OCR confidence; page
  previews for review. Preprocessing tuned on the dev split with `evals/ocr_amounts.py`:
  cropping photos to the paper (it was the cause of receipt prices missing), deskew on the
  central part of the page, erasing thin table rules (bordered tables lost whole rows), and
  thresholds relative to the paper brightness (grey photo backgrounds). Photos and scans take
  different paths after one attempt to treat them alike made photos worse.
- Classification by phrases, schemas as JSON files (invoice, credit note, receipt, purchase
  order, insurance claim form), prompt with fenced document text, page chunking, providers
  (Ollama, Claude, OpenAI with contract tests against recorded request and response shapes, a
  regex baseline), normalisation and evidence per field. Migration `0002`; three worker jobs
  (`inspect`, `read_text`, `extract`); API endpoints for text, page images and extractions.
- Evaluation runner and scorer (`evals/run_extraction.py`, `evals/metrics.py`, tests);
  methodology in [evaluation-methodology.md](evaluation-methodology.md).

### Dev split, run 1 (llama3.1 8B on lab host 24.176, CPU)

41 documents, uploaded one at a time through the API on lab host 24.179.

| | |
|---|---|
| Classification | 41 / 41 |
| Fields correct | 484 / 528 (91.7 %) |
| Documents with every critical field correct | 26 / 40 |
| Line items (amount and description match) | 148 of 156 expected, 148 of 156 predicted: F1 0.949 |
| By channel (fields) | born-digital 93.4 %, fax 92.9 %, scan 90.2 %, PNG 90.0 %, photo 88.4 % |
| Upload to stored extraction | p50 100.8 s, p95 173.4 s |
| Model time per document | p50 91.3 s, p95 159.1 s; median 765 input and 357 output tokens |

Most frequent errors: the vendor's VAT ID (6 of 25 invoices: 4 times the customer's VAT ID,
on layouts with an address window or the vendor in the footer; twice an Irish check letter `I`
read as `1` by OCR), invoice and due dates (4 invoices: the model converted correctly printed
dates to ISO with a wrong year), card digits and shop addresses on receipt photos (OCR).
One document (`doc-069`) was uploaded in an interrupted earlier attempt, so its time is not a
processing time.

### Bugs found by the dev run, fixed with regression tests

1. **404 right after upload.** The database session was committed after the response had been
   sent (FastAPI's default for `yield` dependencies); a request 7 ms later reached the other API
   worker before the commit. Sessions now use `Depends(get_db, scope="function")`; a test checks
   every route.
2. **Upload failed after 33 documents.** The "one active job per document" insert used
   `ON CONFLICT ... WHERE status IN (...)` with bound parameters; once psycopg prepared the
   statement server-side (after five runs on a connection), PostgreSQL could not match it to
   the partial unique index. The predicate is now literal SQL; the regression test fails on the
   old code.
3. **Deleting a processed document returned 500.** The API tried to delete page images on a
   volume it mounts read-only (after the database delete had committed). The worker now sweeps
   page images of deleted documents.

### Changes after run 1 (dev findings)

- Dates are copied exactly as printed and parsed by the service with the document's day/month
  order, instead of being converted by the model.
- The prompt says who the vendor and the customer are on a page.
- VAT IDs and IBANs are fitted to their country format by mapping only OCR look-alikes (a
  letter where a digit belongs or the reverse); a test checks that none of the 346 labelled IDs,
  including the deliberately mistyped ones, is changed. Card numbers keep their last four
  digits; spaces around dashes in document numbers are removed.
