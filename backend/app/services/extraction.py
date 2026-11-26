"""Stored page texts, page images and extraction runs."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFound
from app.db.models import Document, Extraction, PageText
from app.extraction.pipeline import Outcome


def save_page_texts(db: Session, document_id: uuid.UUID, pages: list[dict[str, Any]]) -> None:
    db.execute(delete(PageText).where(PageText.document_id == document_id))
    for page in pages:
        db.add(
            PageText(
                document_id=document_id,
                page_no=page["page_no"],
                source=page["source"],
                lines=page["lines"],
                mean_conf=float(page["mean_conf"]),
                skew_deg=float(page.get("skew_deg", 0.0)),
                duration_ms=int(page.get("duration_ms", 0)),
            )
        )


def page_texts(db: Session, document_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(PageText).where(PageText.document_id == document_id).order_by(PageText.page_no)
    )
    return [
        {
            "page_no": r.page_no,
            "source": r.source,
            "lines": r.lines,
            "mean_conf": r.mean_conf,
            "skew_deg": r.skew_deg,
            "duration_ms": r.duration_ms,
        }
        for r in rows
    ]


def preview_dir(settings: Settings, document_id: uuid.UUID) -> Path:
    return Path(settings.derived_dir) / str(document_id)


def preview_path(settings: Settings, document_id: uuid.UUID, page_no: int) -> Path:
    return preview_dir(settings, document_id) / f"page-{page_no}.png"


def write_previews(settings: Settings, document_id: uuid.UUID, images: list[bytes]) -> None:
    folder = preview_dir(settings, document_id)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("page-*.png"):
        old.unlink(missing_ok=True)
    for page_no, data in enumerate(images, start=1):
        fd, name = tempfile.mkstemp(prefix=".page-", dir=folder)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(name, 0o644)
        os.replace(name, preview_path(settings, document_id, page_no))


def read_previews(settings: Settings, document_id: uuid.UUID, count: int) -> list[bytes]:
    images = []
    for page_no in range(1, count + 1):
        path = preview_path(settings, document_id, page_no)
        if path.is_file():
            images.append(path.read_bytes())
    return images


def remove_previews(settings: Settings, document_id: uuid.UUID) -> None:
    folder = preview_dir(settings, document_id)
    if folder.is_dir():
        for path in folder.iterdir():
            path.unlink(missing_ok=True)
        folder.rmdir()


def sweep_previews(db: Session, settings: Settings) -> int:
    """Remove the page images of documents that no longer exist (deleted or purged). Runs in
    the worker, the only service that can write the page-image volume."""
    root = Path(settings.derived_dir)
    if not root.is_dir():
        return 0
    folders: dict[uuid.UUID, Path] = {}
    for folder in root.iterdir():
        try:
            folders[uuid.UUID(folder.name)] = folder
        except ValueError:
            continue
    if not folders:
        return 0
    existing = set(db.scalars(select(Document.id).where(Document.id.in_(list(folders)))))
    removed = 0
    for document_id in folders.keys() - existing:
        remove_previews(settings, document_id)
        removed += 1
    return removed


def save_extraction(
    db: Session,
    document_id: uuid.UUID,
    outcome: Outcome,
    findings: list[dict[str, Any]] | None = None,
    route: str | None = None,
    reasons: list[str] | None = None,
) -> Extraction:
    version = (
        db.scalar(select(func.max(Extraction.version)).where(Extraction.document_id == document_id))
        or 0
    ) + 1
    run = Extraction(
        document_id=document_id,
        version=version,
        status=outcome.status,
        doc_type=outcome.doc_type,
        classification=outcome.classification,
        data=outcome.data,
        evidence=outcome.evidence,
        raw=outcome.raw,
        provider=outcome.provider,
        model=outcome.model[:100],
        calls=outcome.calls,
        input_tokens=outcome.input_tokens,
        output_tokens=outcome.output_tokens,
        latency_ms=outcome.latency_ms,
        cost_usd=outcome.cost_usd,
        findings=findings or [],
        route=route,
        reasons=reasons or [],
    )
    db.add(run)
    db.flush()
    return run


def current(db: Session, document_id: uuid.UUID) -> Extraction:
    run = db.scalar(
        select(Extraction)
        .where(Extraction.document_id == document_id)
        .order_by(Extraction.version.desc())
        .limit(1)
    )
    if run is None:
        raise NotFound("The document has not been extracted yet")
    return run
