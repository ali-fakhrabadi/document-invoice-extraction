# Security review and threat model

Scope: the service as deployed with Compose (web, API, worker, PostgreSQL, demo ERP) and its
two outbound integrations (ERP, webhook). Reviewed in phase 6 by reading the code paths listed
below and by the automated checks that run in CI on every change. It is a self-review of a
reference project, not an external penetration test.

## What is protected

| Asset | Why it matters |
|---|---|
| Payment data in documents and extractions (IBANs, totals, VAT IDs) | a changed IBAN that reaches the ERP is the classic invoice fraud |
| The ERP's vendor bills | wrong or overwritten bills are paid |
| Uploaded originals | business documents of third parties |
| Accounts, tokens, the webhook secret and the ERP token | they let someone act as the service |
| The audit trail | who accepted, corrected or rejected what |

## Actors and trust boundaries

```
 people (LAN) ──HTTP──> nginx (web) ──> API ──> PostgreSQL          backend network (internal)
                                          │          ^
 document authors ── files ───────────────┘          │
   (untrusted: anyone can write an invoice)        worker ──> model host (Ollama)    edge network
                                                     │──> demo ERP / NetSuite REST
                                                     └──> webhook receiver
```

- **People** sign in with one of three roles: viewer (read), reviewer (upload, approve,
  reject), admin (delete, reprocess, master data, users).
- **Document content is untrusted.** Anyone can send an invoice; its text can contain
  instructions to the model, formula payloads for spreadsheets or a forged IBAN.
- **The model is untrusted output.** Its answer is data to check, never a decision.
- **The ERP and webhook receiver** are trusted destinations configured by the operator, never
  by API callers.

## Threats and what stops them

