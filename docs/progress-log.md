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

### Dev split, run 2 (after the changes)

Same 41 documents, deleted and uploaded again so the whole pipeline ran
(`run_extraction.py --fresh`). Results: [dev-run2-summary.json](evaluation/dev/dev-run2-summary.json).

| | Run 1 | Run 2 |
|---|---|---|
| Classification | 41 / 41 | 41 / 41 |
| Fields correct | 484 / 528 (91.7 %) | 492 / 528 (93.2 %) |
| Documents with every critical field correct | 26 / 40 | 28 / 40 |
| Line items F1 | 0.949 | 0.942 (one row fewer matched) |
| Upload to stored extraction, p50 / p95 | 100.8 s / 173.4 s | 98.8 s / 165.3 s |

Wrong years are gone. Vendor and customer are still swapped on 5 invoices with an address
window or the vendor only in the footer; the prompt rule did not fix that, so phase 4 checks it
(`vendor_is_own_company`). The OCR check (`evals/ocr_amounts.py --split dev`) finds 77 of the
78 labelled amounts in the OCR text of the 17 dev documents that need OCR.

## 2026-11-26: phase 4, validation and review

- Rules (`backend/app/validation`): the 15 codes of the dataset's rule contract, written
  independently of the generator, plus `vendor_is_own_company` and `buyer_is_own_company` for
  swapped parties. Checksums for UK, German and Irish VAT IDs and IBANs. Two-way and three-way
  PO matching, duplicate invoices across uploads, IBAN changes against the vendor master.
- `evals/tests/test_rules_contract.py`: on the printed values of all 200 labelled documents, the
  service's rules return exactly the labelled findings.
- Master data (vendors, purchase orders, goods receipts, own companies) through an admin API;
  the evaluation runner loads the dataset's master data (`--master`).
- Routing: automatic acceptance only with a supported type, all required fields, no finding and
  every critical value found on the page at or above the review threshold; the reasons are
  stored. Review queue, approve with corrections (stored per field; the rules run again on the
  corrected values) or reject with a note. Migration `0003`.
