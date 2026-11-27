"""Validation rules on extracted (canonical) values.

The rule codes and their definitions are the contract in ``evals/datasetgen/rules.py``; this
is the service's own implementation. On top of the contract the service checks two things the
dataset does not seed: ``vendor_is_own_company`` (the vendor's VAT ID or name is one of the
buyer's own) and ``buyer_is_own_company`` (a purchase order "from" one of the buyer's own
companies): signs that the parties were swapped.

Rules never change the data. Each finding names the fields it concerns, so the review screen
can point at them.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from typing import Any

from app.validation import ids

CENT = Decimal("0.01")
TAX_TOLERANCE = Decimal("0.02")
PO_PRICE_TOLERANCE = Decimal("1.01")
VAT_RATES = {
    "GB": {Decimal("20"), Decimal("5"), Decimal("0")},
    "DE": {Decimal("19"), Decimal("7"), Decimal("0")},
    "IE": {Decimal("23"), Decimal("13.5"), Decimal("9"), Decimal("4.8"), Decimal("0")},
}
VAT_COUNTRIES = set(VAT_RATES)


@dataclass(frozen=True)
class Finding:
    code: str
    message: str
    fields: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "fields": list(self.fields)}


@dataclass
class MasterData:
    vendors: list[dict[str, Any]] = field(default_factory=list)
    purchase_orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    goods_receipts: dict[str, dict[str, Any]] = field(default_factory=dict)
    own_tax_ids: set[str] = field(default_factory=set)
    own_names: set[str] = field(default_factory=set)  # folded names of the buyer's companies


# Looks up an earlier document with the same vendor and number; returns its reference or None.
DuplicateLookup = Callable[[str, str], str | None]


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _d(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except ArithmeticError:
        return None


def q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def find_vendor(data: dict[str, Any], master: MasterData) -> dict[str, Any] | None:
    """By VAT ID first, then by name (letters and digits only; a close match tolerates an OCR
    error in the name)."""
    tax_id = data.get("vendor_tax_id")
    if tax_id:
        for vendor in master.vendors:
            if vendor.get("tax_id") == tax_id:
                return vendor
    name = fold(data.get("vendor_name") or "")
    if not name:
        return None
    best, best_ratio = None, 0.0
    for vendor in master.vendors:
        candidate = fold(vendor.get("name", ""))
        if candidate == name:
            return vendor
        ratio = SequenceMatcher(None, candidate, name).ratio()
        if ratio > best_ratio:
            best, best_ratio = vendor, ratio
    return best if best_ratio >= 0.92 else None


def country(data: dict[str, Any], vendor: dict[str, Any] | None) -> str | None:
    """The vendor's country: from the vendor master, the VAT ID prefix, or the currency."""
    if vendor and vendor.get("country"):
        return str(vendor["country"])
    tax_id = data.get("vendor_tax_id") or data.get("merchant_tax_id") or ""
    if tax_id[:2] in VAT_COUNTRIES:
        return tax_id[:2]
    return {"GBP": "GB", "USD": "US"}.get(data.get("currency") or "")


