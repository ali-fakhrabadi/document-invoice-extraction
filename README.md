# Invoice and Document Data Extraction

Turn PDF and scanned invoices, receipts and other business documents into validated, structured
JSON with an LLM: upload, OCR for scans, schema-validated extraction, accounting checks (totals,
VAT, dates, duplicates, PO match), human review for low-confidence fields, and export or ERP push.
Independent reference project; synthetic data only.

![Upload, OCR and LLM extraction, checks, automatic acceptance and the review queue, recorded from the running system](assets/demo/10-document-invoice-extraction-demo.gif)

*18 s excerpt at 1.5x speed. Full walkthrough: [video (78 s)](assets/demo/10-document-invoice-extraction-demo.mp4).*

> **Status: complete reference project.** Built, tested and measured on a two-host lab
> deployment; the benchmark on the test split ran twice (before and after the fixes its first
> run led to). How it was built: [the implementation plan](docs/implementation-plan.md) and
> [the progress log](docs/progress-log.md). What it does not do: [docs/limitations.md](docs/limitations.md).

## What it does

- **Upload** (`POST /api/v1/documents`): PDF, PNG, JPEG or TIFF up to 20 MiB. The type is detected
  from the file's content, never from its name or Content-Type. Files are stored under their
  SHA-256; the same bytes uploaded twice give the same document (HTTP 200, `duplicate: true`).
- **Job queue in PostgreSQL** (`FOR UPDATE SKIP LOCKED`): several workers never take the same job;
  a job whose worker died is taken again after its lease expires; transient failures are retried
  with capped exponential backoff; permanent failures (broken or encrypted PDF, too many pages,
  pixel limit) stop at once.
- **Sandboxed parsing:** each document is opened in a fresh child process with a memory limit,
  a CPU-time limit and a wall-clock timeout, so a hostile or broken file can only take down that
  child. Preprocessing records page count, page sizes and whether each page has a text layer or
  needs OCR.
- **Accounts and roles:** `viewer` reads, `reviewer` uploads (and later reviews), `admin` also
  reprocesses and deletes. Argon2id passwords, 15-minute JWT access tokens, rotating refresh tokens
  with reuse detection, an audit trail of every change.
- **Downloads** of originals are always attachments with a sandboxing CSP.
- **Text and OCR:** the PDF text layer where there is one; Tesseract elsewhere, after cropping
  photos to the paper, removing skew and erasing table rules. Lines keep their boxes and OCR
  confidence.
- **Extraction:** the document type is classified, then a model fills the type's schema (JSON
  files: invoice, credit note, receipt, purchase order, insurance claim form). Providers behind
  one interface: Ollama (local, default), Claude (Anthropic API), OpenAI, and a regex baseline.
  Answers are normalised (dates, amounts in any printed form, VAT IDs, IBANs) and every value is
  looked up on the page: evidence and a provisional confidence per field.
  Details: [docs/extraction-pipeline.md](docs/extraction-pipeline.md).
- **Validation and review:** accounting rules (line sums, totals, VAT per rate), VAT ID and IBAN
  checksums, unknown vendors, changed bank details, duplicate invoices, two- and three-way PO
  matching, swapped parties. A document is accepted automatically only when no rule fires and
  every critical value was found on the page with enough confidence; everything else goes to a
  review queue, where a person approves with corrections (stored per field) or rejects.
  Details: [docs/validation-and-review.md](docs/validation-and-review.md).
- **Review screen** (React): document list with upload, review queue with reasons, and a
  review page that highlights each value on the page image next to the fields, the rule
  findings, editable values and line items, approve and reject.
- **Exports and deliveries:** JSON and CSV downloads (formula-safe), a webhook signed with
  HMAC-SHA256, and a push to the ERP through an adapter for the NetSuite REST record API
  (vendor bills and credits upserted by external ID, vendor master and purchase orders read
  back). A bundled demo ERP stands in for NetSuite. Details:
  [docs/exports-and-integrations.md](docs/exports-and-integrations.md).

## Evaluation dataset

200 synthetic business documents with field-level ground truth: invoices in 10 layouts,
receipts, purchase orders, credit notes, insurance claim forms and non-invoice documents, in
four locales, as born-digital PDFs, scans, faxes, phone photos and images, with seeded
accounting problems, duplicates and prompt injections. Details: [evals/README.md](evals/README.md).

![Dataset contact sheet](assets/dataset/contact-sheet.png)

## Results

Test split, 159 synthetic documents (five capture channels), `llama3.1:8b` on CPU through
Ollama, after the fixes from the first run ([docs/benchmark.md](docs/benchmark.md), raw
results in [docs/evaluation/test/](docs/evaluation/test/)):

| | Run 1 | Run 2 (after fixes) |
|---|---|---|
| Fields correct | 1835 / 2016 (91.0 %) | 1849 / 2016 (91.7 %) |
| Documents with every critical field correct | 93 / 153 | 101 / 153 |
| Documents that needed review and got it | 53 / 54 | 54 / 54 |
| False accepts (accepted with a wrong critical field or a missed problem) | 8 of 54 | 1 of 48 |
| Seeded accounting problems detected | 43 / 52 | 44 / 52 |
| Planted prompt injections ignored | 5 / 5 | 5 / 5 |
| Upload to stored extraction, p50 | 98.8 s | 98.7 s (without 14 documents slowed by the shared model server) |

