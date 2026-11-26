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

## Deployment record

| Date | Commit | What | Result |
|---|---|---|---|
| 2026-11-26 | phase 1 | first deployment on `24.179`, web on port 8091 | all services healthy; smoke test passed |

No domain exists, so there is no public HTTPS; this is a LAN-only lab deployment.
