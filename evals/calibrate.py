#!/usr/bin/env python3
"""Choose the review threshold on the dev split.

Takes the results of a dev run, computes the validation findings with the service's own rule
code (``backend/app/validation``) and the dataset's master data, then routes every document
at a range of confidence thresholds and reports, per threshold, how many documents go to
review and how many are accepted wrongly. The chosen threshold has the fewest false accepts on
dev, then the fewest reviews; it goes into ``EXTRACT_REVIEW_THRESHOLD``.

    python3 evals/calibrate.py evals/out/dev-run2
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "backend"))

from app.extraction import schema as schemas  # noqa: E402
from app.validation import rules  # noqa: E402
from app.validation.routing import decide  # noqa: E402

from metrics import score_document  # noqa: E402

THRESHOLDS = [0.0, 0.3, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 1.0]


def master_data() -> rules.MasterData:
    folder = HERE / "dataset" / "master"

    def load(name: str) -> list[dict[str, Any]]:
        return json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))

    return rules.MasterData(
        vendors=load("vendors"),
        purchase_orders={po["po_number"]: po for po in load("purchase_orders")},
        goods_receipts={gr["po_number"]: gr for gr in load("goods_receipts")},
        own_tax_ids={b["tax_id"] for b in load("buyers") if b.get("tax_id")},
        own_names={rules.fold(b["name"]) for b in load("buyers")},
    )


def main() -> int:
    run_dir = Path(sys.argv[1])
    labels = {
        d["id"]: d
        for d in map(
            json.loads, (HERE / "dataset" / "labels.jsonl").read_text("utf-8").splitlines()
        )
    }
    results = [
        json.loads(line) for line in (run_dir / "results.jsonl").read_text("utf-8").splitlines()
    ]
    results.sort(key=lambda r: r["id"])
    master = master_data()
    seen: dict[tuple[str, str], str] = {}
    prepared = []
    for row in results:
        run = row.get("extraction") or {}
        kind, data = run.get("doc_type"), run.get("data") or {}
        schema = schemas.registry().get(kind or "")
        findings: list[rules.Finding] = []
        if run.get("status") == "extracted" and schema is not None:
            findings = rules.check(kind, data, master, lambda v, n: seen.get((v, n)))
            if kind == "invoice" and data.get("invoice_number"):
                vendor = rules.find_vendor(data, master)
                key = vendor["id"] if vendor else rules.fold(data.get("vendor_name") or "")
                seen.setdefault((str(key), data["invoice_number"]), row["id"])
        label = labels[row["id"]]
        prepared.append((label, row, run, schema, findings, score_document(label, row)))
    print(f"{'threshold':>9} {'review':>8} {'auto':>5} {'false accepts':>14}")
    table = []
    for threshold in THRESHOLDS:
        reviewed = accepted = false = 0
        for label, _row, run, schema, findings, scored in prepared:
            decision = decide(run.get("status", ""), schema, run.get("data") or {},
                              run.get("evidence") or {}, findings, threshold)  # fmt: skip
            if decision.route == "auto_accept":
                accepted += 1
                if label["expected"]["must_review"] or not scored.get("critical_ok", True):
                    false += 1
            else:
                reviewed += 1
        table.append({"threshold": threshold, "review": reviewed, "auto": accepted, "false": false})
        print(f"{threshold:>9} {reviewed:>4}/{len(prepared):<3} {accepted:>5} {false:>14}")
    # Fewest false accepts first, then the fewest reviews.
    chosen = min(table, key=lambda r: (r["false"], r["review"], r["threshold"]))
    print("chosen:", chosen)
    (run_dir / "calibration.json").write_text(
        json.dumps({"table": table, "chosen": chosen}, indent=1) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
