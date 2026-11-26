#!/bin/sh
# Load the dataset's master data (vendors, purchase orders, goods receipts) into the demo ERP,
# then let the service pull it (the worker also syncs every EXTRACT_ERP_SYNC_INTERVAL_S).
set -eu
cd "$(dirname "$0")/.."
python3 - <<'PY' | docker compose exec -T demo-erp python -m erp_demo.seed
import json, pathlib
folder = pathlib.Path("evals/dataset/master")
load = lambda name: json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
print(json.dumps({"vendors": load("vendors"), "purchase_orders": load("purchase_orders"),
                  "goods_receipts": load("goods_receipts")}))
PY
docker compose exec -T worker python -m app.cli sync-master </dev/null
