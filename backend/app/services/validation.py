"""Validation and the review decision for one extraction, with the database lookups the rules
need (master data, earlier documents for duplicate detection)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Document, Extraction
from app.extraction import schema as schemas
from app.services import master
from app.validation import rules
from app.validation.routing import Decision, decide


def duplicate_lookup(
    db: Session, document: Document, data: rules.MasterData
) -> rules.DuplicateLookup:
    """Finds an earlier document (uploaded before this one) whose current extraction has the
    same vendor and invoice number."""

    def lookup(vendor_key: str, number: str) -> str | None:
        newest = (
            select(Extraction.document_id, Extraction.data, Extraction.version)
            .join(Document, Document.id == Extraction.document_id)
            .where(
                and_(
                    Extraction.document_id != document.id,
                    Extraction.doc_type == "invoice",
                    Document.created_at < document.created_at,
                    Extraction.data["invoice_number"].astext == number,
                )
            )
            .order_by(Extraction.document_id, Extraction.version.desc())
        )
        current: dict[uuid.UUID, dict[str, Any]] = {}
        for document_id, other, _version in db.execute(newest):
            current.setdefault(document_id, other)
        for document_id, other in current.items():
            vendor = rules.find_vendor(other, data)
            key = vendor["id"] if vendor else rules.fold(other.get("vendor_name") or "")
            if str(key) == vendor_key:
                earlier = db.get(Document, document_id)
                return earlier.display_reference if earlier else str(document_id)
        return None

    return lookup


def evaluate(
    db: Session,
    settings: Settings,
    document: Document,
    doc_type: str,
    status: str,
    data: dict[str, Any],
    evidence: dict[str, Any],
) -> tuple[list[rules.Finding], Decision]:
    schema = schemas.registry().get(doc_type)
    findings: list[rules.Finding] = []
    if status == "extracted" and schema is not None:
        master_data = master.load(db)
        findings = rules.check(
            doc_type, data, master_data, duplicate_lookup(db, document, master_data)
        )
    decision = decide(status, schema, data, evidence, findings, settings.review_threshold)
    return findings, decision
