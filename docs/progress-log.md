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
