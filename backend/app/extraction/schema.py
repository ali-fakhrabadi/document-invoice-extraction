"""Document schemas as configuration.

Each JSON file in ``schemas/`` describes one document type: its fields (name, type, whether it
is critical) and its tables (line items, tax lines). From that one description the service
builds the JSON Schema the model must follow, the field list in the prompt, and the
normaliser for the model's answer. Adding a document type means adding a file, not code.

Canonical values in an extraction: dates ``YYYY-MM-DD``, times ``HH:MM``, amounts as strings
with two decimals, quantities and rates as plain decimal strings, identifiers as printed but
trimmed, VAT IDs and IBANs compacted, booleans as JSON booleans.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Literal

from app.extraction import normalize as n

FieldType = Literal[
    "text", "identifier", "date", "time", "money", "decimal", "percent",
    "tax_id", "iban", "currency", "boolean", "enum", "last4",
]  # fmt: skip
_SCHEMA_DIR = Path(__file__).with_name("schemas")
_NUMERIC = {"money", "decimal", "percent"}


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: FieldType
    description: str
    critical: bool = False
    values: tuple[str, ...] = ()
    # Required: the document cannot be accepted without it (routing sends it to review).
    required: bool = False


@dataclass(frozen=True)
class TableSpec:
    name: str
    description: str
    columns: tuple[FieldSpec, ...]


@dataclass(frozen=True)
class DocumentSchema:
    name: str
    title: str
    description: str
    fields: tuple[FieldSpec, ...]
    tables: tuple[TableSpec, ...] = field(default_factory=tuple)

    @property
    def critical_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.critical]

    def json_schema(self) -> dict[str, Any]:
        """JSON Schema for the model's answer. Every property is required and nullable, and no
        other properties are allowed (the form OpenAI's strict mode and Ollama's grammar need)."""
        properties: dict[str, Any] = {f.name: _property(f) for f in self.fields}
        for table in self.tables:
            columns = {c.name: _property(c) for c in table.columns}
            properties[table.name] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": columns,
                    "required": list(columns),
                    "additionalProperties": False,
                },
            }
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    def field_guide(self) -> str:
        """The field list for the prompt: one line per field."""
        lines = [f"- {f.name} ({_hint(f)}): {f.description}" for f in self.fields]
        for table in self.tables:
            cols = ", ".join(f"{c.name} ({_hint(c)})" for c in table.columns)
            lines.append(f"- {table.name}: list of {{{cols}}}. {table.description}")
        return "\n".join(lines)

    def normalise(self, raw: dict[str, Any], order: n.DayOrder) -> dict[str, Any]:
        """Canonical values from the model's answer; unknown keys are dropped."""
        out: dict[str, Any] = {f.name: _value(f, raw.get(f.name), order) for f in self.fields}
        for table in self.tables:
            rows = raw.get(table.name) or []
            out[table.name] = [
                {c.name: _value(c, row.get(c.name), order) for c in table.columns}
                for row in rows
                if isinstance(row, dict)
                and any(row.get(c.name) not in (None, "") for c in table.columns)
            ]
        return out


def _property(spec: FieldSpec) -> dict[str, Any]:
    if spec.type in _NUMERIC:
        return {"type": ["number", "null"]}
    if spec.type == "boolean":
        return {"type": ["boolean", "null"]}
    if spec.type == "enum":
        return {"type": ["string", "null"], "enum": [*spec.values, None]}
    return {"type": ["string", "null"]}


def _hint(spec: FieldSpec) -> str:
    return {
        "date": "date exactly as printed",
        "time": "time as printed",
        "last4": "last four digits",
        "money": "number",
        "decimal": "number",
        "percent": "number, percent",
        "currency": "ISO code",
        "boolean": "true/false",
        "enum": " | ".join(spec.values),
        "tax_id": "as printed",
        "iban": "as printed",
        "identifier": "as printed",
    }.get(spec.type, "text")


def _number_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _value(spec: FieldSpec, value: Any, order: n.DayOrder) -> Any:
    kind = spec.type
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if kind == "money":
        amount = n.money(value)
        return None if amount is None else f"{amount:.2f}"
    if kind in ("decimal", "percent"):
        return _number_text(n.decimal(value))
    if kind == "date":
        parsed = n.parse_date(value, order)
        return parsed.isoformat() if parsed else None
    if kind == "time":
        return n.time_of_day(value)
    if kind == "identifier":
        return n.identifier(value)
    if kind == "last4":
        return n.last4(value)
    if kind == "tax_id":
        return n.tax_id(value)
    if kind == "iban":
        return n.iban(value)
    if kind == "currency":
        return n.currency(value)
    if kind == "boolean":
        return n.boolean(value)
    if kind == "enum":
        text = str(value).strip().lower().replace(" ", "_")
        return text if text in spec.values else None
    return n.text(value)


def _spec(data: dict[str, Any]) -> FieldSpec:
    return FieldSpec(
        name=data["name"],
        type=data["type"],
        description=data.get("description", ""),
        critical=bool(data.get("critical", False)),
        values=tuple(data.get("values", ())),
        required=bool(data.get("required", False)),
    )


def load(path: Path) -> DocumentSchema:
    data = json.loads(path.read_text(encoding="utf-8"))
    return DocumentSchema(
        name=data["name"],
        title=data["title"],
        description=data.get("description", ""),
        fields=tuple(_spec(f) for f in data["fields"]),
        tables=tuple(
            TableSpec(t["name"], t.get("description", ""), tuple(_spec(c) for c in t["columns"]))
            for t in data.get("tables", [])
        ),
    )


@cache
def registry() -> dict[str, DocumentSchema]:
    return {p.stem: load(p) for p in sorted(_SCHEMA_DIR.glob("*.json"))}


def get(name: str) -> DocumentSchema:
    try:
        return registry()[name]
    except KeyError as exc:
        raise KeyError(f"no schema for document type {name!r}") from exc
