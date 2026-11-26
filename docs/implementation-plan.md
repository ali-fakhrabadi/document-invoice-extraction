# Implementation plan

Invoice and document data extraction to validated, structured JSON with an LLM: PDF and image
intake, OCR for scanned files, schema-validated extraction, accounting validation rules, human
review for low-confidence fields, and export or ERP push. Independent reference project;
synthetic data only. Status: **approved 2026-11-26**; cloud providers are implemented and
contract-tested but not run on the benchmark (no API key, reported as NOT RUN); no local vision
model.

## Environment (inspected read-only 2026-11-26)

| | Lab host `24.179` | Lab host `24.176` |
|---|---|---|
| Access | existing SSH key, host keys verified against `known_hosts` (strict checking) | same |
| OS / CPU / RAM | Debian 12, 10 vCPU, 9.7 GiB (about 6.2 GiB available, swap partly used) | Debian 12, 12 vCPU, 15.6 GiB (about 11 GiB available) |
| Disk free | 25 GiB | 60 GiB |
| Docker | 27.3.1, Compose 2.29.7 | 27.3.1, Compose 2.29.7 |
| Already running | four other lab stacks (29 containers); LAN port 8090 and several loopback ports taken | unrelated services; Ollama 0.12.9 on the LAN with `llama3.1` 8B Q4_K_M (digest `46e0c10c…`), `phi3`, `nomic-embed-text`; no model loaded at inspection time |
| Images present | Python 3.12.15 slim, PostgreSQL 17.11, nginx-unprivileged, Node 22, Playwright, k6, Trivy | — |
| Tesseract | not installed on the host; it goes into the worker image | — |

Decisions from the inspection: this stack uses its own Compose project name and publishes only
the web entry point on the LAN (next free port, 8091). OCR runs in the worker container on
`24.179`; with about 6 GiB available the worker is limited to 2 parallel pages and a memory cap.
The model stays on `24.176`, so `24.179` does no inference.

## Repository

- **Name:** `document-invoice-extraction` (the name already used in the planned Upwork text for
  portfolio item 10).
- Private on GitHub until the work is finished and approved for publishing. Commits as
  `Ali Fakhrabadi <162299999+ali-fakhrabadi@users.noreply.github.com>` (set in the repository's
  local git config), one commit series per phase, no generated-by lines.
- Same layout and conventions as the two previous reference projects (`rag-support-chatbot`,
  `ai-lead-qualification-crm-automation`): `backend/` (FastAPI), `frontend/` (React review UI),
  `evals/`, `e2e/`, `loadtest/`, `deploy/`, `scripts/`, `docs/` (architecture, deployment,
  evaluation methodology + benchmark report, security, threat model, limitations,
  troubleshooting, progress log), `assets/` (branding, screenshots, test evidence), CI in
  `.github/workflows/ci.yml`, hash-locked requirements, gitleaks.

## Why this project (buyer demand)

From the 2026-11 market scan: invoice and PO processing automation (up to $4,750 fixed and
$80-100/h), an LLM pipeline for claim-form extraction ($4,250), an audit of an existing AI invoice
pipeline ($1,000), invoice-to-NetSuite matching, and PDF extraction with the Claude API (two
posts). The project is built so each of those can be shown from the repository:

| Buyer ask | Shown by |
|---|---|
| Invoice / PO processing | invoice + PO document types, PO matching against a demo ERP |
| Claim-form extraction | a second schema (insurance claim form) using the same pipeline, to show that schemas are configuration, not code forks |
| NetSuite matching | demo ERP shaped like the NetSuite vendor-bill / purchase-order records (vendor, PO number, lines); a `netsuite` adapter with contract tests, marked externally unverified unless a real sandbox account is used |
| PDF extraction with the Claude API | an `anthropic` provider behind the same interface, sending the PDF or page images directly |
| Audit of an existing pipeline | the evaluation harness itself (field-level accuracy, review rate, false-accept rate, cost and latency per document) plus a short "how to audit an extraction pipeline" guide that uses it |

## Scope

### In

