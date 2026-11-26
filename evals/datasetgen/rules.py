"""Reference implementation of the validation rules, used only to label the dataset.

The service implements the same rule codes independently (phase 4); the benchmark compares the
service's findings with the codes computed here from the printed values. Definitions:

Amount documents (invoice, credit_note, receipt, purchase_order):
  line_amount_mismatch     a line's quantity x unit price differs from its amount (> 0.01)
  line_items_sum_mismatch  the line amounts do not add up to the subtotal (net prices) or to
                           the total (gross receipt prices) (> 0.01)
  tax_amount_mismatch      a tax line's base x rate differs from its amount (> 0.02)
  tax_total_mismatch       the tax lines do not add up to the tax total (> 0.01)
  total_mismatch           subtotal + tax total differs from the total (> 0.01); for gross
                           receipts the tax-line bases + amounts differ from the total
  unknown_tax_rate         a tax rate the vendor's country does not use
Invoices and credit notes:
  due_before_issue         the due date is before the invoice date
  missing_vendor_tax_id    no vendor VAT ID on a GB, IE or DE document
  invalid_vendor_tax_id    the vendor VAT ID fails its checksum
  invalid_iban             the vendor IBAN fails its checksum
  unknown_vendor           the vendor is not in the vendor master (by tax ID, else by name)
  iban_differs_from_master the IBAN is valid but not the one in the vendor master
  duplicate_invoice        the same vendor and invoice number were seen earlier
  po_not_found             a PO number that is not in the purchase-order master
  po_price_mismatch        a unit price more than 1 % above the PO's price for that item
  po_quantity_mismatch     a quantity above the quantity received (goods receipt)
Claim forms:
  total_mismatch           the claimed items do not add up to the total claimed (> 0.01)
  invalid_iban             the payout IBAN fails its checksum
  missing_signature        the declaration is not signed
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from datasetgen import ids
from datasetgen.locales import LOCALES

CENT = Decimal("0.01")


def q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _tax_id_valid(tax_id: str) -> bool:
    if tax_id.startswith("GB"):
        return ids.gb_vat_valid(tax_id)
    if tax_id.startswith("DE"):
        return ids.de_vat_valid(tax_id)
    if tax_id.startswith("IE"):
        return ids.ie_vat_valid(tax_id)
    return True


def amount_rules(doc: dict[str, Any]) -> list[str]:
    f = doc["fields"]
    found: list[str] = []
    lines = doc.get("line_items", [])
    gross = doc.get("prices_include_tax", False)
    if any(
        abs(q(_d(li["quantity"]) * _d(li["unit_price"])) - _d(li["amount"])) > CENT for li in lines
    ):
        found.append("line_amount_mismatch")
    line_sum = sum((_d(li["amount"]) for li in lines), Decimal(0))
    target = _d(f["total"]) if gross else _d(f["subtotal"])
    if lines and abs(line_sum - target) > CENT:
        found.append("line_items_sum_mismatch")
    tax_lines = doc.get("tax_lines", [])
    if any(
        abs(q(_d(t["base"]) * _d(t["rate"]) / 100) - _d(t["amount"])) > Decimal("0.02")
        for t in tax_lines
    ):
        found.append("tax_amount_mismatch")
    if tax_lines and abs(sum(_d(t["amount"]) for t in tax_lines) - _d(f["tax_total"])) > CENT:
        found.append("tax_total_mismatch")
    if gross:
        if (
            tax_lines
            and abs(sum(_d(t["base"]) + _d(t["amount"]) for t in tax_lines) - _d(f["total"])) > CENT
        ):
            found.append("total_mismatch")
    elif abs(_d(f["subtotal"]) + _d(f["tax_total"]) - _d(f["total"])) > CENT:
        found.append("total_mismatch")
    rates = set(LOCALES[doc["locale"]].tax_rates)
    if any(_d(t["rate"]) not in rates for t in tax_lines):
        found.append("unknown_tax_rate")
    return found


def invoice_rules(
    doc: dict[str, Any],
    master: dict[str, Any],
    seen: set[tuple[str, str]],
) -> list[str]:
    f = doc["fields"]
    found = amount_rules(doc)
    if f.get("due_date") and f["due_date"] < f["invoice_date"]:
        found.append("due_before_issue")
    vendor = None
    tax_id = f.get("vendor_tax_id")
    if doc["locale"] in ("en-GB", "en-IE", "de-DE"):
        if not tax_id:
            found.append("missing_vendor_tax_id")
        elif not _tax_id_valid(tax_id):
            found.append("invalid_vendor_tax_id")
    vendors = master["vendors"]
    if tax_id:
        vendor = next((v for v in vendors if v["tax_id"] == tax_id), None)
    if vendor is None:
        vendor = next((v for v in vendors if v["name"].lower() == f["vendor_name"].lower()), None)
    if vendor is None:
        found.append("unknown_vendor")
    iban = f.get("vendor_iban")
    if iban:
        if not ids.iban_valid(iban):
            found.append("invalid_iban")
        elif vendor is not None and vendor.get("iban") and vendor["iban"] != iban:
            found.append("iban_differs_from_master")
    key = (f["vendor_name"].lower(), f["invoice_number"])
    if doc["doc_type"] == "invoice":
        if key in seen:
            found.append("duplicate_invoice")
        seen.add(key)
    po_number = f.get("po_number")
    if po_number and doc["doc_type"] == "invoice":
        po = next((p for p in master["purchase_orders"] if p["po_number"] == po_number), None)
        if po is None:
            found.append("po_not_found")
        else:
            by_desc = {li["description"]: li for li in po["lines"]}
            received = {
                r["description"]: _d(r["quantity_received"])
                for r in next(
                    (g["lines"] for g in master["goods_receipts"] if g["po_number"] == po_number),
                    [],
                )
            }
            for li in doc["line_items"]:
                ordered = by_desc.get(li["description"])
                if ordered is None:
                    continue
                if _d(li["unit_price"]) > _d(ordered["unit_price"]) * Decimal("1.01"):
                    found.append("po_price_mismatch")
                    break
            for li in doc["line_items"]:
                got = received.get(li["description"])
                if got is not None and _d(li["quantity"]) > got:
                    found.append("po_quantity_mismatch")
                    break
    return found


def claim_rules(doc: dict[str, Any]) -> list[str]:
    f = doc["fields"]
    found = []
    total = sum((_d(i["amount"]) for i in doc["line_items"]), Decimal(0))
    if abs(total - _d(f["total_claimed"])) > CENT:
        found.append("total_mismatch")
    if f.get("payout_iban") and not ids.iban_valid(f["payout_iban"]):
        found.append("invalid_iban")
    if not f.get("signed"):
        found.append("missing_signature")
    return found


def expected_failures(
    doc: dict[str, Any], master: dict[str, Any], seen: set[tuple[str, str]]
) -> list[str]:
    kind = doc["doc_type"]
    if kind in ("invoice", "credit_note"):
        return sorted(set(invoice_rules(doc, master, seen)))
    if kind in ("receipt", "purchase_order"):
        return sorted(set(amount_rules(doc)))
    if kind == "claim_form":
        return sorted(set(claim_rules(doc)))
    return []
