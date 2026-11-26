"""The service's validation rules against the dataset's reference rules.

Runs the service's own implementation (``backend/app/validation``) on the printed values of
every labelled document, in dataset order, with the dataset's master data, and requires exactly
the findings the reference implementation (``datasetgen/rules.py``) labelled. The two are
written independently; this test is where they must agree.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.validation import rules  # noqa: E402

DATASET = ROOT / "evals" / "dataset"


def _master() -> rules.MasterData:
    def load(name: str) -> list[dict[str, Any]]:
        return json.loads((DATASET / "master" / f"{name}.json").read_text(encoding="utf-8"))

    return rules.MasterData(
        vendors=load("vendors"),
        purchase_orders={po["po_number"]: po for po in load("purchase_orders")},
        goods_receipts={gr["po_number"]: gr for gr in load("goods_receipts")},
        own_tax_ids={b["tax_id"] for b in load("buyers") if b.get("tax_id")},
        own_names={rules.fold(b["name"]) for b in load("buyers")},
    )


def test_service_rules_match_the_labels_on_every_document() -> None:
    master = _master()
    labels = [
        json.loads(line) for line in (DATASET / "labels.jsonl").read_text("utf-8").splitlines()
    ]
    seen: dict[tuple[str, str], str] = {}
    disagreements = []
    for doc in labels:
        data = dict(doc["fields"]) | {
            "line_items": doc.get("line_items", []),
            "tax_lines": doc.get("tax_lines", []),
        }

        def lookup(vendor_key: str, number: str) -> str | None:
            return seen.get((vendor_key, number))

        found = rules.check(doc["doc_type"], data, master, lookup)
        if doc["doc_type"] == "invoice" and data.get("invoice_number"):
            vendor = rules.find_vendor(data, master)
            key = vendor["id"] if vendor else rules.fold(data.get("vendor_name") or "")
            seen.setdefault((str(key), data["invoice_number"]), doc["id"])
        codes = sorted({f.code for f in found})
        if codes != doc["expected"]["rule_failures"]:
            disagreements.append((doc["id"], codes, doc["expected"]["rule_failures"]))
    assert disagreements == []
