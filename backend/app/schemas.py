"""Request and response models of the API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import Document, Job

T = TypeVar("T")


class Page(BaseModel, Generic[T]):  # noqa: UP046 - explicit Generic keeps pydantic happy
    items: list[T]
    total: int
    limit: int
    offset: int


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- auth ------------------------------------------------------------------------------------
class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 - the OAuth token type, not a secret
    expires_in: int


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str


# --- documents -------------------------------------------------------------------------------
class PageOut(ORM):
    page_no: int
    width_pt: float
    height_pt: float
    text_chars: int
    text_source: str


class JobOut(ORM):
    id: uuid.UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None

    @classmethod
    def of(cls, job: Job) -> JobOut:
        return cls(
            id=job.id,
            kind=job.kind.value,
            status=job.status.value,
            attempts=job.attempts,
            max_attempts=job.max_attempts,
            last_error=job.last_error,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            duration_ms=job.duration_ms,
        )


class DocumentOut(BaseModel):
    id: uuid.UUID
    reference: str
    original_filename: str
    media_type: str
    size_bytes: int
    sha256: str
    source: str
    status: str
    page_count: int | None
    has_text_layer: bool | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, document: Document) -> DocumentOut:
        return cls(
            id=document.id,
            reference=document.display_reference,
            original_filename=document.original_filename,
            media_type=document.media_type.value,
            size_bytes=document.size_bytes,
            sha256=document.sha256,
            source=document.source.value,
            status=document.status.value,
            page_count=document.page_count,
            has_text_layer=document.has_text_layer,
            error_code=document.error_code,
            error_message=document.error_message,
            created_at=document.created_at,
            updated_at=document.updated_at,
        )


class DocumentDetail(DocumentOut):
    pages: list[PageOut]
    jobs: list[JobOut]


class UploadResponse(BaseModel):
    duplicate: bool
    document: DocumentOut
