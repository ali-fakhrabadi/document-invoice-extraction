"""Scoring of extraction results against the dataset labels.

Definitions (also in docs/evaluation-methodology.md):

- Classification accuracy: predicted document type equals the labelled type (``other``
  included).
- Field accuracy: per field the label defines and the type's schema extracts. Exact match of
  canonical values; text fields (names, addresses, descriptions) compare case-insensitively on
  letters and digits only. A missing value where one is printed is wrong; a value where the
  label has none is wrong. A document with the wrong type scores all its fields as wrong.
- Line items: a predicted row matches a labelled row when the amounts are equal and the
  descriptions match (as text fields above); precision, recall and F1 over all rows.
- Document all-critical-correct: every critical field of the type is correct.
- Rule detection: the labelled rule failures the service also reported (recall over all
  labelled failures); findings the labels do not have are false alarms.
- Review routing: review rate = documents sent to a person / all documents. A false accept is
  a document accepted automatically although it must be reviewed (a labelled rule failure, or
  not a supported type) or although a critical field is wrong. False-accept rate = false
  accepts / automatically accepted documents.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

CRITICAL = {
    "invoice": ["invoice_number", "invoice_date", "vendor_name", "vendor_tax_id", "vendor_iban",
                "currency", "subtotal", "tax_total", "total"],
    "credit_note": ["invoice_number", "invoice_date", "original_invoice_number", "vendor_name",
                    "vendor_tax_id", "vendor_iban", "currency", "subtotal", "tax_total", "total"],
    "receipt": ["merchant_name", "receipt_number", "receipt_date", "currency", "tax_total",
                "total"],
    "purchase_order": ["po_number", "order_date", "buyer_name", "currency", "subtotal",
                       "tax_total", "total"],
    "claim_form": ["policy_number", "policyholder_name", "incident_date", "incident_type",
                   "total_claimed", "currency", "payout_iban", "signed"],
}  # fmt: skip
SCHEMA_FIELDS = {
    "invoice": ["invoice_number", "invoice_date", "due_date", "po_number", "vendor_name",
                "vendor_address", "vendor_tax_id", "vendor_iban", "customer_name",
                "customer_tax_id", "currency", "subtotal", "tax_total", "total"],
    "credit_note": ["invoice_number", "invoice_date", "original_invoice_number", "vendor_name",
                    "vendor_address", "vendor_tax_id", "vendor_iban", "customer_name",
                    "customer_tax_id", "currency", "subtotal", "tax_total", "total"],
    "receipt": ["merchant_name", "merchant_address", "merchant_tax_id", "receipt_number",
                "receipt_date", "receipt_time", "currency", "subtotal", "tax_total", "total",
                "payment_method", "card_last4"],
    "purchase_order": ["po_number", "order_date", "delivery_date", "buyer_name", "buyer_address",
                       "supplier_name", "currency", "subtotal", "tax_total", "total"],
    "claim_form": ["policy_number", "policyholder_name", "policyholder_address", "contact_name",
                   "incident_date", "incident_type", "incident_description", "total_claimed",
                   "currency", "payout_iban", "declaration_date", "signed"],
}  # fmt: skip
TEXT_FIELDS = {"vendor_name", "vendor_address", "customer_name", "merchant_name",
               "merchant_address", "buyer_name", "buyer_address", "supplier_name",
               "policyholder_name", "policyholder_address", "contact_name",
               "incident_description", "description"}  # fmt: skip


def fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", text.lower())


def same(field: str, predicted: Any, expected: Any) -> bool:
    if expected is None or expected == "":
        return predicted is None or predicted == ""
    if predicted is None:
        return False
    if field in TEXT_FIELDS:
        return fold(predicted) == fold(expected)
    if isinstance(expected, bool):
        return predicted is expected
    return str(predicted).strip() == str(expected).strip()


def match_rows(predicted: list[dict[str, Any]], expected: list[dict[str, Any]]) -> int:
    used: set[int] = set()
    matched = 0
    for row in predicted:
        for i, want in enumerate(expected):
            if i in used:
                continue
            if same("amount", row.get("amount"), want.get("amount")) and same(
                "description", row.get("description"), want.get("description")
            ):
                used.add(i)
                matched += 1
                break
    return matched


def score_document(label: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
    kind = label["doc_type"]
    run = (result or {}).get("extraction") or {}
    predicted_type = run.get("doc_type") or (result or {}).get("doc_type")
    data = run.get("data") or {}
    type_ok = predicted_type == kind
    out: dict[str, Any] = {
        "id": label["id"],
        "doc_type": kind,
        "channel": label["channel"],
        "predicted_type": predicted_type,
        "type_ok": type_ok,
        "fields": {},
        "rows": None,
    }
    if kind not in SCHEMA_FIELDS:
        return out
    for name in SCHEMA_FIELDS[kind]:
        expected = label["fields"].get(name)
        out["fields"][name] = bool(type_ok and same(name, data.get(name), expected))
    want = label.get("line_items", [])
    got = data.get("line_items", []) if type_ok else []
    out["rows"] = {"predicted": len(got), "expected": len(want), "matched": match_rows(got, want)}
    out["critical_ok"] = all(out["fields"][f] for f in CRITICAL[kind])
    return out


# Checks of the extraction itself (parties swapped), not of the document: the dataset does not
# label them, so they are counted on their own, not as false alarms.
EXTRACTION_CHECKS = {"vendor_is_own_company", "buyer_is_own_company"}


def score_routing(label: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
    run = (result or {}).get("extraction") or {}
    found = sorted({f["code"] for f in run.get("findings") or []})
    expected = label["expected"]["rule_failures"]
    route = run.get("route")
    return {
        "id": label["id"],
        "expected_codes": expected,
        "found_codes": found,
        "detected": [c for c in expected if c in found],
        "false_alarms": [c for c in found if c not in expected and c not in EXTRACTION_CHECKS],
        "extraction_checks": [c for c in found if c in EXTRACTION_CHECKS],
        "must_review": label["expected"]["must_review"],
        "route": route,
    }


def summarise_routing(
    routing: list[dict[str, Any]], scored: list[dict[str, Any]]
) -> dict[str, Any]:
    critical = {s["id"]: s.get("critical_ok", True) for s in scored}
    expected = sum(len(r["expected_codes"]) for r in routing)
    detected = sum(len(r["detected"]) for r in routing)
    alarms = [c for r in routing for c in r["false_alarms"]]
    accepted = [r for r in routing if r["route"] == "auto_accept"]
    false_accepts = [r["id"] for r in accepted if r["must_review"] or not critical[r["id"]]]
    reviewed = [r for r in routing if r["route"] != "auto_accept"]
    return {
        "rule_detection": _rate(detected, expected),
        "false_alarms": {
            "count": len(alarms),
            "documents": sum(1 for r in routing if r["false_alarms"]),
            "codes": dict(sorted(Counter(alarms).items())),
        },
        "extraction_checks": dict(
            sorted(Counter(c for r in routing for c in r["extraction_checks"]).items())
        ),
        "review_rate": _rate(len(reviewed), len(routing)),
        "must_review_sent_to_review": _rate(
            sum(1 for r in reviewed if r["must_review"]),
            sum(1 for r in routing if r["must_review"]),
        ),
        "auto_accepted": len(accepted),
        "false_accepts": {
            "count": len(false_accepts),
            "ids": false_accepts,
            "rate": round(len(false_accepts) / len(accepted), 4) if accepted else None,
        },
    }


def _rate(hits: int, total: int) -> dict[str, Any]:
    return {"correct": hits, "total": total, "rate": round(hits / total, 4) if total else None}


def summarise(scored: list[dict[str, Any]]) -> dict[str, Any]:
    fields_total = [v for s in scored for v in s["fields"].values()]
    per_field: dict[str, list[bool]] = defaultdict(list)
    per_channel: dict[str, list[bool]] = defaultdict(list)
    per_type: dict[str, list[bool]] = defaultdict(list)
    for s in scored:
        for name, ok in s["fields"].items():
            per_field[f"{s['doc_type']}.{name}"].append(ok)
            per_channel[s["channel"]].append(ok)
            per_type[s["doc_type"]].append(ok)
    rows = [s["rows"] for s in scored if s["rows"]]
    matched = sum(r["matched"] for r in rows)
    predicted = sum(r["predicted"] for r in rows)
    expected = sum(r["expected"] for r in rows)
    precision = matched / predicted if predicted else 0.0
    recall = matched / expected if expected else 0.0
    critical = [s["critical_ok"] for s in scored if "critical_ok" in s]
    return {
        "documents": len(scored),
        "classification": _rate(sum(s["type_ok"] for s in scored), len(scored)),
        "fields": _rate(sum(fields_total), len(fields_total)),
        "documents_all_critical_correct": _rate(sum(critical), len(critical)),
        "line_items": {
            "matched": matched,
            "predicted": predicted,
            "expected": expected,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(2 * precision * recall / (precision + recall), 4)
            if precision + recall
            else 0.0,
        },
        "by_channel": {k: _rate(sum(v), len(v)) for k, v in sorted(per_channel.items())},
        "by_type": {k: _rate(sum(v), len(v)) for k, v in sorted(per_type.items())},
        "by_field": {k: _rate(sum(v), len(v)) for k, v in sorted(per_field.items())},
    }
