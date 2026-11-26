"""The scoring rules, on hand-made examples."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from metrics import match_rows, same, score_document, summarise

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
