from __future__ import annotations

from typing import Any

import pytest

from app.extraction import schema as schemas
from app.validation import ids, rules
from app.validation.routing import decide

VENDOR = {"id": "V001", "name": "Northwind Paper Supplies Ltd", "tax_id": "GB980780684",
          "iban": "GB82WEST12345698765432", "country": "GB"}  # fmt: skip
MASTER = rules.MasterData(
    vendors=[VENDOR],
    purchase_orders={"PO-1": {"po_number": "PO-1", "lines": [
        {"description": "A4 paper", "quantity": "10", "unit_price": "24.50"}]}},
    goods_receipts={"PO-1": {"po_number": "PO-1", "lines": [
        {"description": "A4 paper", "quantity_received": "8"}]}},
    own_tax_ids={"GB123456782"},
    own_names={"ledgerlinetradingltd"},
)  # fmt: skip


def invoice(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "invoice_number": "INV-1", "invoice_date": "2026-11-02", "due_date": "2026-12-02",
        "po_number": None, "vendor_name": "Northwind Paper Supplies Ltd",
        "vendor_tax_id": "GB980780684", "vendor_iban": "GB82WEST12345698765432",
        "currency": "GBP", "subtotal": "245.00", "tax_total": "49.00", "total": "294.00",
        "line_items": [{"description": "A4 paper", "quantity": "10", "unit_price": "24.50",
                        "tax_rate": "20", "amount": "245.00"}],
        "tax_lines": [{"rate": "20", "base": "245.00", "amount": "49.00"}],
    }  # fmt: skip
    return data | changes


def codes(data: dict[str, Any], kind: str = "invoice", **kw: Any) -> list[str]:
    return sorted(f.code for f in rules.check(kind, data, MASTER, **kw))


def test_checksums() -> None:
    assert ids.gb_vat("980780684")
    assert not ids.gb_vat("980780685")
    assert ids.ie_vat("6388047V") and not ids.ie_vat("6388047W")
    assert ids.vat_id_valid("FR12345678901") is None  # no checksum known: not judged
    assert ids.iban_valid("GB82 WEST 1234 5698 7654 32")
    assert not ids.iban_valid("GB82WEST12345698765433")


def test_a_clean_invoice_has_no_findings() -> None:
    assert codes(invoice()) == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"total": "295.00"}, ["total_mismatch"]),
        ({"subtotal": "250.00", "total": "299.00"}, ["line_items_sum_mismatch"]),
        ({"tax_lines": [{"rate": "20", "base": "245.00", "amount": "50.00"}], "tax_total": "50.00",
          "total": "295.00"}, ["tax_amount_mismatch"]),
        ({"tax_total": "48.00", "total": "293.00"}, ["tax_total_mismatch"]),
        ({"tax_lines": [{"rate": "17", "base": "245.00", "amount": "41.65"}], "tax_total": "41.65",
          "total": "286.65"}, ["unknown_tax_rate"]),
        ({"due_date": "2026-10-01"}, ["due_before_issue"]),
        ({"vendor_tax_id": None}, ["missing_vendor_tax_id"]),
        ({"vendor_tax_id": "GB980780685"}, ["invalid_vendor_tax_id"]),
        ({"vendor_iban": "GB82WEST12345698765433"}, ["invalid_iban"]),
        ({"vendor_iban": "GB33BUKB20201555555555"}, ["iban_differs_from_master"]),
        ({"vendor_name": "Unknown Traders Ltd", "vendor_tax_id": "GB123456790"},
         ["invalid_vendor_tax_id", "unknown_vendor"]),
        ({"vendor_tax_id": "GB123456782"}, ["vendor_is_own_company"]),
        # Test split, run 1: our own name as the vendor, with the real vendor's VAT ID.
        ({"vendor_name": "Ledgerline Trading Ltd"}, ["vendor_is_own_company"]),
        # Test split, run 1: a single tax line read without its base is checked on the subtotal.
        ({"tax_lines": [{"rate": "20", "base": None, "amount": "54.00"}], "tax_total": "54.00",
          "total": "299.00"}, ["tax_amount_mismatch"]),
        ({"tax_lines": [{"rate": "20", "base": None, "amount": "49.00"}]}, []),
        ({"po_number": "PO-9"}, ["po_not_found"]),
    ],
)  # fmt: skip
def test_each_rule(changes: dict[str, Any], expected: list[str]) -> None:
    assert codes(invoice(**changes)) == expected


