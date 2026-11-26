"""Deterministic provider without a model: a small regex extractor.

Used for tests and CI (no model server there) and as a baseline in the evaluation, to show what
plain patterns get right without an LLM. Its results are always labelled ``fixture`` and never
reported as model performance.
"""

from __future__ import annotations

import re
import time
from decimal import Decimal
from typing import Any

from app.extraction import normalize as n
from app.extraction.providers.base import ExtractionRequest, ProviderResult

_NUMBER_LABELS = (
    r"(?:invoice|credit note|receipt|rechnungs|gutschrift|policy|po)"
    r"\s*(?:no\.?|nr\.?|number|#)?\s*:?\s*"
)
_TOTAL_LABELS = (
    r"(?:total due|amount due|total|zahlbetrag|gesamtbetrag|summe|total claimed)[^\d\n]*"
)


def _first(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(1).strip() if m else None


def _empty(schema: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, prop in schema["properties"].items():
        out[key] = [] if prop.get("type") == "array" else None
    return out


def guess(text: str, schema: dict[str, Any]) -> dict[str, Any]:
    data = _empty(schema)
    lines = [
        line.strip() for line in text.splitlines() if line.strip() and not line.startswith("[page")
    ]
    order = n.day_order("USD" if "$" in text else None)
    dates = n.dates_in(text, order)
    totals = [
        n.decimal(m)
        for m in re.findall(_TOTAL_LABELS + r"([-\u2212]?[\d.,]+\d)", text, re.IGNORECASE)
    ]
    amounts = [t for t in totals if t is not None]
    number = _first(_NUMBER_LABELS + r"([A-Z0-9][A-Z0-9/\-]{2,})", text)
    vat = _first(r"\b((?:GB|DE|IE)\s?[0-9][0-9 ]{6,12}[0-9A-Z]{0,2})\b", text)
    iban = _first(r"\b([A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,4})?)\b", text)
    currency = "EUR" if "€" in text else "GBP" if "£" in text else "USD" if "$" in text else None
    candidates = {
        "invoice_number": number,
        "receipt_number": _first(r"(?:receipt|bon)\s+(\d{4,})", text),
        "po_number": _first(r"\b(?:PO number|Bestellnr\.?)\s*:?\s*([A-Z0-9][A-Z0-9\-]+)", text),
        "policy_number": _first(r"policy number\s*\n?\s*([A-Z]{2,4}-\d+-[A-Z])", text),
        "invoice_date": dates[0].isoformat() if dates else None,
        "receipt_date": dates[0].isoformat() if dates else None,
        "order_date": dates[0].isoformat() if dates else None,
        "incident_date": dates[0].isoformat() if dates else None,
        "due_date": dates[1].isoformat() if len(dates) > 1 else None,
        "vendor_name": lines[0] if lines else None,
        "merchant_name": lines[0] if lines else None,
        "vendor_tax_id": vat,
        "merchant_tax_id": vat,
        "vendor_iban": iban,
        "payout_iban": iban,
        "currency": currency,
        "total": str(max(amounts)) if amounts else None,
        "total_claimed": str(max(amounts)) if amounts else None,
    }
    for key, value in candidates.items():
        if key in data and value is not None:
            data[key] = value
    return data


class FixtureProvider:
    name = "fixture"
    model = "regex-baseline"

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        started = time.perf_counter()
        data = guess(request.document_text, request.json_schema)
        return ProviderResult(
            data={k: (str(v) if isinstance(v, Decimal) else v) for k, v in data.items()},
            provider=self.name,
            model=self.model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            input_tokens=0,
            output_tokens=0,
        )
