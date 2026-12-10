# Changelog

## 1.0.0 - 2026-12-10

- First tagged release. No code changes since 0.8.0.
- Demo GIF at the top of the README, cut from the walkthrough video.
- Contributing guide, issue templates and private vulnerability reporting.

## 0.8.0 - phase 8

- Published: public repository, social preview image, portfolio item.
- Load-test summaries no longer keep the access token from `setup()`; the three earlier
  summaries are redacted and their history findings listed in `.gitleaksignore`.

## 0.7.0 - phase 7 (unreleased)

- Document and review-queue tables fit a phone screen.
- Architecture, limitations and screenshot documents; README with screenshots, architecture
  and a documentation index.
- Branding images rendered from templates with measured numbers; walkthrough recording script
  and the 78 s walkthrough video.

## 0.6.0 - phase 6 (unreleased)

- Benchmark on the test split with the real model (run 1, then run 2 after the fixes below),
  failure analysis and raw results; metrics for schema fit, stage timings, rule detection per
  code, state after review, injection canaries and OCR quality (`evals/ocr_quality.py`).
- Fixed after test run 1: tax IDs keep no printed label (`EIN: 12-3456789`); our own company's
  name as the vendor is flagged; a single tax line without its base is checked against the
  subtotal.
- Extractions report the requests sent and whether an answer had to be repaired.
- Security review and threat model. Fixed: ERP external IDs of document numbers that differ only
  in punctuation no longer collide (hashed suffix).
- Review queue reads the newest runs in one query (found by the load test); `API_CPUS` sets the
  API container's CPU limit.
- Browser end-to-end tests (Playwright) locally and in CI; k6 load test.
- Benchmark runner: `--fresh` removes every earlier copy of the run's files before the first
  upload, so an earlier run's copies cannot be taken for duplicates.

## 0.5.0 - phase 5 (unreleased)

- Exports: document JSON envelope, documents and line-items CSV with formula neutralisation.
- Deliveries as queued jobs: HMAC-signed webhook; ERP push through a NetSuite REST record API
  adapter (vendor bills and credits upserted by external ID); master data synced from the ERP;
  delivery records per version and target; `exported` status.
- Demo ERP service (NetSuite-shaped subset, webhook inbox, fault injection).
- Review screen: documents with upload, review queue, page viewer with evidence highlights,
  editable fields and line items, approve and reject, deliveries and corrections.

## 0.4.0 - phase 4 (unreleased)

- Validation rules (the dataset's 15-code contract plus swapped-party checks), VAT ID and IBAN
  checksums, PO two- and three-way matching, duplicate invoices, master data API.
- Review decision with a threshold calibrated on the dev split; review queue, approve with
  corrections, reject; corrections stored per field.
- Rule contract test on all 200 labelled documents; calibration script; routing metrics.

## 0.3.0 - phase 3 (unreleased)

- Text reading: PDF text layer, or Tesseract OCR after photo cropping, deskew and table-rule
  removal; line boxes and OCR confidence; page previews.
- Classification, schemas as JSON configuration (invoice, credit note, receipt, purchase order,
  insurance claim form), prompt with fenced document text, page chunking for long documents.
- Providers behind one interface: Ollama, Claude (Anthropic Messages API, tool use), OpenAI
  (strict structured outputs), regex baseline; retries and JSON repair.
- Normalisation of dates, amounts, VAT IDs and IBANs; evidence and provisional confidence for
  every field and line-item cell; versioned extraction runs; API endpoints for text, page
  images and extractions.
- Evaluation runner and scorer (field accuracy, line-item F1, classification, timing).

## 0.2.0 - phase 2 (unreleased)

- Synthetic labelled dataset: 200 documents (invoices, receipts, POs, credit notes, claim
  forms, other) in 4 locales and 5 capture channels, with master data, seeded rule failures,
  duplicates and injections; generator, renderer, tests and CI check.

## 0.1.0 - phase 1 (unreleased)

- Document intake (PDF, PNG, JPEG, TIFF) with content-based type detection, size limits and
  SHA-256 deduplication.
- PostgreSQL job queue and worker with leases, retries, dead jobs and sandboxed parsing.
- Authentication (Argon2id, JWT, rotating refresh tokens), roles, audit trail.
- Docker Compose stack, CI workflow, smoke test.