| Threat | Mitigation | Where |
|---|---|---|
| Stolen or guessed passwords | Argon2id hashes, minimum strength, generic login errors, rate limits (10 logins / minute per IP and per email), audit of every login | `core/passwords.py`, `core/ratelimit.py`, `services/auth.py`, `tests/integration/test_auth.py` |
| Stolen tokens | 15-minute access tokens (HS256 pinned, `aud`/`typ`/`jti` required); refresh tokens stored hashed, rotated on every use, reuse of a rotated token revokes the whole family; role read from the database on every request, so deactivation is immediate | `core/tokens.py`, `services/auth.py`, `core/deps.py` |
| Privilege escalation | role checks as FastAPI dependencies on every route, denials audited (`authz.denied`); the frontend hides controls, the API enforces them | `api/v1/routes.py`, `tests/integration/test_auth.py::test_role_checks_are_audited` |
| Hostile files (parser exploits, decompression bombs, page bombs) | type from magic bytes, never the name; 20 MB and 50-page limits; Pillow pixel limit; parsing and OCR in a spawned child process with memory and CPU-time limits and a wall-clock timeout; the worker has the originals read-only | `worker/inspect.py`, `worker/sandbox.py`, `tests/unit/test_sandbox.py`, `tests/unit/test_filetypes.py` |
| A hostile original rendered in the app's origin | originals are downloaded as attachments with `Content-Security-Policy: sandbox`; the viewer shows PNG previews the worker rendered, never the original | `routes.py` (`/file`, `/pages/{n}/image`) |
| Cross-site scripting | React escapes all values; strict CSP (`script-src 'self'`, no inline scripts, `object-src 'none'`, `frame-ancestors 'none'`), `nosniff`, `X-Frame-Options: DENY`, no referrer | `frontend/nginx.conf` |
| Prompt injection in document text | the text is fenced and declared data; the model has no tools and must answer in the JSON schema; unknown keys are dropped and every value is normalised; values must be found on the page (grounding) to count as confident; a changed IBAN fails `iban_differs_from_master`, an unknown vendor always goes to review; the benchmark counts whether planted canaries reach the output (test run 1: 5 of 5 documents passed, see [benchmark.md](benchmark.md)) | `extraction/prompt.py`, `extraction/schema.py`, `extraction/grounding.py`, `validation/rules.py`, `evals/metrics.py` |
| Invoice fraud (changed bank details, duplicates, inflated totals) | IBAN and VAT checksums, IBAN against master data, duplicate detection by vendor and number, totals and tax arithmetic, PO price and quantity checks; anything found sends the document to a person | `validation/rules.py`, `docs/validation-and-review.md` |
| One document overwriting another's ERP bill | external IDs from vendor and number; a number with characters other than letters, digits and dashes gets a hash of its exact value, so `INV/1` and `INV-1` are two bills (**found and fixed in this review**, see below) | `integrations/netsuite.py`, `tests/unit/test_integrations.py` |
| Spreadsheet formula injection in CSV exports | cells starting with `=`, `+`, `-`, `@`, tab or CR get an apostrophe (plain negative numbers excepted) | `integrations/exports.py`, `tests/unit/test_integrations.py` |
| Forged or replayed webhooks | HMAC-SHA256 over timestamp and body, idempotency key per delivery; the receiver (demo ERP) checks the signature in constant time and rejects timestamps older than 5 minutes | `integrations/webhook.py`, `erp_demo/app.py` |
| Server-side request forgery | the model host, ERP and webhook URLs come from configuration only; no endpoint takes a URL; HTTP clients have timeouts and do not follow redirects | `core/config.py`, `integrations/*.py` |
| SQL injection | SQLAlchemy with bound parameters throughout; the one literal SQL predicate (the job queue's conflict target) is a constant | `services/jobs.py` |
| Oversized requests | body limits per path in the API and in nginx (uploads, 8 MB master data, 1 MB otherwise); paging limits on lists and exports | `main.py`, `frontend/nginx.conf` |
| Secrets leaking | secrets only as files under `secrets/` mounted as Compose secrets, never in `.env`, images or the repository; log redaction of tokens and passwords; gitleaks over the full history in CI | `core/config.py`, `core/logging.py`, `.github/workflows/ci.yml` |
| A compromised container | read-only root filesystems, all capabilities dropped, `no-new-privileges`, non-root users, CPU and memory limits; PostgreSQL, API and demo ERP only on an internal network; only the web entry point is published; the application's database role cannot change the schema | `compose.yaml`, `deploy/postgres/initdb/10-create-roles.sh` |
| Vulnerable dependencies and images | hash-locked Python dependencies with `pip-audit`, `npm audit`, dependency and license review on pull requests, Trivy on the built images, base images pinned by digest | `.github/workflows/ci.yml` |
| Denial of service by uploads | upload rate limit per user (60 / minute), one document per worker at a time with leases, timeouts on every stage | `core/ratelimit.py`, `services/jobs.py` |

## Findings of this review

1. **ERP external IDs could merge two document numbers (fixed).** The adapter replaced every
   character outside `[A-Za-z0-9_-]` with a dash, so `INV/2026/1` and `INV-2026-1` of the
   same vendor became one external ID. Because the push is an upsert, a second, different
   invoice that passed the checks would have overwritten the first bill in the ERP instead
   of creating its own. Numbers that are not plain now carry a hash of their exact value
   after an underscore (which a plain number cannot contain); regression test
   `test_external_ids_never_merge_two_document_numbers`.
2. **`scripts/seed-demo-erp.sh` was not executable in git (fixed).** The CI stack job calls
   it directly and would have failed; not a security issue, found while wiring the browser
   tests into CI.

## Known limits (accepted for a lab deployment, listed so nobody assumes otherwise)

- **No TLS.** The lab deployment is HTTP on a private LAN. Production needs TLS in front of
  nginx (or nginx with certificates) and HTTPS URLs for the ERP and the webhook.
- **Worker egress is not restricted.** The worker needs the model host, so it sits on a
  network with outbound access; Docker networks cannot limit it to one destination. A
  production host should add a firewall rule (for example in the `DOCKER-USER` chain) that
  lets the worker reach only the model host, the ERP and the webhook receiver. Not applied on
  the shared lab host.
- **Refresh token in `sessionStorage`.** Chosen over a cookie to avoid CSRF handling; it is
  readable by script in the page, so it relies on the CSP and on rotation with reuse
  detection. An `HttpOnly` cookie with CSRF protection is the stricter alternative.
- **No multi-factor sign-in and no per-document permissions.** Every signed-in user sees every
  document (single tenant).
- **No malware scanning of uploads.** Files are parsed in a sandbox and never executed, but
  they are not scanned before a person downloads an original.
- **The model can still be misled.** The rules catch changed IBANs, unknown vendors and wrong
  arithmetic; a forged document that is internally consistent and comes from a known vendor
  with unchanged bank details is accepted like a real one. The review threshold and the
  checks lower that risk; they do not remove it.
- **The audit log lives in the same database.** An administrator of the database can change
  it; shipping audit events to separate, append-only storage is the stronger setup.
- **NetSuite OAuth 2.0 is not implemented.** The adapter takes a bearer token; obtaining and
  refreshing it, and running against a real account, are outside this project.
