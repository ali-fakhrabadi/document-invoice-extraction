"""Human review: the queue, approving with corrections, rejecting.

Approving creates a new extraction version (provider ``review``) with the corrected values,
validated again; every changed value is stored as a correction (what the model said, what the
person decided), so corrections can be measured and fed back. Rejecting needs a note.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import Conflict, Unprocessable
from app.db.models import Correction, Document, DocumentStatus, Extraction
from app.extraction import schema as schemas
from app.services import audit, deliveries, documents
from app.services import extraction as store
from app.services.validation import evaluate

REVIEWABLE = {
    DocumentStatus.NEEDS_REVIEW,
    DocumentStatus.AUTO_ACCEPTED,
    DocumentStatus.EXTRACTED,
    DocumentStatus.EXPORTED,
}


@dataclass(frozen=True)
class QueueEntry:
    """What the queue shows of a document's current extraction."""

    version: int
    reasons: list[str]
    findings: list[dict[str, Any]]


def queue(db: Session, limit: int, offset: int) -> tuple[list[tuple[Document, QueueEntry]], int]:
    total = db.scalar(
        select(func.count())
        .select_from(Document)
        .where(Document.status == DocumentStatus.NEEDS_REVIEW)
    )
    docs = list(
        db.scalars(
            select(Document)
            .where(Document.status == DocumentStatus.NEEDS_REVIEW)
            .order_by(Document.created_at, Document.id)
            .limit(limit)
            .offset(offset)
        )
    )
    # One query for the page, and only the columns shown (not the stored model answers).
    newest = (
        select(Extraction.document_id, Extraction.version, Extraction.reasons, Extraction.findings)
        .where(Extraction.document_id.in_([d.id for d in docs]))
        .order_by(Extraction.document_id, Extraction.version.desc())
        .distinct(Extraction.document_id)
    )
    runs = {
        row.document_id: QueueEntry(row.version, row.reasons or [], row.findings or [])
        for row in (db.execute(newest).all() if docs else [])
    }
    return [(d, runs[d.id]) for d in docs if d.id in runs], int(total or 0)


def _changes(old: Any, new: Any, prefix: str) -> list[tuple[str, Any, Any]]:
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(set(old) | set(new)):
            out += _changes(old.get(key), new.get(key), f"{prefix}.{key}" if prefix else key)
        return out
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        out = []
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            out += _changes(a, b, f"{prefix}.{i}")
        return out
    return [] if old == new else [(prefix, old, new)]


def approve(
    db: Session,
    settings: Settings,
    document_id: uuid.UUID,
    user_id: uuid.UUID,
    corrections: dict[str, Any],
    line_items: list[dict[str, Any]] | None,
    note: str | None,
    correlation_id: str,
) -> Extraction:
    document = documents.get(db, document_id)
    if document.status not in REVIEWABLE:
        raise Conflict(f"A document in status {document.status.value} cannot be approved")
    current = store.current(db, document_id)
    schema = schemas.registry().get(current.doc_type)
    if schema is None or current.status != "extracted":
        raise Conflict("Documents of an unsupported type can only be rejected")
    allowed = {f.name for f in schema.fields}
    unknown = sorted(set(corrections) - allowed)
    if unknown:
        raise Unprocessable(f"Unknown fields for a {schema.name}: {', '.join(unknown)}")
    merged = dict(current.data) | corrections
    if line_items is not None:
        merged["line_items"] = line_items
    data = schema.normalise(merged, "dmy")
    findings, _ = evaluate(
        db, settings, document, current.doc_type, "extracted", data, current.evidence
    )
    run = Extraction(
        document_id=document.id,
        version=current.version + 1,
        status="extracted",
        doc_type=current.doc_type,
        classification=current.classification,
        data=data,
        evidence=current.evidence,
        raw=[
            {
                "review": {
                    "corrections": corrections,
                    "line_items_replaced": line_items is not None,
                    "note": note,
                }
            }
        ],
        provider="review",
        model="human",
        calls=0,
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        cost_usd=None,
        findings=[f.to_dict() for f in findings],
        route="reviewed",
        reasons=[],
        reviewed_by=user_id,
    )
    db.add(run)
    db.flush()
    changed = _changes(current.data, data, "")
    for path, old, new in changed:
        db.add(
            Correction(
                document_id=document.id,
                extraction_id=run.id,
                field=path[:80],
                old_value=old,
                new_value=new,
                user_id=user_id,
            )
        )
    document.status = DocumentStatus.APPROVED
    queued = deliveries.queue_for(db, settings, document, correlation_id)
    audit.record(
        db,
        "document.approved",
        actor_user_id=user_id,
        document_id=document.id,
        correlation_id=correlation_id,
        details={
            "corrections": len(changed),
            "open_findings": [f.code for f in findings],
            "deliveries": queued,
            "note": (note or "")[:200],
        },
    )
    return run


def reject(
    db: Session, document_id: uuid.UUID, user_id: uuid.UUID, note: str | None, correlation_id: str
) -> Document:
    document = documents.get(db, document_id)
    if document.status not in REVIEWABLE:
        raise Conflict(f"A document in status {document.status.value} cannot be rejected")
    if not note or not note.strip():
        raise Unprocessable("A rejection needs a note")
    document.status = DocumentStatus.REJECTED
    audit.record(
        db,
        "document.rejected",
        actor_user_id=user_id,
        document_id=document.id,
        correlation_id=correlation_id,
        details={"note": note.strip()[:200]},
    )
    return document


def corrections_for(db: Session, document_id: uuid.UUID) -> list[Correction]:
    return list(
        db.scalars(
            select(Correction).where(Correction.document_id == document_id).order_by(Correction.id)
        )
    )