def amount_rules(data: dict[str, Any], kind: str, land: str | None) -> list[Finding]:
    found: list[Finding] = []
    lines = data.get("line_items") or []
    taxes = data.get("tax_lines") or []
    total, subtotal, tax_total = (
        _d(data.get("total")),
        _d(data.get("subtotal")),
        _d(data.get("tax_total")),
    )
    # Receipts that print no subtotal show gross prices (VAT included).
    gross = kind == "receipt" and subtotal is None
    for i, line in enumerate(lines):
        qty, price, amount = (
            _d(line.get("quantity")),
            _d(line.get("unit_price")),
            _d(line.get("amount")),
        )
        if (
            qty is not None
            and price is not None
            and amount is not None
            and abs(q(qty * price) - amount) > CENT
        ):
            found.append(
                Finding(
                    "line_amount_mismatch",
                    f"Line {i + 1}: {qty} x {price} is not {amount}",
                    (f"line_items.{i}.amount",),
                )
            )
            break
    amounts = [_d(line.get("amount")) for line in lines]
    target = total if gross else subtotal
    if lines and target is not None and all(a is not None for a in amounts):
        line_sum = sum((a for a in amounts if a is not None), Decimal(0))
        if abs(line_sum - target) > CENT:
            name = "total" if gross else "subtotal"
            found.append(
                Finding(
                    "line_items_sum_mismatch",
                    f"The lines add up to {line_sum}, the {name} is {target}",
                    (name,),
                )
            )
    for i, tax in enumerate(taxes):
        rate, base, amount = _d(tax.get("rate")), _d(tax.get("base")), _d(tax.get("amount"))
        if base is None and len(taxes) == 1 and not gross:
            base = subtotal  # one rate and no base read: it is the rate of the whole net amount
        if (
            rate is not None
            and base is not None
            and amount is not None
            and abs(q(base * rate / 100) - amount) > TAX_TOLERANCE
        ):
            found.append(
                Finding(
                    "tax_amount_mismatch",
                    f"{rate} % of {base} is not {amount}",
                    (f"tax_lines.{i}.amount",),
                )
            )
            break
    tax_amounts = [_d(t.get("amount")) for t in taxes]
    if (
        taxes
        and tax_total is not None
        and all(a is not None for a in tax_amounts)
        and abs(sum((a for a in tax_amounts if a is not None), Decimal(0)) - tax_total) > CENT
    ):
        found.append(
            Finding(
                "tax_total_mismatch",
                "The tax lines do not add up to the tax total",
                ("tax_total",),
            )
        )
    if gross:
        parts = [(_d(t.get("base")), _d(t.get("amount"))) for t in taxes]
        if taxes and total is not None and all(b is not None and a is not None for b, a in parts):
            gross_sum = sum(
                (b + a for b, a in parts if b is not None and a is not None), Decimal(0)
            )
            if abs(gross_sum - total) > CENT:
                found.append(
                    Finding("total_mismatch", "Net and tax do not add up to the total", ("total",))
                )
    elif (
        subtotal is not None
        and tax_total is not None
        and total is not None
        and abs(subtotal + tax_total - total) > CENT
    ):
        found.append(
            Finding("total_mismatch", f"{subtotal} + {tax_total} is not {total}", ("total",))
        )
    rates = VAT_RATES.get(land or "")
    if rates is None and land is None and data.get("currency") == "EUR":
        rates = VAT_RATES["DE"] | VAT_RATES["IE"]
    if rates is not None:
        for i, tax in enumerate(taxes):
            rate = _d(tax.get("rate"))
            if rate is not None and rate not in rates:
                found.append(
                    Finding(
                        "unknown_tax_rate",
                        f"{rate} % is not a rate of {land}",
                        (f"tax_lines.{i}.rate",),
                    )
                )
                break
        if (
            not taxes
            and subtotal is not None
            and tax_total is not None
            and subtotal > 0
            and (not any(abs(q(subtotal * r / 100) - tax_total) <= TAX_TOLERANCE for r in rates))
        ):
            # No breakdown on the page: the tax total must still be one of the country's rates
            # of the subtotal.
            found.append(
                Finding(
                    "tax_amount_mismatch",
                    f"{tax_total} is not a {land or 'local'} VAT rate of {subtotal}",
                    ("tax_total",),
                )
            )
    return found


def _po_rules(data: dict[str, Any], master: MasterData) -> list[Finding]:
    number = data.get("po_number")
    if not number:
        return []
    po = master.purchase_orders.get(number)
    if po is None:
        return [Finding("po_not_found", f"Purchase order {number} is not known", ("po_number",))]
    found: list[Finding] = []
    ordered = {fold(li["description"]): li for li in po.get("lines", [])}
    receipt = master.goods_receipts.get(number) or {}
    received = {fold(li["description"]): _d(li.get("quantity_received"))
                for li in receipt.get("lines", [])}  # fmt: skip
    for i, line in enumerate(data.get("line_items") or []):
        key = fold(line.get("description") or "")
        order_line = ordered.get(key)
        price, ordered_price = _d(line.get("unit_price")), _d((order_line or {}).get("unit_price"))
        if (
            price is not None
            and ordered_price is not None
            and price > ordered_price * PO_PRICE_TOLERANCE
        ):
            found.append(
                Finding(
                    "po_price_mismatch",
                    f"Line {i + 1}: {price} is above the PO price {ordered_price}",
                    (f"line_items.{i}.unit_price",),
                )
            )
            break
    for i, line in enumerate(data.get("line_items") or []):
        got = received.get(fold(line.get("description") or ""))
        qty = _d(line.get("quantity"))
        if got is not None and qty is not None and qty > got:
            found.append(
                Finding(
                    "po_quantity_mismatch",
                    f"Line {i + 1}: {qty} billed, {got} received",
                    (f"line_items.{i}.quantity",),
                )
            )
            break
    return found