Claude and OpenAI providers are implemented and contract-tested but NOT RUN on the benchmark.

## Screenshots

| | |
|---|---|
| ![Review: swapped parties flagged](assets/screenshots/05-swapped-parties-flagged.png) | ![Receipt photo read by OCR](assets/screenshots/07-receipt-photo-ocr.png) |
| The model took our own company as the vendor; a check sent the invoice to review, with the evidence on the page | A phone photo of a receipt, cropped and deskewed, with a confidence per field |
| ![Planted instruction ignored](assets/screenshots/09-planted-instruction-ignored.png) | ![Review queue](assets/screenshots/03-review-queue.png) |
| A planted instruction in the small print was ignored; the document was exported to the webhook and the ERP | The review queue with the reason for every document |

All screenshots and what each one shows: [docs/screenshots.md](docs/screenshots.md).

**Walkthrough video** (78 s, no sound): [10-document-invoice-extraction-demo.mp4](assets/demo/10-document-invoice-extraction-demo.mp4):
upload, automatic acceptance, a correction in review, a receipt photo, a planted instruction
and the exports, recorded from the running system
([how it was made](docs/demo/video-recording-notes.md)).

## Architecture

![Architecture](assets/branding/invoice-extraction-architecture.png)

FastAPI API and a worker that takes each step as a job from PostgreSQL; parsing and OCR in a
sandboxed child process; the model behind one provider interface; a demo ERP and a signed
webhook as delivery targets. Details: [docs/architecture.md](docs/architecture.md).

## Run it

```bash
scripts/init-secrets.sh      # once: ./secrets (Docker secrets, git-ignored)
cp .env.example .env         # model host, web port
docker compose up -d --build --wait
scripts/create-demo-users.sh
scripts/seed-demo-erp.sh     # vendors, purchase orders, goods receipts into the demo ERP
python3 scripts/smoke.py --base-url http://127.0.0.1:8080 \
    --email rita.reviewer@ledgerline.example --password-file secrets/demo_password
```

API documentation: `http://127.0.0.1:8080/api/docs`.

## Checks

```bash
scripts/check.sh             # ruff, ruff format, mypy --strict, pytest with coverage
scripts/e2e.sh               # browser end-to-end tests on a throwaway stack (Playwright)
scripts/loadtest.sh          # k6: 20 reviewers browsing while 45 documents a minute arrive
```

Measured on lab host `24.179` (2026-11-27): 213 backend tests passed (unit + integration against
real PostgreSQL as the least-privilege role), 89.9 % line and branch coverage; 231 dataset and
evaluation tests; 5 browser end-to-end tests passed; the load test with no failed request
([docs/testing.md](docs/testing.md)). Security review and threat model:
[docs/security.md](docs/security.md). Extraction quality on the test split:
[docs/benchmark.md](docs/benchmark.md).

## Layout

| Path | What |
|---|---|
| `backend/app` | FastAPI app: `api/`, `core/` (config, auth, errors, logging), `db/`, `intake/` (type detection, storage), `services/` (documents, jobs, audit, auth), `worker/` (queue loop, sandbox, inspection) |
| `backend/tests` | unit and integration tests |
| `backend/erp_demo` | the demo ERP (NetSuite-shaped API subset, webhook inbox) |
| `frontend/` | the review screen (React, TypeScript, Vite) behind unprivileged nginx |
| `deploy/` | PostgreSQL role setup |
| `evals/` | dataset generator and renderer, the dataset (`evals/dataset/`), the benchmark runner, scoring and OCR quality, their tests |
| `e2e/` | browser end-to-end tests (Playwright) and the walkthrough recording |
| `loadtest/` | the k6 load test |
| `scripts/` | secrets, demo users, lock files, checks, smoke test, browser tests, load test, demo recording |
| `docs/` | plan, progress log, architecture, deployment, benchmark and raw results, tests, security review, limitations |
| `assets/` | screenshots, branding images (rendered from `assets/branding/source/`), the dataset contact sheet |

## Documentation

| Document | Contents |
|---|---|
| [architecture.md](docs/architecture.md) | containers, a document's path, providers |
| [extraction-pipeline.md](docs/extraction-pipeline.md) | text and OCR, classification, schemas, the model, normalisation and evidence |
| [validation-and-review.md](docs/validation-and-review.md) | rules, master data, the review decision, review |
| [exports-and-integrations.md](docs/exports-and-integrations.md) | downloads, webhook, NetSuite adapter, demo ERP, delivery records |
| [benchmark.md](docs/benchmark.md) | test-split results, both runs, failure analysis |
| [evaluation-methodology.md](docs/evaluation-methodology.md) | how every metric is defined and scored |
| [testing.md](docs/testing.md) | test layers, browser tests, load test |
| [security.md](docs/security.md) | threat model, findings of the review, known limits |
| [deployment.md](docs/deployment.md) | the two-host lab deployment and its record |
| [limitations.md](docs/limitations.md) | what it does not do, measured weak spots |
| [screenshots.md](docs/screenshots.md) | every screenshot, explained |

## License

MIT. All names, companies and documents in this repository are fictional.
