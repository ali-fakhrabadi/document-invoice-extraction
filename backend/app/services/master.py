"""Master data: replace from an import or ERP sync, load for validation."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.models import MasterRecord
from app.validation.rules import MasterData, fold

# kind -> how to find the natural key in a record
KINDS: dict[str, str] = {
    "vendors": "id",
    "purchase_orders": "po_number",
    "goods_receipts": "po_number",
    "companies": "tax_id",
}
_KIND_NAME = {
    "vendors": "vendor",
    "purchase_orders": "purchase_order",
    "goods_receipts": "goods_receipt",
    "companies": "company",
}


def replace(db: Session, bundle: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    """Replace each kind present in the bundle; kinds not in the bundle stay as they are."""
    counts: dict[str, int] = {}
    for plural, rows in bundle.items():
        kind, key_field = _KIND_NAME[plural], KINDS[plural]
        db.execute(delete(MasterRecord).where(MasterRecord.kind == kind))
        seen: set[str] = set()
        for row in rows:
            key = str(row.get(key_field) or "").strip()
            if not key or key in seen:
                raise ValueError(f"{plural}: missing or repeated {key_field} {key!r}")
            seen.add(key)
            db.add(MasterRecord(kind=kind, key=key[:120], data=row))
        counts[plural] = len(rows)
    db.flush()
    return counts


def summary(db: Session) -> dict[str, int]:
    rows = db.execute(select(MasterRecord.kind, func.count()).group_by(MasterRecord.kind))
    counts = {kind: int(n) for kind, n in rows}
    return {plural: counts.get(_KIND_NAME[plural], 0) for plural in KINDS}


def load(db: Session) -> MasterData:
    data = MasterData()
    for record in db.scalars(select(MasterRecord)):
        if record.kind == "vendor" and record.data.get("in_master", True):
            data.vendors.append(record.data)
        elif record.kind == "purchase_order":
            data.purchase_orders[record.key] = record.data
        elif record.kind == "goods_receipt":
            data.goods_receipts[record.key] = record.data
        elif record.kind == "company":
            data.own_tax_ids.add(record.key)
            if record.data.get("name"):
                data.own_names.add(fold(str(record.data["name"])))
    return data
