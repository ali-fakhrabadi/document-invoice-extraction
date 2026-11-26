"""API v1: authentication and documents.

Roles: ``viewer`` reads, ``reviewer`` also uploads (and, from phase 4, reviews), ``admin``
also reprocesses and deletes.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import ratelimit
from app.core.config import Settings, get_settings
from app.core.deps import (
    Principal,
    client_ip,
    correlation_id,
    get_db,
    get_principal,
    require_role,
)
from app.core.errors import Conflict, NotFound, Unprocessable
from app.db.models import Document, DocumentStatus, JobKind, Role, Source, User
from app.intake import storage
from app.integrations import exports
from app.schemas import (
    CorrectionOut,
    DeliveryOut,
    DocumentDetail,
    DocumentOut,
    ExtractionOut,
    JobOut,
    LoginRequest,
    MasterDataBundle,
    MeOut,
    Page,
    PageOut,
    PageTextOut,
    RefreshRequest,
    ReviewItem,
    ReviewRequest,
    TokenResponse,
    UploadResponse,
)
from app.services import audit, auth, deliveries, documents, jobs, master, review
from app.services import extraction as extraction_store

router = APIRouter()
Viewer = Annotated[Principal, Depends(require_role(Role.VIEWER))]
Reviewer = Annotated[Principal, Depends(require_role(Role.REVIEWER))]
Admin = Annotated[Principal, Depends(require_role(Role.ADMIN))]
Db = Annotated[Session, Depends(get_db, scope="function")]
Cid = Annotated[str, Depends(correlation_id)]
Ip = Annotated[str, Depends(client_ip)]
Config = Annotated[Settings, Depends(get_settings)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


# --- auth ------------------------------------------------------------------------------------
@router.post("/auth/login", response_model=TokenResponse, tags=["auth"])
def login(body: LoginRequest, db: Db, settings: Config, ip: Ip) -> TokenResponse:
    ratelimit.hit("login-ip", ip, settings.rate_limit_login_per_minute)
    ratelimit.hit("login-email", body.email.lower(), settings.rate_limit_login_per_minute)
    pair = auth.login(db, settings, body.email, body.password, ip)
    return TokenResponse(
        access_token=pair.access_token, refresh_token=pair.refresh_token, expires_in=pair.expires_in
    )


@router.post("/auth/refresh", response_model=TokenResponse, tags=["auth"])
def refresh(body: RefreshRequest, db: Db, settings: Config, ip: Ip) -> TokenResponse:
    ratelimit.hit("refresh-ip", ip, settings.rate_limit_login_per_minute * 3)
    pair = auth.refresh(db, settings, body.refresh_token, ip)
    return TokenResponse(
        access_token=pair.access_token, refresh_token=pair.refresh_token, expires_in=pair.expires_in
    )


@router.post("/auth/logout", status_code=204, tags=["auth"])
def logout(
    body: RefreshRequest,
    db: Db,
    ip: Ip,
    principal: Principal = Depends(get_principal),
) -> Response:
    auth.logout(db, body.refresh_token, principal.user_id, ip)
    return Response(status_code=204)


@router.get("/me", response_model=MeOut, tags=["auth"])
def me(principal: Viewer, db: Db) -> MeOut:
    user = db.get(User, principal.user_id)
    assert user is not None
    return MeOut(id=user.id, email=user.email, full_name=user.full_name, role=user.role.value)


# --- documents -------------------------------------------------------------------------------
@router.post(
    "/documents",
    response_model=UploadResponse,
    status_code=201,
    tags=["documents"],
    responses={200: {"description": "The same file was uploaded before; nothing new created"}},
)
def upload(
    principal: Reviewer,
    db: Db,
    settings: Config,
    cid: Cid,
    ip: Ip,
    response: Response,
    file: Annotated[UploadFile, File(description="PDF, PNG, JPEG or TIFF")],
) -> UploadResponse:
    """Store a document and queue it for processing. The type is detected from the content;
    the same bytes uploaded again return the existing document (HTTP 200)."""
    ratelimit.hit("upload-user", str(principal.user_id), settings.rate_limit_upload_per_minute)
    result = documents.intake(
        db,
        settings,
        file.file,
        file.filename,
        source=Source.UPLOAD,
        user_id=principal.user_id,
        correlation_id=cid,
        ip=ip,
    )
    if result.duplicate:
        response.status_code = 200
    return UploadResponse(duplicate=result.duplicate, document=DocumentOut.of(result.document))


@router.get("/documents", response_model=Page[DocumentOut], tags=["documents"])
def list_documents(
    _: Viewer,
    db: Db,
    status: DocumentStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[DocumentOut]:
    rows, total = documents.list_documents(db, status, limit, offset)
    return Page(items=[DocumentOut.of(d) for d in rows], total=total, limit=limit, offset=offset)


@router.get("/documents/{document_id}", response_model=DocumentDetail, tags=["documents"])
def get_document(document_id: uuid.UUID, _: Viewer, db: Db) -> DocumentDetail:
    document = documents.get(db, document_id)
    return DocumentDetail(
        **DocumentOut.of(document).model_dump(),
        pages=[PageOut.model_validate(p) for p in document.pages],
        jobs=[JobOut.of(j) for j in documents.jobs_for(db, document_id)],
    )


@router.get(
    "/documents/{document_id}/file",
    tags=["documents"],
    response_class=FileResponse,
    responses={200: {"content": {"application/pdf": {}, "image/*": {}}}},
)
def download(document_id: uuid.UUID, _: Viewer, db: Db, settings: Config) -> FileResponse:
    """The original file, always as an attachment and with a sandboxing CSP, so a hostile PDF
    or image is never rendered in the application's origin."""
    document = documents.get(db, document_id)
    path = documents.file_path(settings, document)
    return FileResponse(
        path,
        media_type=document.media_type.value,
        filename=document.original_filename,
        content_disposition_type="attachment",
        headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
    )