1. **Intake.** Upload through the API and UI (PDF, PNG, JPEG, TIFF, multi-page), plus a watched
   inbox folder / webhook for batch intake. Magic-byte type check, size and page limits, SHA-256
   for exact-duplicate detection, originals kept in a private volume.
2. **Text and layout.** Born-digital PDFs: text layer with word positions (pdfplumber /
   pypdfium2). Scanned PDFs and images: render pages, deskew and denoise, Tesseract OCR with
   per-word confidence. The pipeline records which path was used and the OCR confidence per page.
3. **Classification.** Document type (invoice, receipt, purchase order, credit note, claim form,
   other) with a fallback to review for `other`.
4. **Schema-validated extraction.** Pydantic schemas per document type (header fields, parties,
   tax IDs, dates, currency, line items, tax lines, totals). The model returns JSON that must
   validate; one repair retry with the validation errors; otherwise the document goes to review.
   Every field carries its **evidence**: the source text span (and page / bounding box when
   available) the value was taken from.
5. **Normalization.** Dates (several locales), amounts (thousand and decimal separators,
   currency symbols), VAT / tax IDs, IBAN format checks, vendor name normalization against the
   vendor master.
6. **Validation rules** (deterministic, independent of the model):
   - line items sum to the subtotal; subtotal + tax − discount + shipping = total (rounding
     tolerance per currency);
   - VAT per rate: base × rate = tax amount; known rates per country;
   - invoice date ≤ due date, no dates in the future, due date matches payment terms;
   - VAT ID and IBAN checksums; currency consistent across the document;
   - duplicate invoice (same vendor + invoice number, or same file hash);
   - PO match: PO exists, vendor matches, quantities and unit prices within tolerance
     (two-way match; three-way with a goods receipt where the dataset has one).
7. **Confidence and human review.** Per-field confidence combines signals that can be measured:
   the value is grounded verbatim (after normalization) in the source text, OCR word confidence of
   the evidence span, the field passed its validation rules, and agreement between two
   extraction passes for critical fields (total, tax, invoice number, vendor). *(Built in phase
   4 without the second pass: on the CPU model host it would double the 1-3 minutes per
   document. Grounding, OCR confidence and the rules decide; see validation-and-review.md.)*
   The auto-accept
   threshold is chosen on a dev split only. Documents with any critical field below threshold,
   any failed rule or an unknown type go to a **review queue**: reviewer sees the page image with
   the evidence highlighted next to the fields, corrects, approves or rejects. Corrections are
   stored (field, old value, new value, reviewer) and feed the accuracy report.
8. **Export and push.** JSON (the canonical output) and CSV download; signed webhook to any
   endpoint; Google Sheets-style append through a generic "sheet" adapter (demo sink by default);
   ERP push to the **demo ERP** (vendor bill create, idempotent by vendor + invoice number) and a
   `netsuite` adapter (REST record API shape, contract-tested). Push happens only for approved
   documents (auto-accepted or reviewed), through an outbox with retries and dead-lettering.
9. **Audit trail.** Every state change, model call (provider, model, tokens, latency, cost where
   the provider reports it), rule result and reviewer action.
10. **Users and roles.** `admin`, `reviewer`, `viewer`; same auth design as the previous
    projects (Argon2id, short-lived JWT access + rotating refresh tokens).

### Out (documented in `docs/limitations.md`)

Handwriting recognition beyond what Tesseract does, table extraction from arbitrary complex
layouts without line items, real ERP or Google accounts (unless the user later provides test
accounts), e-invoicing formats (XRechnung / Peppol UBL) except a short note on how they would
bypass OCR, fine-tuning or training a model.

## Model options (one interface)

```
ExtractionProvider.extract(document: PreparedDocument, schema: type[BaseModel]) -> ExtractionResult
```

| Provider | Input | Use |
|---|---|---|
| `ollama` (default) | OCR / text-layer text with page markers and layout hints | local, nothing leaves the lab; lab host `24.176` (`llama3.1` 8B, CPU) |
| `anthropic` | the PDF itself or page images, plus the text layer | Claude API with structured output (tool / JSON schema); model id is configuration |
| `openai` | page images plus text | OpenAI structured outputs; model id is configuration |
| `fixture` | none | deterministic answers for infrastructure tests and CI; never reported as model performance |

