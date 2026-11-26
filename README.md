# Invoice and Document Data Extraction

Turn PDF and scanned invoices, receipts and other business documents into validated, structured
JSON with an LLM: upload, OCR for scans, schema-validated extraction, accounting checks (totals,
VAT, dates, duplicates, PO match), human review for low-confidence fields, and export or ERP push.
Independent reference project; synthetic data only.

> **Status: phase 4 of 8.** Intake, the sandboxed worker, the synthetic labelled dataset, the
> extraction pipeline and validation with human review are done and tested. Exports, the ERP
> adapters and the review screen follow; see [the implementation plan](docs/implementation-plan.md)
> and [the progress log](docs/progress-log.md).

## What works now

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

## Evaluation dataset

200 synthetic business documents with field-level ground truth: invoices in 10 layouts,
receipts, purchase orders, credit notes, insurance claim forms and non-invoice documents, in
four locales, as born-digital PDFs, scans, faxes, phone photos and images, with seeded
accounting problems, duplicates and prompt injections. Details: [evals/README.md](evals/README.md).

![Dataset contact sheet](assets/dataset/contact-sheet.png)

## Run it

```bash
scripts/init-secrets.sh      # once: ./secrets (Docker secrets, git-ignored)
cp .env.example .env         # model host, web port
docker compose up -d --build --wait
scripts/create-demo-users.sh
python3 scripts/smoke.py --base-url http://127.0.0.1:8080 \
    --email rita.reviewer@ledgerline.example --password-file secrets/demo_password
```

API documentation: `http://127.0.0.1:8080/api/docs`.

## Checks

```bash
scripts/check.sh             # ruff, ruff format, mypy --strict, pytest with coverage
```

Measured on lab host `24.179` (2026-11-26): 81 tests passed (unit + integration against real
PostgreSQL as the least-privilege role), 90 % line and branch coverage; smoke test through the
web entry point passed.

## Layout

| Path | What |
|---|---|
| `backend/app` | FastAPI app: `api/`, `core/` (config, auth, errors, logging), `db/`, `intake/` (type detection, storage), `services/` (documents, jobs, audit, auth), `worker/` (queue loop, sandbox, inspection) |
| `backend/tests` | unit and integration tests |
| `deploy/` | PostgreSQL role setup, the web entry point (nginx) |
| `evals/` | dataset generator and renderer, the dataset (`evals/dataset/`), its tests |
| `scripts/` | secrets, demo users, lock files, checks, smoke test |
| `docs/` | plan, progress log, deployment, evaluation (dataset statistics) |

## License

MIT. All names, companies and documents in this repository are fictional.