@router.post("/documents/{document_id}/reprocess", status_code=202, tags=["documents"])
def reprocess(
    document_id: uuid.UUID, principal: Admin, db: Db, settings: Config, cid: Cid
) -> dict[str, bool]:
    queued = documents.reprocess(db, settings, document_id, principal.user_id, cid)
    return {"queued": queued}


@router.delete("/documents/{document_id}", status_code=204, tags=["documents"])
def delete_document(
    document_id: uuid.UUID, principal: Admin, db: Db, settings: Config, ip: Ip
) -> Response:
    """Delete the document, its pages and jobs, then the stored file (after the commit)."""
    sha256 = documents.delete(db, document_id, principal.user_id, ip)
    db.commit()
    storage.remove(settings.storage_dir, sha256)
    # Page images are removed by the worker's sweep: the API's view of them is read-only.
    return Response(status_code=204)


@router.get("/documents/{document_id}/text", response_model=list[PageTextOut], tags=["extraction"])
def page_text(document_id: uuid.UUID, _: Viewer, db: Db) -> list[PageTextOut]:
    """The text of every page with line boxes (fractions of the page) and OCR confidence."""
    documents.get(db, document_id)
    return [PageTextOut.model_validate(p) for p in extraction_store.page_texts(db, document_id)]


@router.get(
    "/documents/{document_id}/pages/{page_no}/image",
    tags=["extraction"],
    response_class=FileResponse,
    responses={200: {"content": {"image/png": {}}}},
)
def page_image(
    document_id: uuid.UUID, page_no: int, _: Viewer, db: Db, settings: Config
) -> FileResponse:
    """A PNG preview of one page, rendered by the worker (never from the original in the API)."""
    documents.get(db, document_id)
    path = extraction_store.preview_path(settings, document_id, page_no)
    if page_no < 1 or not path.is_file():
        raise NotFound("No image for this page")
    return FileResponse(
        path, media_type="image/png", headers={"Cache-Control": "private, max-age=300"}
    )


@router.get(
    "/documents/{document_id}/extraction", response_model=ExtractionOut, tags=["extraction"]
)
def current_extraction(document_id: uuid.UUID, _: Viewer, db: Db) -> ExtractionOut:
    """The newest extraction: canonical values, evidence per field, model and token counts."""
    documents.get(db, document_id)
    return ExtractionOut.of(extraction_store.current(db, document_id))


@router.post("/documents/{document_id}/extract", status_code=202, tags=["extraction"])
def extract_again(
    document_id: uuid.UUID, principal: Admin, db: Db, settings: Config, cid: Cid
) -> dict[str, bool]:
    """Run the extraction again (after a model or prompt change); earlier runs are kept."""
    document = documents.get(db, document_id)
    if not extraction_store.page_texts(db, document_id):
        raise Conflict("The document's text has not been read yet")
    queued = jobs.enqueue(db, settings, JobKind.EXTRACT, document.id, cid)
    audit.record(
        db,
        "document.extract_requested",
        outcome="success" if queued else "already_queued",
        actor_user_id=principal.user_id,
        document_id=document.id,
        correlation_id=cid,
    )
    return {"queued": queued}


