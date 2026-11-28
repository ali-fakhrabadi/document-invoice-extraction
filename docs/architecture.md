# Architecture

![Architecture](../assets/branding/invoice-extraction-architecture.png)

A modular monolith (one FastAPI code base) with a separate worker process, PostgreSQL as both
the database and the job queue, and a model server reached over HTTP. Every container runs
as a non-root user with a read-only root filesystem, no added capabilities and resource limits.

## Containers

| Service | What it does | Networks |
|---|---|---|
| `web` | unprivileged nginx: the React review screen and a reverse proxy to the API; the only published port | `edge`, `backend` |
| `api` | FastAPI (`backend/app`): sign-in, upload, documents, extraction results, review, master data, exports | `backend` |
| `worker` | `python -m app.worker`: takes jobs from PostgreSQL, opens each document in a sandboxed child process, runs OCR, calls the model, validates, delivers | `backend`, `edge` (model host) |
| `postgres` | PostgreSQL 17: documents, pages, extractions (every version), findings, jobs, deliveries, audit log; the app connects as a least-privilege role | `backend` |
| `migrate` | one-shot Alembic upgrade as the schema owner, before the API and worker start | `backend` |
| `demo-erp` | a NetSuite-shaped record API (vendors, purchase orders, goods receipts, vendor bills and credits) and a webhook inbox, SQLite, for tests and demos | `backend` |
| `ollama` (optional profile) | a local model server; the lab deployment uses the shared one on lab host `24.176` instead | `backend` |

`backend` is an internal Docker network (no route out); only `web` and `worker` are also on
`edge`. Secrets (database passwords, JWT key, ERP token, API keys) are Docker secrets, never
environment variables.

## A document's path

```mermaid
flowchart LR
  U[Upload<br>POST /api/v1/documents] --> S[(Stored under<br>its SHA-256)]
  S --> I[inspect<br>sandboxed child]
  I --> T[read_text<br>text layer or Tesseract]
  T --> E[extract<br>classify, model, normalise,<br>evidence, rules]
  E -->|confident, no finding| A[auto_accepted]
  E -->|low confidence or finding| R[needs_review]
  R -->|reviewer approves,<br>with corrections| P[approved]
  R -->|reviewer rejects| X[rejected]
  A --> D[deliver_webhook<br>push_erp]
  P --> D
  D --> O[exported]
```

1. **Upload.** The type is detected from the file's bytes; the file is stored once under its
   SHA-256 (the same bytes uploaded again return the same document). A job row is written in
   the same transaction.
2. **Jobs.** The worker claims jobs with `FOR UPDATE SKIP LOCKED` and a lease; a job whose
   worker died is taken again when the lease ends; transient failures retry with capped
   backoff; permanent ones (broken or encrypted PDF, too many pages) fail at once. Each step
   queues the next.
3. **Inspect** and **read text** run in a fresh child process with memory, CPU-time and
   wall-clock limits, so a hostile file can only kill that child. Born-digital PDFs use their
   text layer; scans, faxes and photos are cropped, deskewed, cleaned of table rules and read
   with Tesseract, keeping a box and a confidence per line.
4. **Extract.** The type is classified from title phrases, the model fills that type's JSON
   schema (fenced document text, temperature 0); an answer that does not fit the schema is
   sent back once with the reason, and transient errors are retried; values are normalised (dates, amounts, VAT IDs, IBANs),
   and every value is looked up on the page as evidence with a confidence.
   Details: [extraction-pipeline.md](extraction-pipeline.md).
5. **Validate and decide.** Accounting rules, checksums, master data (vendors, purchase orders,
   goods receipts), duplicates and swapped-party checks produce findings; any finding, a
   missing required field or a critical field below the threshold (0.9) sends the document to
   review. Details: [validation-and-review.md](validation-and-review.md).
6. **Review.** A reviewer sees the page with the evidence highlighted, corrects fields
   (a new extraction version), approves or rejects. Every change goes to the audit log.
7. **Deliver.** Accepted documents are sent as jobs of their own: an HMAC-signed webhook and an
   upsert of a vendor bill or credit into the ERP by external ID, so a retry never creates a
   second bill. Details: [exports-and-integrations.md](exports-and-integrations.md).

## Model providers

One interface (`backend/app/extraction/providers/`) with four implementations: Ollama (the
default, local), Anthropic Claude, OpenAI, and a fixture provider for tests and the browser
tests. Each call records provider, model, tokens, latency and cost where the provider reports
one. Only Ollama with `llama3.1:8b` was run on the benchmark.

## Where it runs

Lab host `24.179` runs the Compose project; the model runs on the shared Ollama of lab host
`24.176`. See [deployment.md](deployment.md) for the procedure and the deployment record,
[security.md](security.md) for the trust boundaries and threats, and
[testing.md](testing.md) for how each layer is tested.
