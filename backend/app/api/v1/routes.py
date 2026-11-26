"""API v1: authentication and documents.

Roles: ``viewer`` reads, ``reviewer`` also uploads (and, from phase 4, reviews), ``admin``
also reprocesses and deletes.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from fastapi.responses import FileResponse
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
from app.db.models import DocumentStatus, Role, Source, User
from app.intake import storage
from app.schemas import (
    DocumentDetail,
    DocumentOut,
    JobOut,
    LoginRequest,
    MeOut,
    Page,
    PageOut,
    RefreshRequest,
    TokenResponse,
    UploadResponse,
)
from app.services import auth, documents

router = APIRouter()
Viewer = Annotated[Principal, Depends(require_role(Role.VIEWER))]
Reviewer = Annotated[Principal, Depends(require_role(Role.REVIEWER))]
Admin = Annotated[Principal, Depends(require_role(Role.ADMIN))]
Db = Annotated[Session, Depends(get_db)]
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
    return Response(status_code=204)
