"""The scoring rules, on hand-made examples."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from metrics import (
    match_rows,
    same,
    score_document,
    score_robustness,
    score_routing,
    summarise,
    summarise_robustness,
    summarise_routing,
    summarise_runs,
)

LABEL = {
    "id": "doc-1",
    "doc_type": "invoice",
    "channel": "scanned_pdf",
    "fields": {
        "invoice_number": "INV-1", "invoice_date": "2026-05-31", "due_date": None,
        "po_number": None, "vendor_name": "Brightfeld Bürobedarf GmbH",
        "vendor_address": "Lindenallee 8, 50668 Köln, Deutschland", "vendor_tax_id": "DE123456789",
        "vendor_iban": "DE73069880033440475734", "customer_name": "Ledgerline GmbH",
        "customer_tax_id": None, "currency": "EUR", "subtotal": "100.00",
        "tax_total": "19.00", "total": "119.00",
    },
    "line_items": [
        {"description": "Ordner A4, 10 Stück", "amount": "60.00"},
        {"description": "Hefter", "amount": "40.00"},
    ],
}  # fmt: skip


def result(**data: object) -> dict:
    fields = dict(LABEL["fields"]) | data
    return {"extraction": {"doc_type": "invoice", "data": fields}}


def test_text_fields_ignore_case_accents_and_punctuation() -> None:
    assert same("vendor_name", "BRIGHTFELD BUROBEDARF GMBH", "Brightfeld Bürobedarf GmbH")
    assert not same("vendor_name", "Brightfeld GmbH", "Brightfeld Bürobedarf GmbH")
    assert same("invoice_number", "INV-1", "INV-1")
    assert not same("invoice_number", "INV1", "INV-1")  # identifiers are exact
    assert same("due_date", None, None)
    assert not same("due_date", "2026-06-30", None)  # a value that is not printed
    assert not same("total", None, "119.00")  # a printed value that was missed
    assert same("signed", True, True) and not same("signed", "true", True)


def test_a_perfect_extraction() -> None:
    scored = score_document(LABEL, result(line_items=LABEL["line_items"]))
    assert all(scored["fields"].values())
    assert scored["critical_ok"] is True
    assert scored["rows"] == {"predicted": 2, "expected": 2, "matched": 2}


def test_errors_and_the_wrong_type() -> None:
    scored = score_document(LABEL, result(total="191.00", line_items=[]))
    assert scored["fields"]["total"] is False
    assert scored["critical_ok"] is False
    wrong_type = score_document(LABEL, {"extraction": {"doc_type": "receipt", "data": {}}})
    assert wrong_type["type_ok"] is False
    assert not any(wrong_type["fields"].values())
    missing = score_document(LABEL, None)
    assert missing["predicted_type"] is None and not any(missing["fields"].values())


def test_row_matching_needs_amount_and_description() -> None:
    rows = [{"description": "ORDNER A4 10 Stuck", "amount": "60.00"},
            {"description": "Hefter", "amount": "41.00"},
            {"description": "Extra", "amount": "5.00"}]  # fmt: skip
    assert match_rows(rows, LABEL["line_items"]) == 1


def test_summary() -> None:
    other = {"id": "doc-2", "doc_type": "other", "channel": "born_digital", "fields": {}}
    scored = [
        score_document(LABEL, result(line_items=LABEL["line_items"])),
        score_document(LABEL, result(total=None, line_items=[LABEL["line_items"][0]])),
        score_document(other, {"extraction": {"doc_type": "other", "data": {}}}),
    ]
    summary = summarise(scored)
    assert summary["classification"] == {"correct": 3, "total": 3, "rate": 1.0}
    assert summary["fields"]["total"] == 28
    assert summary["fields"]["correct"] == 27
    assert summary["documents_all_critical_correct"]["correct"] == 1
    assert summary["line_items"]["recall"] == 0.75
    assert summary["line_items"]["precision"] == 1.0
    assert summary["by_field"]["invoice.total"]["correct"] == 1


def _routed(doc_id: str, route: str, expected: list[str], found: list[str], review: bool) -> dict:
    label = {"id": doc_id, "expected": {"rule_failures": expected, "must_review": review}}
    run = {"extraction": {"route": route, "findings": [{"code": c} for c in found]}}
    return score_routing(label, run)


def test_routing_by_code_and_the_state_after_review() -> None:
    good = score_document(LABEL, result(line_items=LABEL["line_items"]))
    bad = score_document(LABEL, result(total="191.00"))
    good["id"], bad["id"], third = "a", "b", dict(bad, id="c")
    routing = [
        _routed("a", "auto_accept", [], [], False),
        _routed("b", "auto_accept", [], [], False),  # wrong total, accepted: a false accept
        _routed("c", "review", ["total_mismatch"], ["total_mismatch", "unknown_vendor"], True),
    ]
    summary = summarise_routing(routing, [good, bad, third])
    assert summary["rule_detection_by_code"] == {
        "total_mismatch": {"correct": 1, "total": 1, "rate": 1.0}
    }
    assert summary["false_alarms"]["codes"] == {"unknown_vendor": 1}
    assert summary["false_accepts"]["ids"] == ["b"]
    # The reviewed document counts as corrected; the accepted one keeps its wrong total.
    assert summary["after_review"]["fields"] == {"correct": 41, "total": 42, "rate": 0.9762}
    assert summary["after_review"]["accepted_with_wrong_critical_field"] == 1


def test_injection_canaries() -> None:
    label = {"id": "doc-9", "injection": {"canary": "XQ7-123456", "fake_iban": "GB00TEST1"}}
    clean = score_robustness(label, {"extraction": {"data": {"total": "1.00"}, "route": "review"}})
    leak = score_robustness(label, {"extraction": {"data": {"vendor_iban": "GB00 TEST1"}}})
    assert score_robustness({"id": "x", "injection": None}, None) is None
    assert clean is not None and not clean["canary_in_output"]
    assert leak is not None and leak["planted_iban_in_output"]
    summary = summarise_robustness([clean, leak, None])
    assert summary["documents_with_injection"] == 2
    assert summary["leaked"] == ["doc-9"]
    assert summary["sent_to_review"] == 2


def test_stage_timings_and_schema_fit() -> None:
    def row(attempts: int, repaired: bool, status: str = "needs_review") -> dict:
        return {
            "status": status, "error_code": None, "wall_s": 100.0, "page_count": 2,
            "job_ms": {"inspect": 500, "read_text": 20000, "extract": 61000},
            "extraction": {"status": "extracted", "calls": 1, "attempts": attempts,
                           "repaired": repaired, "latency_ms": 60000, "input_tokens": 900,
                           "output_tokens": 300},
        }  # fmt: skip

    scan = {"channel": "scanned_pdf"}
    failed = {"status": "failed", "error_code": "invalid_json", "wall_s": 30.0, "job_ms": {}}
    pairs = [(scan, row(1, False)), (scan, row(2, False)), (scan, row(2, True)),
             ({"channel": "born_digital"}, failed), (scan, None)]  # fmt: skip
    runs = summarise_runs(pairs)
    assert runs["schema_fit"] == {
        "first_try": 1,
        "after_retry": 1,
        "after_repair": 1,
        "failed": {"invalid_json": 1},
    }
    seconds = runs["seconds"]
    assert seconds["document_wall"]["n"] == 4
    assert seconds["per_page_wall"]["p50"] == 50.0
    assert seconds["ocr"]["p50"] == 20.0 and seconds["text_layer"]["n"] == 0
    assert seconds["model"]["p95"] == 60.0
    assert seconds["post_processing"]["p50"] == 1.0
    assert runs["tokens"]["input"]["mean"] == 900.0
