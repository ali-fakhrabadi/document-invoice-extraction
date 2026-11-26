"""Export formats: the JSON document envelope (also the webhook body) and CSV.

CSV cells that a spreadsheet would run as a formula (starting with ``=``, ``+``, ``-``, ``@``,
tab or carriage return) are prefixed with an apostrophe; extracted text comes from documents
anyone could have written.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

from app.db.models import Document, Extraction

HEADER_COLUMNS = [
    "reference", "document_type", "status", "invoice_number", "invoice_date", "due_date",
    "po_number", "vendor_name", "vendor_tax_id", "vendor_iban", "customer_name", "currency",
    "subtotal", "tax_total", "total", "findings", "extracted_by", "extraction_version",
]  # fmt: skip
LINE_COLUMNS = [
    "reference", "invoice_number", "vendor_name", "line", "description", "quantity",
    "unit_price", "tax_rate", "amount",
]  # fmt: skip
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def envelope(document: Document, run: Extraction) -> dict[str, Any]:
    return {
        "event": "document.accepted",
        "document": {
            "id": str(document.id),
            "reference": document.display_reference,
            "type": run.doc_type,
            "status": document.status.value,
            "sha256": document.sha256,
            "original_filename": document.original_filename,
            "pages": document.page_count,
        },
        "data": run.data,
        "validation": {
            "findings": run.findings or [],
            "route": run.route,
            "reasons": run.reasons or [],
        },
        "provenance": {
            "extraction_version": run.version,
            "provider": run.provider,
            "model": run.model,
            "reviewed": run.provider == "review",
            "created_at": run.created_at.isoformat(),
        },
    }


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_START) and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _write(columns: list[str], rows: Iterable[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(c)) for c in columns])
    return out.getvalue()


def headers_csv(pairs: Iterable[tuple[Document, Extraction]]) -> str:
    rows = []
    for document, run in pairs:
        data = run.data or {}
        rows.append(
            {
                **{c: data.get(c) for c in HEADER_COLUMNS},
                "reference": document.display_reference,
                "document_type": run.doc_type,
                "status": document.status.value,
                "findings": " ".join(f["code"] for f in run.findings or []),
                "extracted_by": f"{run.provider}/{run.model}",
                "extraction_version": run.version,
            }
        )
    return _write(HEADER_COLUMNS, rows)


def lines_csv(pairs: Iterable[tuple[Document, Extraction]]) -> str:
    rows = []
    for document, run in pairs:
        data = run.data or {}
        for i, line in enumerate(data.get("line_items") or [], start=1):
            rows.append(
                {
                    **line,
                    "reference": document.display_reference,
                    "invoice_number": data.get("invoice_number"),
                    "vendor_name": data.get("vendor_name"),
                    "line": i,
                }
            )
    return _write(LINE_COLUMNS, rows)