# --- review ----------------------------------------------------------------------------------
@router.get("/review/queue", response_model=Page[ReviewItem], tags=["review"])
def review_queue(_: Viewer, db: Db, limit: Limit = 50, offset: Offset = 0) -> Page[ReviewItem]:
    """Documents waiting for a person, oldest first, with the reasons and rule findings."""
    rows, total = review.queue(db, limit, offset)
    items = [
        ReviewItem(
            document=DocumentOut.of(document),
            extraction_version=run.version,
            reasons=run.reasons or [],
            findings=run.findings or [],
        )
        for document, run in rows
    ]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/documents/{document_id}/review", response_model=DocumentOut, tags=["review"])
def review_document(
    document_id: uuid.UUID,
    body: ReviewRequest,
    principal: Reviewer,
    db: Db,
    settings: Config,
    cid: Cid,
) -> DocumentOut:
    """Approve (with corrected values: each change is stored as a correction, and the rules run
    again) or reject (a note is required)."""
    if body.decision == "approve":
        review.approve(
            db, settings, document_id, principal.user_id, body.corrections, body.line_items,
            body.note, cid,
        )  # fmt: skip
    else:
        review.reject(db, document_id, principal.user_id, body.note, cid)
    return DocumentOut.of(documents.get(db, document_id))


@router.get(
    "/documents/{document_id}/corrections", response_model=list[CorrectionOut], tags=["review"]
)
def document_corrections(document_id: uuid.UUID, _: Viewer, db: Db) -> list[CorrectionOut]:
    documents.get(db, document_id)
    return [CorrectionOut.model_validate(c) for c in review.corrections_for(db, document_id)]


# --- master data -----------------------------------------------------------------------------
@router.get("/master-data", tags=["master data"])
def master_data_summary(_: Viewer, db: Db) -> dict[str, int]:
    return master.summary(db)


@router.put("/master-data", tags=["master data"])
def replace_master_data(body: MasterDataBundle, principal: Admin, db: Db, ip: Ip) -> dict[str, int]:
    """Replace vendors, purchase orders, goods receipts or the own companies (each kind that is
    present). Validation of later documents uses the new data; earlier results stay."""
    bundle = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        counts = master.replace(db, bundle)
    except ValueError as exc:
        raise Unprocessable(str(exc)) from exc
    audit.record(db, "master_data.replaced", actor_user_id=principal.user_id, ip=ip, details=counts)
    return counts


# --- exports and deliveries ------------------------------------------------------------------
_EXPORTABLE = (DocumentStatus.APPROVED, DocumentStatus.AUTO_ACCEPTED, DocumentStatus.EXPORTED)


@router.get("/documents/{document_id}/export.json", tags=["exports"])
def export_document(document_id: uuid.UUID, _: Viewer, db: Db) -> JSONResponse:
    """The document as the webhook delivers it: canonical values, findings, provenance."""
    document = documents.get(db, document_id)
    body = exports.envelope(document, extraction_store.current(db, document_id))
    return JSONResponse(
        body,
        headers={
            "Content-Disposition": f'attachment; filename="{document.display_reference}.json"'
        },
    )


def _accepted(db: Session, doc_type: str | None, limit: int) -> list[tuple[Any, Any]]:
    query = select(Document).where(Document.status.in_(_EXPORTABLE))
    if doc_type:
        query = query.where(Document.doc_type == doc_type)
    rows = db.scalars(query.order_by(Document.created_at, Document.id).limit(limit))
    return [(document, extraction_store.current(db, document.id)) for document in rows]


@router.get("/exports/documents.csv", tags=["exports"], response_class=PlainTextResponse)
def export_documents_csv(
    _: Viewer,
    db: Db,
    doc_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> PlainTextResponse:
    """Accepted documents (approved, accepted automatically or exported), one row each."""
    return PlainTextResponse(
        exports.headers_csv(_accepted(db, doc_type, limit)),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="documents.csv"'},
    )


@router.get("/exports/line-items.csv", tags=["exports"], response_class=PlainTextResponse)
def export_lines_csv(
    _: Viewer,
    db: Db,
    doc_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> PlainTextResponse:
    """The line items of accepted documents, one row per line."""
    return PlainTextResponse(
        exports.lines_csv(_accepted(db, doc_type, limit)),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="line-items.csv"'},
    )


@router.get(
    "/documents/{document_id}/deliveries", response_model=list[DeliveryOut], tags=["exports"]
)
def document_deliveries(document_id: uuid.UUID, _: Viewer, db: Db) -> list[DeliveryOut]:
    """Webhook and ERP deliveries of the document: status, attempts, the ERP record."""
    documents.get(db, document_id)
    return [DeliveryOut.model_validate(d) for d in deliveries.for_document(db, document_id)]
