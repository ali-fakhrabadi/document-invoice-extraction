# Deployment

The lab deployment uses two Debian 12 machines on a private LAN, called here by their lab labels
**`24.179`** (application and data) and **`24.176`** (model inference). Both also run unrelated
workloads; host names, addresses and other tenants are intentionally not recorded here.

| Host | Runs | Exposure |
|---|---|---|
| `24.179` | Compose project `invoice-extraction`: nginx entry point, API, worker (OCR, parsing), PostgreSQL | only the web entry point, on the LAN interface |
| `24.176` | the existing shared Ollama (`llama3.1` 8B, CPU) | unchanged |

The model host is shared with another lab application; requests send the same runner options
it uses (`EXTRACT_LLM_NUM_CTX=8192`, `EXTRACT_LLM_NUM_THREAD=8`), so Ollama keeps one loaded
runner instead of reloading the model on every switch.

## Procedure

1. Resolve the hosts through the existing SSH setup with strict host-key checking.
2. Copy the repository (never `.env` or `secrets/`), then on the application host:
   `scripts/init-secrets.sh`, write `.env` (model URL, `WEB_BIND` = the LAN address,
   `WEB_PORT`), `docker compose up -d --build --wait`, `scripts/create-demo-users.sh`.
3. Verify with `scripts/smoke.py` against the published address.

Sizing: the API container gets one CPU by default; under the load test (20 reviewers browsing
and 45 uploads a minute) it is the bottleneck, and two CPUs (`API_CPUS=2`) met every latency
threshold ([testing.md](testing.md)). Extraction time is set by the model host.

## Deployment record

| Date | Commit | What | Result |
|---|---|---|---|
| 2026-11-26 | phase 1 | first deployment on `24.179`, web on port 8091 | all services healthy; smoke test passed |
| 2026-11-26 | phases 3 to 5 | redeployed after each phase, demo ERP seeded | smoke test passed each time |
| 2026-11-27 | phase 6 | the fixes found by the benchmark, the security review and the load test | 213 backend tests passed (90.2 % coverage); smoke test passed; test-split run 2 ran 02:45 to 09:13 UTC |
| 2026-11-28 | phase 7 | web container rebuilt with the phone-width table fix | 10 frontend tests passed; web healthy |

No domain exists, so there is no public HTTPS; this is a LAN-only lab deployment.