- Calibration on dev run 2 (`evals/calibrate.py`, [result](evaluation/dev/dev-run2-calibration.json)):

  | Threshold | To review | Accepted automatically | Accepted wrongly |
  |---|---|---|---|
  | 0.6 | 20 / 41 | 21 | 2 |
  | 0.8 | 22 / 41 | 19 | 2 |
  | **0.9** | **25 / 41** | **16** | **0** |
  | 0.95 | 30 / 41 | 11 | 0 |

  0.9 is the default (`EXTRACT_REVIEW_THRESHOLD`). Below it, the two wrong accepts were a
  purchase order with buyer and supplier swapped (now caught by `buyer_is_own_company`) and an
  invoice whose page has no VAT breakdown, where the model returned no tax lines and the
  seeded wrong VAT amount went unchecked (the tax total is now also checked against the
  country's rates when there is no breakdown). With these two checks, 0.6 to 0.85 still
  produce two wrong accepts on dev and 0.9 none.
- Live check after deployment, three dev documents with master data loaded: the seeded VAT
  error was found, the swapped purchase order was flagged, nothing was accepted wrongly.
- Tests: 185 backend tests (90 % coverage), 221 dataset and evaluation tests.
- Found while testing: the integration fixture did not empty the new tables, so master data
  of one test leaked into the next; deleting a processed document returned 500 (fixed in
  phase 3's last commit, see above).

## 2026-11-27: phase 5, exports, deliveries and the review screen

- Exports: the document JSON envelope (also the webhook body), documents and line-items CSV
  with spreadsheet formulas neutralised.
- Deliveries as jobs in the existing queue (retries, backoff, dead jobs): a webhook signed with
  HMAC-SHA256 (timestamped, idempotency key) and an ERP push through an adapter for the NetSuite
  REST record API: vendor bills and vendor credits upserted by external ID, so retries and
  later corrections update the same record; vendors, purchase orders and item receipts read
  back as master data (synced by the worker every 15 minutes). One delivery row per extraction
  version and target; a document that reached every target is `exported`. Migration `0004`.
- Demo ERP (`backend/erp_demo`): a separate service with its own storage and tokens, the subset
  of the NetSuite REST API the adapter uses, a webhook inbox that checks signatures, and fault
  injection. The adapter has not been run against a real NetSuite account.
- Review screen (React, TypeScript, Vite, the lead project's setup): document list with upload
  and live status, review queue with reasons, review page with the page image and the evidence
  of the selected field highlighted, findings, editable fields and line items, approve and
  reject, deliveries and corrections, JSON and CSV downloads.
- OCR page previews are now the cropped and deskewed page the OCR read (with the table rules
  kept), so highlighted evidence lines up with the image; field order follows the schema.
- Tests: 199 backend tests (90 % coverage), including deliveries end to end against the demo ERP
  in-process (ERP outage retried, vendor unknown to the ERP failing visibly, correction after
  export updating the same bill); 10 frontend tests (76 % statements); 221 dataset and
  evaluation tests.
- Live on lab host `24.179`: the demo ERP seeded with the dataset's 25 vendors, 38 purchase
  orders and 38 goods receipts and synced into the service. A clean dev invoice (`doc-083`) was
  extracted with every field correct, accepted automatically, delivered by webhook (signature
  valid) and created as vendor bill 9001 in the demo ERP. A dev invoice from a vendor outside the
  vendor master (`doc-043`) went to review for that reason, and for a misread VAT base the rules
  caught.
- Found while testing: the evaluation runner did not treat `exported` as finished and waited
  for its timeout (fixed); the remote SSH session drops long quiet commands (runs now go to the
  background on the host).

## 2026-11-27: phase 6, evaluation and hardening

- Added before the test split was run (so the definitions were fixed first): the number of
  requests and schema repairs per extraction, stage timings, rule detection per code, the state
  after review, injection canaries, and OCR quality against the clean text
  (`evals/ocr_quality.py`); see [evaluation-methodology.md](evaluation-methodology.md).
- **Test split, run 1** (159 documents, llama3.1 8B on CPU, 5 h 28 min): 1835 / 2016 fields
  correct (91.0 %), 158 / 159 classified, line-item F1 0.940, 105 documents to review, 8 of
  the 54 automatic accepts wrong, 5 / 5 injection canaries kept out, upload to stored
  extraction p50 98.8 s. Report and failure analysis: [benchmark.md](benchmark.md).
- **Fixed after run 1** (regression tests cite the run): tax IDs that kept their printed label
  (`EIN:`), our own company's name as the vendor, a single tax line read without its base.
  Because these changes follow test results, the test split was run again in full (run 2).
- **Test split, run 2** (same model answers as run 1, token counts equal on all 159 documents):
  1849 / 2016 fields correct (91.7 %), every critical field correct on 101 / 153 documents
  (93 in run 1), 54 / 54 documents that needed review sent to review, **1 false accept** of 48
  automatic accepts (8 of 54 in run 1). The fix for tax lines without a base caught `doc-063`
  but raised three new false alarms. Found: four originals were flagged as duplicates of run 1's
  copies of their later duplicates, because `--fresh` replaced documents one at a time; the
  runner now removes every earlier copy before the first upload (with a test). The first 14
  documents waited 2.5 to 6 times longer for the shared model server; from the 15th on, timings
  match run 1 (p50 98.7 s against 98.8 s).
- Browser end-to-end tests (Playwright, `e2e/`, `scripts/e2e.sh`): five user journeys on a
  throwaway stack with the fixture extractor; also in CI. 5 passed.
- Load test (k6, `loadtest/api.js`, [testing.md](testing.md)): 20 reviewers browsing while 45
  invoices a minute arrive, for 3 minutes. Run 1: no failed request, but list p95 1501 ms and
  read p95 605 ms against a 500 ms threshold. The review queue loaded each document's whole
  extraction in a query of its own; fixed (one query, only the shown columns, with a test).
  Run 2: list p95 607 ms, read 482 ms; the API container was at its one-CPU limit. Run 3 with
  two CPUs for the API (`API_CPUS=2`, now a setting): list p95 303 ms, read 212 ms, upload
  288 ms, 42 requests/s, every threshold met.
- Security review and threat model: [security.md](security.md). Found: ERP external IDs could
  merge two invoice numbers that differ only in punctuation (`INV/1` and `INV-1`), so one bill
  could overwrite another (fixed, hashed suffix); the demo ERP seed script was not executable
  in git, which would have failed CI's stack job (fixed).

## 2026-11-28: phase 7, documentation and presentation

- Screenshots of the deployed review screen after test run 2 ([screenshots.md](screenshots.md)).
  They showed the document and review-queue tables running off a phone screen; fixed (the
  less important columns hide below 600 px, the tables scroll in place) and redeployed.
- Branding in the portfolio series style, rendered from HTML templates with the numbers read
  from the run 2 summary (`assets/branding/source/render.py`): cover, social preview, catalog
  images, architecture diagram, video cards.
- New documents: [architecture.md](architecture.md), [limitations.md](limitations.md),
  [screenshots.md](screenshots.md); the README gained screenshots, the architecture and a
  documentation index.
- Found while taking the screenshots, documented and not changed (changing them would alter
  the measured behaviour after the test runs): a text value found across several lines is
  highlighted, and its OCR confidence taken, on the first line of the match rather than the
  line that holds it ([limitations.md](limitations.md#evidence-highlighting)).
- Walkthrough recording script (`e2e/record_demo.py`, `scripts/record-demo.sh`). The first
  recording stopped at the second scene: the shared model host had rebooted and its model
  server had not come back, so the demo invoice failed with "model endpoint unreachable".
  After the model server was started again the whole recording was re-run (the invoice was
  accepted automatically) and joined into a 78 s video
  ([video-recording-notes.md](demo/video-recording-notes.md)).

## 2026-11-28: phase 8, publishing

- Before the first push the whole history was scanned for secrets (gitleaks, as in CI). It
  found the access tokens of the load-test runs: k6's `--summary-export` writes `setup()`'s
  return value, which held the token. They had expired 15 minutes after they were issued on
  2026-11-27. Redacted in the three summaries, `scripts/loadtest.sh` now removes the token from
  every new summary, and `.gitleaksignore` lists the three findings in the history with the
  reason. Gitleaks over the full history then found nothing.
- Repository created on GitHub, CI green on the first push (backend, frontend, secret scan,
  containers), then made public with topics and the social preview image.
- Portfolio item published with the test-split numbers from run 2, the screenshots, the
  walkthrough video and a link to this repository.