def test_purchase_order_matching() -> None:
    priced = invoice(po_number="PO-1", line_items=[
        {"description": "A4 paper", "quantity": "8", "unit_price": "25.00", "tax_rate": "20",
         "amount": "200.00"}], subtotal="200.00", tax_total="40.00", total="240.00",
        tax_lines=[{"rate": "20", "base": "200.00", "amount": "40.00"}])  # fmt: skip
    assert codes(priced) == ["po_price_mismatch"]  # 25.00 is more than 1 % above 24.50
    too_many = invoice(po_number="PO-1")  # 10 billed, 8 received
    assert codes(too_many) == ["po_quantity_mismatch"]


def test_vendor_found_by_name_despite_an_ocr_slip() -> None:
    data = invoice(vendor_tax_id=None, vendor_name="Northwind Paper Suppl1es Ltd")
    assert rules.find_vendor(data, MASTER) == VENDOR


def test_duplicates_use_the_lookup() -> None:
    seen = {("V001", "INV-1"): "DOC-1001"}
    found = rules.check("invoice", invoice(), MASTER, lambda v, n: seen.get((v, n)))
    assert [f.code for f in found] == ["duplicate_invoice"]
    assert "DOC-1001" in found[0].message
    # Credit notes are never duplicates of invoices.
    assert codes(invoice(), "credit_note") == []


def test_gross_receipts_and_claims() -> None:
    receipt = {"merchant_tax_id": "DE136695976", "currency": "EUR", "subtotal": None,
               "total": "33.69", "tax_total": "5.38",
               "line_items": [{"description": "x", "quantity": "1", "unit_price": "33.69",
                               "amount": "33.69"}],
               "tax_lines": [{"rate": "19", "base": "28.31", "amount": "5.38"}]}  # fmt: skip
    assert codes(receipt, "receipt") == []
    assert codes(receipt | {"total": "34.69"}, "receipt") == [
        "line_items_sum_mismatch", "total_mismatch",
    ]  # fmt: skip
    claim = {"total_claimed": "100.00", "payout_iban": "GB82WEST12345698765432", "signed": True,
             "line_items": [{"description": "a", "amount": "60.00"},
                            {"description": "b", "amount": "40.00"}]}  # fmt: skip
    assert codes(claim, "claim_form") == []
    assert codes(claim | {"signed": False, "total_claimed": "150.00"}, "claim_form") == [
        "missing_signature", "total_mismatch",
    ]  # fmt: skip


# --- routing ----------------------------------------------------------------------------------
def _evidence(confidence: float | None) -> dict[str, Any]:
    return {"fields": {name: {"confidence": confidence} for name in invoice()}}


def test_routing() -> None:
    schema = schemas.get("invoice")
    data = schema.normalise(invoice(), "dmy")
    accepted = decide("extracted", schema, data, _evidence(1.0), [], threshold=0.6)
    assert accepted.route == "auto_accept" and accepted.reasons == []

    low = decide("extracted", schema, data, _evidence(0.5), [], threshold=0.6)
    assert low.route == "review"
    assert "low_confidence:total" in low.reasons

    finding = rules.Finding("total_mismatch", "x")
    assert decide("extracted", schema, data, _evidence(1.0), [finding], 0.6).reasons == [
        "rule:total_mismatch"
    ]
    missing = decide("extracted", schema, data | {"total": None}, _evidence(1.0), [], 0.6)
    assert "missing:total" in missing.reasons
    assert decide("unsupported", None, {}, {}, [], 0.6).reasons == ["unsupported_type"]


def test_tax_total_without_a_breakdown() -> None:
    # No tax lines on the page: 49.00 is 20 % of 245.00, 49.50 is no UK rate of it.
    assert codes(invoice(tax_lines=[])) == []
    assert codes(invoice(tax_lines=[], tax_total="49.50", total="294.50")) == [
        "tax_amount_mismatch"
    ]


def test_purchase_order_from_our_own_company() -> None:
    po = {
        "buyer_name": "Ledgerline Trading Ltd",
        "supplier_name": "Marlow Home Retail Ltd",
        "currency": "GBP",
        "subtotal": "10.00",
        "tax_total": "2.00",
        "total": "12.00",
        "line_items": [],
        "tax_lines": [{"rate": "20", "base": "10.00", "amount": "2.00"}],
    }
    assert codes(po, "purchase_order") == ["buyer_is_own_company"]
    assert codes(po | {"buyer_name": "Marlow Home Retail Ltd"}, "purchase_order") == []