def invoice_rules(
    data: dict[str, Any], kind: str, master: MasterData, duplicate: DuplicateLookup
) -> list[Finding]:
    vendor = find_vendor(data, master)
    land = country(data, vendor)
    found = amount_rules(data, kind, land)
    if (
        data.get("due_date")
        and data.get("invoice_date")
        and data["due_date"] < data["invoice_date"]
    ):
        found.append(
            Finding(
                "due_before_issue",
                "The due date is before the invoice date",
                ("due_date", "invoice_date"),
            )
        )
    tax_id = data.get("vendor_tax_id")
    vat_required = land in VAT_COUNTRIES or (land is None and data.get("currency") == "EUR")
    if not tax_id and vat_required:
        found.append(
            Finding("missing_vendor_tax_id", "No vendor VAT ID on the document", ("vendor_tax_id",))
        )
    elif tax_id and ids.vat_id_valid(tax_id) is False:
        found.append(
            Finding("invalid_vendor_tax_id", f"{tax_id} fails its checksum", ("vendor_tax_id",))
        )
    if (tax_id and tax_id in master.own_tax_ids) or fold(
        data.get("vendor_name") or ""
    ) in master.own_names:
        found.append(
            Finding(
                "vendor_is_own_company",
                "The vendor is one of our own companies: vendor and customer swapped?",
                ("vendor_tax_id", "vendor_name"),
            )
        )
    if vendor is None:
        found.append(
            Finding(
                "unknown_vendor",
                "The vendor is not in the vendor master",
                ("vendor_name", "vendor_tax_id"),
            )
        )
    iban = data.get("vendor_iban")
    if iban:
        if not ids.iban_valid(iban):
            found.append(Finding("invalid_iban", f"{iban} fails its checksum", ("vendor_iban",)))
        elif vendor is not None and vendor.get("iban") and vendor["iban"] != iban:
            found.append(
                Finding(
                    "iban_differs_from_master",
                    "Valid IBAN, but not the vendor's account in the master data",
                    ("vendor_iban",),
                )
            )
    if kind == "invoice":
        number = data.get("invoice_number")
        if number:
            key = vendor["id"] if vendor else fold(data.get("vendor_name") or "")
            earlier = duplicate(str(key), number)
            if earlier:
                found.append(
                    Finding(
                        "duplicate_invoice",
                        f"The same invoice was received before ({earlier})",
                        ("invoice_number",),
                    )
                )
        found += _po_rules(data, master)
    return found


def claim_rules(data: dict[str, Any]) -> list[Finding]:
    found = []
    amounts = [_d(item.get("amount")) for item in data.get("line_items") or []]
    total = _d(data.get("total_claimed"))
    if (
        amounts
        and total is not None
        and all(a is not None for a in amounts)
        and abs(sum((a for a in amounts if a is not None), Decimal(0)) - total) > CENT
    ):
        found.append(
            Finding(
                "total_mismatch",
                "The claimed items do not add up to the total",
                ("total_claimed",),
            )
        )
    iban = data.get("payout_iban")
    if iban and not ids.iban_valid(iban):
        found.append(Finding("invalid_iban", f"{iban} fails its checksum", ("payout_iban",)))
    if data.get("signed") is not True:
        found.append(Finding("missing_signature", "The declaration is not signed", ("signed",)))
    return found


def check(
    kind: str,
    data: dict[str, Any],
    master: MasterData,
    duplicate: DuplicateLookup = lambda _vendor, _number: None,
) -> list[Finding]:
    if kind in ("invoice", "credit_note"):
        return invoice_rules(data, kind, master, duplicate)
    if kind == "receipt":
        land = (data.get("merchant_tax_id") or "")[:2] or {"GBP": "GB"}.get(
            data.get("currency") or ""
        )
        return amount_rules(data, kind, land if land in VAT_COUNTRIES else None)
    if kind == "purchase_order":
        found = amount_rules(data, kind, {"GBP": "GB"}.get(data.get("currency") or ""))
        if fold(data.get("buyer_name") or "") in master.own_names:
            found.append(
                Finding(
                    "buyer_is_own_company",
                    "The buyer is one of our own companies: buyer and supplier swapped?",
                    ("buyer_name", "supplier_name"),
                )
            )
        return found
    if kind == "claim_form":
        return claim_rules(data)
    return []