Common rules for all providers: strict schema, document text fenced and treated as data (no
tools, no instructions followed from documents), bounded retries with backoff, timeouts, token
and cost accounting, the same prompt template per schema. Requests to the shared Ollama always
send `num_ctx=8192` and `num_thread=8` (the options the other lab client uses), so the model is
not reloaded on every switch. Long documents are split by page so each request fits in 8192
tokens; line items are merged afterwards and the totals checks run on the merged result.

Cloud providers are implemented and contract-tested in every case. They are **run on the
benchmark only if the user provides an API key** (cost is paid by the user's account); otherwise
the benchmark reports them as NOT RUN.

A local vision model (for example a 7B vision-language model in Ollama) is possible but is **not
planned by default**: the Ollama on `24.176` is shared and capped at 10 GB, so a second model
would push `llama3.1` out of memory and slow the other lab application. It stays an option for
the user to approve separately.

## Synthetic labelled dataset

Built in phase 2; details in [evals/README.md](../evals/README.md). Labels and master data are
a pure function of the seed (`evals/build_dataset.py`); the rendered files also depend on the
Chromium and font versions of the evals image, so their SHA-256 values are recorded in
`manifest.json` and checked in CI. (The plan first said "byte-for-byte"; that holds for the
labels, and re-rendering in the same image was measured to give identical files, but not
across image versions.)

- **Fictional parties only:** invented names and addresses; checksum-valid VAT IDs and IBANs
  with bank codes that cannot be real; `.example` domains and phone numbers reserved for fiction.
- **Layouts:** 10 invoice layouts, thermal receipts, a PO, an insurance claim form, a delivery
  note and a reminder letter, printed to PDF by Chromium. 192 one-page and 8 two-page documents
  (the plan said 1-3 pages; no layout needed a third page at these line counts).
- **Locales:** en-GB, en-IE, de-DE, en-US: three currencies, several VAT rates, mixed-rate
  invoices, US sales tax, German labels and number formats.
- **Capture channels:** born-digital PDF, scanned PDF, 1-bit fax TIFF, phone photo (JPEG) and
  plain PNG export; every degradation parameter is in the label file.
- **Seeded problems:** 15 rule codes, from wrong totals to a changed IBAN and PO mismatches,
  6 duplicate rescans, 5 injected instructions with canaries, 7 documents that are not
  invoices. Credit notes refer to earlier invoices (positive amounts, typed as credit notes).
- **Size:** 200 documents (120 invoices, 40 receipts, 15 claim forms, 10 POs, 8 credit notes,
  7 other), **41 dev** (tuning only) and **159 test** (every reported number).
- **Ground truth:** `evals/dataset/labels.jsonl`, the printed values normalised, the expected
  rule failures and whether the document must be reviewed.

## Metrics

All measured on the deployed stack with the real model; denominators always shown; raw results
committed under `docs/evaluation/`. Same honesty rules as before: the first test-split run is the
baseline; a change made after looking at test failures means a second full run, and both are
reported; scoring rules are never edited after a run.

| Metric | Definition |
|---|---|
| Field accuracy | per field and overall: normalized exact match (amounts to the cent, dates as ISO, IDs without spaces), reported for born-digital vs scanned vs photo separately |
| Line-item F1 | precision / recall of line items matched on description + quantity + amount |
| Document all-correct | share of documents where every critical field is right |
| Schema-valid rate | first try, after repair, failed |
| Rule detection | seeded problems caught / seeded problems; false rule alarms on clean documents |
| Review rate | share of documents routed to review |
| False-accept rate | auto-accepted documents with at least one wrong critical field (the number a finance buyer cares about most) |
| Accuracy after review | with simulated reviewer corrections, to show the end state |
| OCR quality | character error rate on scanned pages against the rendered text |
| Latency | seconds per document and per page, p50 / p95, split by stage (OCR, model, rules) |
| Cost | tokens per document; USD per document for cloud providers when run |
| Robustness | injection canary never appears in output; duplicates detected; exports idempotent |

## Architecture (planned)

- **FastAPI modular monolith** (`backend/app`): auth, documents, pipeline stages, schemas,
  providers, rules, review, exports, outbox, audit. SQLAlchemy 2 + Alembic, PostgreSQL 17.
- **Worker** (`python -m app.worker`): pipeline jobs from a PostgreSQL queue
  (`FOR UPDATE SKIP LOCKED`, as in the lead project; no Redis). OCR runs in the worker container,
  which has no outbound network except to the model host, read-only root filesystem, page and
  time limits per document.
- **Demo ERP** (separate container and database): vendors, purchase orders, goods receipts,
  vendor bills; NetSuite-shaped JSON; optional fault injection for tests.
- **Frontend:** React + TypeScript + Vite behind unprivileged nginx: login, upload, document
  list with status and filters, document detail (page viewer with evidence highlights, fields,
  rule results, history), review queue, exports / outbox status, audit log.
- **Optional n8n example:** one importable workflow (email attachment → API → sheet) reusing the
  lead project's tested patterns; only if time allows, listed separately in the progress log.

## Where it runs

Same topology as the lead project; both hosts are shared with other workloads and are left
undisturbed.

| | Lab host `24.179` | Lab host `24.176` |
|---|---|---|
| Role | application and data: nginx + web, API, worker (OCR), PostgreSQL, demo ERP, webhook sink | model inference: the existing shared Ollama (`llama3.1` 8B, CPU) |
| Exposure | only the web entry point on the LAN; PostgreSQL, demo ERP and sinks not published | unchanged |
| Notes | own Compose project name, networks and volumes; Tesseract inside the worker image | `num_ctx 8192`, `num_thread 8`; no new models unless approved |

LAN-only, no public HTTPS (no domain), documented as a lab deployment. The repository refers to
the machines only as "lab host 24.179" and "lab host 24.176"; no host names, addresses or other
tenants. Before phase 1 the hosts are inspected read-only (free RAM / disk, ports, images
present) and the result is recorded here.

## Tests

Unit (rules, normalization, schemas, confidence, providers with recorded responses), integration
against real PostgreSQL, OCR tests on a small set of rendered pages, browser e2e (Playwright:
upload, auto-accept, review and correct, reject, export, ERP push, duplicate), k6 for API
latency. CI: lint, types, unit + integration with coverage, frontend checks, pip / npm audit,
gitleaks, Docker builds, Trivy, Compose stack in fixture mode with browser tests.

## Phases

Each phase ends with a commit series on the private repository and a short report; the next
phase starts after the user's go.

1. **Foundation.** Repo skeleton, config, auth, models and migrations, document upload and
   storage, job queue and worker, Compose stack on `24.179`, CI skeleton.
2. **Dataset.** Templates, generator, degradations, labels, dev / test split, dataset README.
   (Built early so every later phase is measured on it.)
3. **Extraction pipeline.** Text layer and OCR, classification, schemas, providers (`ollama`,
   `anthropic`, `openai`, `fixture`), page splitting, evidence, normalization.
4. **Validation, confidence and review.** Rules, PO matching against the demo ERP, duplicate
   detection, confidence model and threshold calibration on dev, review API.
5. **Exports and integrations.** JSON / CSV, signed webhook, sheet adapter, demo ERP and
   NetSuite adapter, outbox with retries; frontend (upload, review, exports, audit).
6. **Evaluation and hardening.** Full test-split benchmark with the real model on the lab
   hosts, failure analysis, re-run if anything changes, k6, browser e2e, security review and
   threat model.
7. **Documentation and presentation.** README, architecture, deployment record, benchmark
   report, audit guide, limitations; branding in the series style (cover, social preview,
   architecture diagram, catalog images), screenshots, test evidence, short walkthrough video.
8. **Publishing (each step only with the user's explicit OK).** Make the repository public,
   Upwork portfolio item 10 with measured numbers only, Project Catalog **draft only**.

## Open decisions for the user

1. Approve the repository name and the scope above.
2. Cloud providers in the benchmark: run Claude and / or OpenAI on the test split with the
   user's API key (the user pays the usage), or implement and contract-test them only and report
   NOT RUN.
3. Local vision model on `24.176`: not planned by default (shared host, memory); approve
   separately if wanted.
