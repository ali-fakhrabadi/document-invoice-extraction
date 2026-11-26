"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import __version__
from app.api.v1.routes import router as v1
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.db.session import get_engine

log = logging.getLogger("extract.http")
_DOC_PATHS = ("/api/docs", "/api/openapi.json")
_UPLOAD_PATH = "/api/v1/documents"
_MASTER_PATH = "/api/v1/master-data"
_MASTER_LIMIT = 8 * 1024 * 1024
_MULTIPART_OVERHEAD = 64 * 1024
_REQUEST_ID_OK = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")


def _request_id(header: str | None) -> str:
    if header and len(header) <= 64 and set(header) <= _REQUEST_ID_OK:
        return header
    return uuid.uuid4().hex


def _error(code: str, message: str, request_id: str, status: int) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request_id}},
        status_code=status,
    )


def _body_limit_error(request: Request, settings: Settings, request_id: str) -> Response | None:
    """Reject oversized bodies before they are read. Uploads may be large but must declare
    their length; the upload handler also counts the bytes it actually receives."""
    if request.method not in ("POST", "PUT", "PATCH"):
        return None
    is_upload = request.method == "POST" and request.url.path == _UPLOAD_PATH
    if is_upload:
        limit = settings.max_upload_bytes + _MULTIPART_OVERHEAD
    elif request.url.path == _MASTER_PATH:
        limit = _MASTER_LIMIT  # an admin import of vendors and purchase orders
    else:
        limit = settings.max_body_bytes
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        if is_upload:
            return _error("length_required", "Content-Length is required", request_id, 411)
        return None
    if int(length) > limit:
        return _error("payload_too_large", "Request body too large", request_id, 413)
    return None


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="Invoice and Document Data Extraction",
        version=__version__,
        description=(
            "Upload invoices, receipts and other business documents (PDF or image); the service "
            "extracts their fields into validated, structured JSON, flags low-confidence fields "
            "for human review and exports the approved data."
        ),
        docs_url="/api/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.enable_docs else None,
    )
    install_error_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.middleware("http")
    async def _request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = _request_id(request.headers.get("x-request-id"))
        request.state.request_id = request_id
        rejected = _body_limit_error(request, settings, request_id)
        started = time.perf_counter()
        response = rejected or await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith(_DOC_PATHS):
            response.headers.setdefault(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
            response.headers["Cache-Control"] = "no-store"
        log.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            },
        )
        return response

    @app.get("/api/health", tags=["ops"])
    def health() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok", "version": __version__}

    @app.get("/api/ready", tags=["ops"])
    def ready() -> JSONResponse:
        """Readiness: the database answers and the schema is migrated."""
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1 FROM documents LIMIT 1"))
        except Exception:  # noqa: BLE001 - any failure means "not ready"
            return JSONResponse({"status": "unavailable", "database": "error"}, status_code=503)
        return JSONResponse({"status": "ready", "database": "ok"})

    app.include_router(v1, prefix="/api/v1")
    return app


app = create_app()
