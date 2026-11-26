# Changelog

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
