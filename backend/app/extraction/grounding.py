"""Evidence: where on the page each extracted value is printed.

A value counts as grounded when the page text contains it: the same amount in any printed form
(``1,234.50`` / ``1.234,50 €``), the same date in any supported format, the same identifier
ignoring spaces and dashes, or text that matches closely. The evidence (page, line, box, OCR
confidence) is shown to reviewers. An ungrounded value was not found in the document: it may
come from an OCR error, or the model may have made it up. Phase 4 combines these signals with
the validation rules into the review decision.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from app.extraction import normalize as n
from app.extraction.schema import DocumentSchema, FieldSpec

_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


@dataclass(frozen=True)
class PageLine:
    page: int
    index: int
    text: str
    bbox: tuple[float, float, float, float]
    conf: float


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _evidence(line: PageLine, score: float) -> dict[str, Any]:
    return {
        "page": line.page,
        "line": line.index,
        "text": line.text,
        "bbox": list(line.bbox),
        "ocr_conf": line.conf,
        "score": round(score, 3),
    }


class Grounder:
    def __init__(self, pages: list[dict[str, Any]], order: n.DayOrder):
        self.order = order
        self.lines = [
            PageLine(p["page_no"], i, line["text"], tuple(line["bbox"]), float(line["conf"]))
            for p in pages
            for i, line in enumerate(p["lines"])
        ]
        self._numbers = [n.numbers_in(line.text) for line in self.lines]
        self._dates = [set(n.dates_in(line.text, order)) for line in self.lines]
        self._folded = [_fold(line.text) for line in self.lines]
        self._compact = [n.compact(line.text) or "" for line in self.lines]

    def number(self, value: Decimal) -> dict[str, Any] | None:
        for line, numbers in zip(self.lines, self._numbers, strict=True):
            if value in numbers or -value in numbers:
                return _evidence(line, 1.0)
        return None

    def date(self, value: date) -> dict[str, Any] | None:
        for line, dates in zip(self.lines, self._dates, strict=True):
            if value in dates:
                return _evidence(line, 1.0)
        return None

    def identifier(self, value: str) -> dict[str, Any] | None:
        target = n.compact(value) or ""
        if not target:
            return None
        for i, line in enumerate(self.lines):
            if target in self._compact[i]:
                return _evidence(line, 1.0)
        # Values printed across two lines (a long IBAN, a wrapped number).
        for i in range(len(self.lines) - 1):
            if target in self._compact[i] + self._compact[i + 1]:
                return _evidence(self.lines[i], 0.9)
        return None

    def text(self, value: str) -> dict[str, Any] | None:
        target = _fold(value)
        if not target:
            return None
        best: tuple[float, int] = (0.0, -1)
        for i in range(len(self.lines)):
            window = ""
            for j in range(i, min(i + 4, len(self.lines))):
                window += self._folded[j]
                if target in window:
                    return _evidence(self.lines[i], 1.0)
            ratio = SequenceMatcher(
                None, target, self._folded[i], autojunk=False
            ).find_longest_match(0, len(target), 0, len(self._folded[i])).size / len(target)
            if ratio > best[0]:
                best = (ratio, i)
        if best[0] >= 0.85:
            return _evidence(self.lines[best[1]], best[0])
        return None

    def field(self, spec: FieldSpec, value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        kind = spec.type
        if kind in ("money", "decimal", "percent"):
            return self.number(Decimal(value))
        if kind == "date":
            return self.date(date.fromisoformat(value))
        if kind in ("identifier", "tax_id", "iban", "time", "last4"):
            return self.identifier(str(value))
        if kind == "currency":
            symbol = _SYMBOLS.get(str(value))
            for line in self.lines:
                if str(value) in line.text or (symbol and symbol in line.text):
                    return _evidence(line, 1.0)
            return None
        if kind in ("boolean", "enum"):
            return None
        return self.text(str(value))


def confidence(evidence: dict[str, Any] | None, groundable: bool) -> float | None:
    """Provisional field confidence from grounding and OCR quality (0..1)."""
    if not groundable:
        return None
    if evidence is None:
        return 0.2
    ocr = min(1.0, max(0.5, float(evidence["ocr_conf"]) / 100))
    return round(float(evidence["score"]) * ocr, 3)


def ground(
    data: dict[str, Any], schema: DocumentSchema, pages: list[dict[str, Any]], order: n.DayOrder
) -> dict[str, Any]:
    """Per field and per table cell: evidence and provisional confidence."""
    grounder = Grounder(pages, order)
    fields: dict[str, Any] = {}
    for spec in schema.fields:
        value = data.get(spec.name)
        if value is None:
            fields[spec.name] = {"evidence": None, "grounded": None, "confidence": None}
            continue
        evidence = grounder.field(spec, value)
        groundable = spec.type not in ("boolean", "enum")
        fields[spec.name] = {
            "evidence": evidence,
            "grounded": (evidence is not None) if groundable else None,
            "confidence": confidence(evidence, groundable),
        }
    tables: dict[str, list[dict[str, Any]]] = {}
    for table in schema.tables:
        rows = []
        for row in data.get(table.name, []):
            cells = {}
            for spec in table.columns:
                value = row.get(spec.name)
                evidence = grounder.field(spec, value) if value is not None else None
                cells[spec.name] = {
                    "grounded": None if value is None else evidence is not None,
                    "confidence": confidence(evidence, value is not None),
                    "line": None if evidence is None else [evidence["page"], evidence["line"]],
                }
            rows.append(cells)
        tables[table.name] = rows
    return {"fields": fields, "tables": tables}
