"""Request and response models of the API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import Document, Extraction, Job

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
    doc_type: str | None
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
            doc_type=document.doc_type,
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


class TextLine(BaseModel):
    text: str
    bbox: list[float]
    conf: float


class PageTextOut(BaseModel):
    page_no: int
    source: str
    mean_conf: float
    skew_deg: float
    lines: list[TextLine]


def _schema_order(doc_type: str, data: dict[str, Any]) -> dict[str, Any]:
    """Fields in the order the document type's schema lists them (PostgreSQL's JSONB does not
    keep key order)."""
    from app.extraction import schema as schemas

    spec = schemas.registry().get(doc_type)
    if spec is None:
        return data
    order = [f.name for f in spec.fields] + [t.name for t in spec.tables]
    ordered = {key: data[key] for key in order if key in data}
    return ordered | {k: v for k, v in data.items() if k not in ordered}


class ExtractionOut(BaseModel):
    id: uuid.UUID
    version: int
    status: str
    doc_type: str
    classification: dict[str, Any]
    data: dict[str, Any]
    evidence: dict[str, Any]
    provider: str
    model: str
    calls: int
    # Requests sent to the model (retries included) and whether any answer had to be asked for
    # again because it did not fit the schema.
    attempts: int
    repaired: bool
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float | None
    findings: list[dict[str, Any]]
    route: str | None
    reasons: list[str]
    created_at: datetime

    @classmethod
    def of(cls, run: Extraction) -> ExtractionOut:
        return cls(
            id=run.id,
            version=run.version,
            status=run.status,
            doc_type=run.doc_type,
            classification=run.classification,
            data=_schema_order(run.doc_type, run.data),
            evidence=run.evidence,
            provider=run.provider,
            model=run.model,
            calls=run.calls,
            attempts=sum(
                int(part.get("attempts", 1)) for part in run.raw or [] if "answer" in part
            ),
            repaired=any(part.get("repaired") for part in run.raw or []),
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            latency_ms=run.latency_ms,
            cost_usd=run.cost_usd,
            findings=run.findings or [],
            route=run.route,
            reasons=run.reasons or [],
            created_at=run.created_at,
        )


class ReviewItem(BaseModel):
    document: DocumentOut
    extraction_version: int
    reasons: list[str]
    findings: list[dict[str, Any]]


class ReviewRequest(BaseModel):
    """Approve (optionally with corrected values) or reject (with a note)."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    corrections: dict[str, Any] = Field(default_factory=dict, max_length=60)
    line_items: list[dict[str, Any]] | None = Field(None, max_length=500)
    note: str | None = Field(None, max_length=500)


class CorrectionOut(ORM):
    field: str
    old_value: Any
    new_value: Any
    user_id: uuid.UUID | None
    created_at: datetime


class MasterDataBundle(BaseModel):
    """Replaces each kind that is present; kinds that are left out stay as they are."""

    model_config = ConfigDict(extra="forbid")

    vendors: list[dict[str, Any]] | None = Field(None, max_length=100_000)
    purchase_orders: list[dict[str, Any]] | None = Field(None, max_length=100_000)
    goods_receipts: list[dict[str, Any]] | None = Field(None, max_length=100_000)
    companies: list[dict[str, Any]] | None = Field(None, max_length=1_000)


class DeliveryOut(ORM):
    target: str
    status: str
    attempts: int
    external_id: str | None
    remote_id: str | None
    http_status: int | None
    last_error: str | None
    delivered_at: datetime | None
    created_at: datetime
    updated_at: datetime
