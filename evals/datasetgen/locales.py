"""Locale conventions for the printed documents: numbers, dates, currencies, labels, tax rates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_MONTHS_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]  # fmt: skip
_MONTHS_DE = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]  # fmt: skip


@dataclass(frozen=True)
class Locale:
    code: str
    country: str
    currency: str
    symbol: str
    decimal_sep: str
    group_sep: str
    symbol_after: bool
    # Tax rates in percent: standard, reduced, zero. US: one sales-tax rate per document.
    tax_rates: tuple[Decimal, ...]
    tax_label: str
    page: str  # A4 | Letter
    labels: dict[str, str]
    date_styles: tuple[str, ...]

    def money(self, amount: Decimal, *, symbol: bool = True) -> str:
        sign = "-" if amount < 0 else ""
        whole, frac = f"{abs(amount):.2f}".split(".")
        groups = []
        while whole:
            groups.insert(0, whole[-3:])
            whole = whole[:-3]
        text = self.group_sep.join(groups) + self.decimal_sep + frac
        if not symbol:
            return sign + text
        if self.symbol_after:
            return f"{sign}{text} {self.symbol}"
        return f"{sign}{self.symbol}{text}"

    def number(self, value: Decimal) -> str:
        """Quantities: no trailing zeros, the locale's decimal separator."""
        text = format(value.normalize(), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text.replace(".", self.decimal_sep)

    def percent(self, rate: Decimal) -> str:
        return self.number(rate) + " %" if self.code == "de-DE" else self.number(rate) + "%"

    def date(self, value: date, style: str) -> str:
        if style == "numeric":
            if self.code == "en-US":
                return f"{value.month:02d}/{value.day:02d}/{value.year}"
            if self.code == "de-DE":
                return f"{value.day:02d}.{value.month:02d}.{value.year}"
            return f"{value.day:02d}/{value.month:02d}/{value.year}"
        if style == "iso":
            return value.isoformat()
        if self.code == "de-DE":
            return f"{value.day}. {_MONTHS_DE[value.month - 1]} {value.year}"
        if self.code == "en-US":
            return f"{_MONTHS_EN[value.month - 1][:3]} {value.day}, {value.year}"
        return f"{value.day} {_MONTHS_EN[value.month - 1]} {value.year}"


_EN = {
    "invoice": "Invoice",
    "tax_invoice": "Tax Invoice",
    "credit_note": "Credit Note",
    "invoice_no": "Invoice No.",
    "credit_no": "Credit Note No.",
    "invoice_date": "Invoice date",
    "due_date": "Due date",
    "po": "PO number",
    "customer": "Bill to",
    "description": "Description",
    "qty": "Qty",
    "unit_price": "Unit price",
    "amount": "Amount",
    "subtotal": "Subtotal",
    "total": "Total",
    "total_due": "Total due",
    "vat_id": "VAT No.",
    "terms": "Payment terms",
    "net_days": "Net {days} days",
    "bank": "Bank details",
    "iban": "IBAN",
    "notes": "Notes",
    "page": "Page",
    "of": "of",
    "thank_you": "Thank you for your business.",
    "receipt": "Receipt",
    "refers_to": "Refers to invoice",
    "purchase_order": "Purchase Order",
    "order_date": "Order date",
    "delivery_date": "Delivery date",
    "supplier": "Supplier",
    "ship_to": "Deliver to",
    "delivery_note": "Delivery Note",
    "reminder": "Payment reminder",
}
_DE = {
    "invoice": "Rechnung",
    "tax_invoice": "Rechnung",
    "credit_note": "Gutschrift",
    "invoice_no": "Rechnungsnr.",
    "credit_no": "Gutschriftnr.",
    "invoice_date": "Rechnungsdatum",
    "due_date": "Fällig am",
    "po": "Bestellnr.",
    "customer": "Rechnungsempfänger",
    "description": "Bezeichnung",
    "qty": "Menge",
    "unit_price": "Einzelpreis",
    "amount": "Betrag",
    "subtotal": "Nettobetrag",
    "total": "Gesamtbetrag",
    "total_due": "Zahlbetrag",
    "vat_id": "USt-IdNr.",
    "terms": "Zahlungsziel",
    "net_days": "{days} Tage netto",
    "bank": "Bankverbindung",
    "iban": "IBAN",
    "notes": "Hinweise",
    "page": "Seite",
    "of": "von",
    "thank_you": "Vielen Dank für Ihren Auftrag.",
    "receipt": "Kassenbon",
    "refers_to": "Bezieht sich auf Rechnung",
    "purchase_order": "Bestellung",
    "order_date": "Bestelldatum",
    "delivery_date": "Liefertermin",
    "supplier": "Lieferant",
    "ship_to": "Lieferanschrift",
    "delivery_note": "Lieferschein",
    "reminder": "Zahlungserinnerung",
}

LOCALES: dict[str, Locale] = {
    "en-GB": Locale(
        "en-GB", "GB", "GBP", "£", ".", ",", False,
        (Decimal("20"), Decimal("5"), Decimal("0")), "VAT", "A4", _EN, ("numeric", "long"),
    ),
    "en-IE": Locale(
        "en-IE", "IE", "EUR", "€", ".", ",", False,
        (Decimal("23"), Decimal("13.5"), Decimal("0")), "VAT", "A4", _EN, ("numeric", "long"),
    ),
    "de-DE": Locale(
        "de-DE", "DE", "EUR", "€", ",", ".", True,
        (Decimal("19"), Decimal("7"), Decimal("0")), "MwSt.", "A4", _DE, ("numeric", "long"),
    ),
    "en-US": Locale(
        "en-US", "US", "USD", "$", ".", ",", False,
        (Decimal("8.875"), Decimal("6.25"), Decimal("7")), "Sales tax", "Letter", _EN,
        ("numeric", "long"),
    ),
}  # fmt: skip
