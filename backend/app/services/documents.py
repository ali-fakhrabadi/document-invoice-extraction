"""Document intake, listing, download and deletion.

Intake checks size and type by content, stores the bytes under their SHA-256 and queues the
preprocessing job in the same transaction. Uploading the same bytes again returns the existing
document instead of creating a second one.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.errors import AppError, NotFound, PayloadTooLarge
from app.db.models import Document, DocumentStatus, Job, JobKind, Source
from app.intake import storage
from app.intake.filetypes import UnsupportedFileType, detect_media_type, safe_filename
from app.services import audit, jobs


class UnsupportedMediaType(AppError):
    status_code = 415
    code = "unsupported_media_type"


@dataclass(frozen=True)
class IntakeResult:
    document: Document
    duplicate: bool


def intake(
    db: Session,
    settings: Settings,
    stream: BinaryIO,
    filename: str | None,
    *,
    source: Source,
    user_id: uuid.UUID | None,
    correlation_id: str,
    ip: str | None = None,
) -> IntakeResult:
    try:
        tmp, sha256, size, head = storage.spool(
            stream, settings.storage_dir, settings.max_upload_bytes
        )
    except storage.TooLarge as exc:
        raise PayloadTooLarge(
            f"Documents are limited to {settings.max_upload_bytes // (1024 * 1024)} MiB"
        ) from exc
    try:
        if size == 0:
            raise UnsupportedMediaType("The file is empty")
        try:
            media_type = detect_media_type(head)
        except UnsupportedFileType as exc:
            raise UnsupportedMediaType(str(exc)) from exc

        existing = db.scalar(select(Document).where(Document.sha256 == sha256))
        if existing is not None:
            storage.discard(tmp)
            audit.record(
                db,
                "document.duplicate_upload",
                actor_user_id=user_id,
                document_id=existing.id,
                correlation_id=correlation_id,
                ip=ip,
                details={"sha256": sha256},
            )
            return IntakeResult(existing, duplicate=True)

        document = Document(
            id=uuid.uuid4(),
            sha256=sha256,
            original_filename=safe_filename(filename, media_type),
            media_type=media_type,
            size_bytes=size,
            source=source,
            status=DocumentStatus.RECEIVED,
            uploaded_by=user_id,
        )
        db.add(document)
        try:
            db.flush()
        except IntegrityError:
            # Same bytes uploaded concurrently: the other request won the unique constraint.
            db.rollback()
            storage.discard(tmp)
            winner = db.scalar(select(Document).where(Document.sha256 == sha256))
            if winner is None:
                raise
            return IntakeResult(winner, duplicate=True)
        storage.commit(tmp, settings.storage_dir, sha256)
        jobs.enqueue(db, settings, JobKind.INSPECT, document.id, correlation_id)
        audit.record(
            db,
            "document.received",
            actor_user_id=user_id,
            document_id=document.id,
            correlation_id=correlation_id,
            ip=ip,
            details={"media_type": media_type.value, "size_bytes": size, "source": source.value},
        )
        return IntakeResult(document, duplicate=False)
    except BaseException:
        storage.discard(tmp)
        raise


def get(db: Session, document_id: uuid.UUID) -> Document:
    document = db.scalar(
        select(Document).where(Document.id == document_id).options(selectinload(Document.pages))
    )
    if document is None:
        raise NotFound("Document not found")
    return document


def list_documents(
    db: Session, status: DocumentStatus | None, limit: int, offset: int
) -> tuple[list[Document], int]:
    query = select(Document)
    count = select(func.count()).select_from(Document)
    if status is not None:
        query = query.where(Document.status == status)
        count = count.where(Document.status == status)
    rows = db.scalars(
        query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    )
    return list(rows), int(db.scalar(count) or 0)


def file_path(settings: Settings, document: Document) -> Path:
    path = storage.path_for(settings.storage_dir, document.sha256)
    if not path.is_file():
        raise NotFound("The stored file is missing")
    return path


def jobs_for(db: Session, document_id: uuid.UUID) -> list[Job]:
    return list(
        db.scalars(select(Job).where(Job.document_id == document_id).order_by(Job.created_at))
    )


def reprocess(
    db: Session,
    settings: Settings,
    document_id: uuid.UUID,
    user_id: uuid.UUID,
    correlation_id: str,
) -> bool:
    document = get(db, document_id)
    queued = jobs.enqueue(db, settings, JobKind.INSPECT, document.id, correlation_id)
    if queued:
        document.status = DocumentStatus.RECEIVED
        document.error_code = None
        document.error_message = None
    audit.record(
        db,
        "document.reprocess",
        outcome="success" if queued else "already_queued",
        actor_user_id=user_id,
        document_id=document.id,
        correlation_id=correlation_id,
    )
    return queued


def delete(db: Session, document_id: uuid.UUID, user_id: uuid.UUID, ip: str) -> str:
    """Delete the document's rows and return its SHA-256. The caller removes the stored file
    after the transaction commits (``storage.remove``), so a failed commit keeps both."""
    document = get(db, document_id)
    sha256 = document.sha256
    db.delete(document)
    audit.record(
        db,
        "document.deleted",
        actor_user_id=user_id,
        document_id=document_id,
        ip=ip,
        details={"sha256": sha256},
    )
    db.flush()
    return sha256
