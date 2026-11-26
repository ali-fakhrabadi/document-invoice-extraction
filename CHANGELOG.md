# Changelog

## 0.1.0 - phase 1 (unreleased)

- Document intake (PDF, PNG, JPEG, TIFF) with content-based type detection, size limits and
  SHA-256 deduplication.
- PostgreSQL job queue and worker with leases, retries, dead jobs and sandboxed parsing.
- Authentication (Argon2id, JWT, rotating refresh tokens), roles, audit trail.
- Docker Compose stack, CI workflow, smoke test.
