"""Delivery of accepted documents: the signed webhook and the ERP push.

When a document is accepted (automatically or by a reviewer), one job per configured target is
queued. The job queue retries transient failures; each target's outcome is kept in
``deliveries`` (one row per extraction version and target), so the screen shows what reached
the ERP and when. When every delivery of the current version is done or skipped, the document
becomes ``exported``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Delivery, Document, DocumentStatus, Extraction, JobKind
from app.integrations import exports, netsuite, webhook
from app.integrations.netsuite import DeliveryError
from app.services import audit, jobs, master
from app.services import extraction as store
from app.validation.rules import find_vendor

TARGETS = {JobKind.DELIVER_WEBHOOK: "webhook", JobKind.PUSH_ERP: "erp"}
# Tests route HTTP to the in-process demo ERP through these two hooks.
WEBHOOK_TRANSPORT: httpx.BaseTransport | None = None


def erp_client(settings: Settings) -> netsuite.NetSuiteClient:
    return netsuite.NetSuiteClient(
        settings.erp_base_url, settings.erp_token.get_secret_value(), settings.erp_timeout_s
    )


ERP_TYPES = {"invoice": "vendorBill", "credit_note": "vendorCredit"}


def configured(settings: Settings) -> list[JobKind]:
    kinds = []
    if settings.webhook_url and settings.webhook_secret.get_secret_value():
        kinds.append(JobKind.DELIVER_WEBHOOK)
    if settings.erp_provider != "none":
        kinds.append(JobKind.PUSH_ERP)
    return kinds


def queue_for(
    db: Session, settings: Settings, document: Document, correlation_id: str
) -> list[str]:
    """Queue one delivery job per configured target (called when a document is accepted)."""
    queued = []
    for kind in configured(settings):
        if jobs.enqueue(db, settings, kind, document.id, correlation_id):
            queued.append(TARGETS[kind])
    return queued


def _row(db: Session, run: Extraction, target: str) -> Delivery:
    row = db.scalar(
        select(Delivery).where(Delivery.extraction_id == run.id, Delivery.target == target)
    )
    if row is None:
        row = Delivery(document_id=run.document_id, extraction_id=run.id, target=target,
                       status="pending", attempts=0)  # fmt: skip
        db.add(row)
        db.flush()
    return row


def for_document(db: Session, document_id: uuid.UUID) -> list[Delivery]:
    return list(
        db.scalars(
            select(Delivery)
            .where(Delivery.document_id == document_id)
            .order_by(Delivery.created_at)
        )
    )


def _mark_exported(db: Session, document: Document, run: Extraction, settings: Settings) -> None:
    wanted = {TARGETS[k] for k in configured(settings)}
    done = {
        d.target
        for d in db.scalars(select(Delivery).where(Delivery.extraction_id == run.id))
        if d.status in ("delivered", "skipped")
    }
    if wanted and wanted <= done:
        document.status = DocumentStatus.EXPORTED


def deliver(
    db: Session,
    settings: Settings,
    document_id: uuid.UUID,
    kind: JobKind,
    attempt: int,
    correlation_id: str,
) -> None:
    """Run one delivery job inside the caller's transaction. Raises DeliveryError on failure
    (after recording it on the delivery row) so the queue can retry."""
    document = db.get(Document, document_id, with_for_update=True)
    if document is None:
        return
    if document.status not in (DocumentStatus.APPROVED, DocumentStatus.AUTO_ACCEPTED,
                               DocumentStatus.EXPORTED):  # fmt: skip
        raise DeliveryError(
            "not_accepted", "Only accepted documents are delivered", transient=False
        )
    run = store.current(db, document_id)
    target = TARGETS[kind]
    row = _row(db, run, target)
    if row.status in ("delivered", "skipped"):
        return
    row.attempts = attempt
    try:
        if kind == JobKind.DELIVER_WEBHOOK:
            body = json.dumps(exports.envelope(document, run), sort_keys=True).encode()
            row.payload_sha256 = hashlib.sha256(body).hexdigest()
            row.http_status = webhook.deliver(
                settings.webhook_url,
                settings.webhook_secret.get_secret_value(),
                body,
                idempotency_key=str(row.id),
                transport=WEBHOOK_TRANSPORT,
            )
            row.status = "delivered"
        else:
            _push_erp(db, settings, document, run, row)
    except DeliveryError as exc:
        row.last_error = f"{exc.code}: {exc.message}"[:300]
        row.status = "pending" if exc.transient else "failed"
        audit.record(db, f"delivery.{target}_failed", outcome="failure", actor_type="worker",
                     document_id=document.id, correlation_id=correlation_id,
                     details={"code": exc.code, "attempt": attempt})  # fmt: skip
        db.commit()  # keep the record of the attempt; the job itself is retried by the caller
        raise
    row.last_error = None
    row.delivered_at = datetime.now(UTC) if row.status == "delivered" else None
    audit.record(db, f"delivery.{target}_{row.status}", actor_type="worker",
                 document_id=document.id, correlation_id=correlation_id,
                 details={"remote_id": row.remote_id, "external_id": row.external_id})  # fmt: skip
    _mark_exported(db, document, run, settings)


def _push_erp(
    db: Session, settings: Settings, document: Document, run: Extraction, row: Delivery
) -> None:
    record_type = ERP_TYPES.get(run.doc_type)
    if record_type is None:
        row.status = "skipped"
        row.last_error = f"{run.doc_type} documents are not pushed to the ERP"
        return
    vendor = find_vendor(run.data, master.load(db))
    if vendor is None:
        raise DeliveryError(
            "vendor_not_in_erp", "The vendor is not in the ERP's vendor list", transient=False
        )
    credit = run.doc_type == "credit_note"
    ext = netsuite.external_id(str(vendor["id"]), str(run.data.get("invoice_number")), credit)
    body = netsuite.bill_body(run.data, str(vendor["id"]), document.display_reference, credit)
    result = erp_client(settings).push(record_type, ext, body)
    row.external_id = ext
    row.remote_id = result.remote_id or None
    row.http_status = 204
    row.status = "delivered"


def sync_master(db: Session, settings: Settings) -> dict[str, int]:
    """Refresh vendors, purchase orders and goods receipts from the ERP (the own companies are
    not ERP data and stay as they are)."""
    if settings.erp_provider == "none":
        return {}
    bundle: dict[str, list[dict[str, Any]]] = erp_client(settings).master_data()
    counts = master.replace(db, bundle)
    audit.record(db, "master_data.synced", actor_type="worker", details=counts)
    return counts
