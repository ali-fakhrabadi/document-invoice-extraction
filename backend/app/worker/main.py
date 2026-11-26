"""Worker: claims jobs from the PostgreSQL queue and runs them.

    python -m app.worker.main

Each document goes through three jobs, each retried on its own:
``inspect`` (page count, text layer) -> ``read_text`` (text layer or OCR, page images) ->
``extract`` (classification, model, normalisation, evidence). Parsing runs in sandboxed child
processes; the model call runs here. Several workers can run at once (``SKIP LOCKED``).
A heartbeat thread keeps the container health check green during long model calls; SIGTERM
lets the current job finish, then the worker exits.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from pathlib import Path
from types import FrameType
from typing import Any

from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.models import Document, DocumentPage, DocumentStatus, JobKind, MediaType
from app.db.session import session_scope
from app.extraction import pipeline
from app.extraction.providers import ProviderError, make_provider
from app.intake import storage
from app.integrations.netsuite import DeliveryError
from app.services import audit, deliveries, jobs, validation
from app.services import extraction as store
from app.worker.inspect import InspectionError
from app.worker.sandbox import run_inspection, run_task

log = logging.getLogger("extract.worker")
SWEEP_INTERVAL_S = 300
# Status while a job of this kind runs; delivery jobs leave the status alone.
PROCESSING = {
    JobKind.INSPECT: DocumentStatus.PREPROCESSING,
    JobKind.READ_TEXT: DocumentStatus.PREPROCESSING,
    JobKind.EXTRACT: DocumentStatus.EXTRACTING,
}


class JobFailed(Exception):
    def __init__(self, code: str, message: str, *, permanent: bool):
        super().__init__(message)
        self.code = code
        self.message = message
        self.permanent = permanent


class Worker:
    def __init__(self, settings: Settings, worker_id: str | None = None):
        self.settings = settings
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stopping = False

    def heartbeat(self) -> None:
        try:
            Path(self.settings.worker_heartbeat_file).touch()
        except OSError:
            log.warning("heartbeat file not writable")

    # --- one job --------------------------------------------------------------------------
    def run_once(self) -> bool:
        """Claim and run one job. Returns False when no job was due."""
        with session_scope() as db:
            claimed = jobs.claim(db, self.settings, self.worker_id)
            if claimed is None:
                return False
            document = db.get(Document, claimed.document_id)
            if document is not None and claimed.kind in PROCESSING:
                document.status = PROCESSING[claimed.kind]
        started = time.perf_counter()
        context = {
            "job_id": str(claimed.id),
            "kind": claimed.kind.value,
            "document_id": str(claimed.document_id),
            "attempt": claimed.attempt,
            "correlation_id": claimed.correlation_id,
        }
        log.info("job started", extra=context)
        handler = {
            JobKind.INSPECT: self._inspect,
            JobKind.READ_TEXT: self._read_text,
            JobKind.EXTRACT: self._extract,
            JobKind.DELIVER_WEBHOOK: self._deliver,
            JobKind.PUSH_ERP: self._deliver,
        }[claimed.kind]
        try:
            handler(claimed, started)
        except JobFailed as exc:
            self._failed(claimed, exc)
        except InspectionError as exc:
            self._failed(claimed, JobFailed(exc.code, exc.message, permanent=exc.permanent))
        except ProviderError as exc:
            self._failed(claimed, JobFailed(exc.code, exc.message, permanent=not exc.transient))
        except Exception as exc:
            log.exception("job crashed", extra=context)
            self._failed(claimed, JobFailed("internal_error", type(exc).__name__, permanent=False))
        return True

    def _document(self, claimed: jobs.Claimed) -> tuple[str, str, bool | None, int | None]:
        with session_scope() as db:
            document = db.get(Document, claimed.document_id)
            if document is None:
                raise JobFailed("document_gone", "The document was deleted", permanent=True)
            return (
                document.sha256,
                document.media_type.value,
                document.has_text_layer,
                document.page_count,
            )

    def _path(self, sha256: str) -> str:
        path = storage.path_for(self.settings.storage_dir, sha256)
        if not path.is_file():
            raise JobFailed("file_missing", "The stored file is missing", permanent=True)
        return str(path)

    def _finish(
        self,
        claimed: jobs.Claimed,
        started: float,
        status: DocumentStatus | None,
        action: str,
        details: dict[str, Any],
        apply: Any = None,
        follow_up: JobKind | None = None,
    ) -> None:
        duration_ms = int((time.perf_counter() - started) * 1000)
        with session_scope() as db:
            if not jobs.complete(db, claimed.id, self.worker_id, duration_ms):
                log.warning("job no longer held; result dropped", extra={"job_id": str(claimed.id)})
                return
            document = db.get(Document, claimed.document_id, with_for_update=True)
            if document is None:
                return
            if apply is not None:
                apply(db, document)
            if status is not None:
                document.status = status
            document.error_code = None
            document.error_message = None
            audit.record(
                db,
                action,
                actor_type="worker",
                document_id=document.id,
                correlation_id=claimed.correlation_id,
                details=details | {"duration_ms": duration_ms},
            )
            if follow_up is not None:
                jobs.enqueue(db, self.settings, follow_up, document.id, claimed.correlation_id)
        log.info("job done", extra={"job_id": str(claimed.id), "duration_ms": duration_ms})

    def _inspect(self, claimed: jobs.Claimed, started: float) -> None:
        sha256, media_type, _, _ = self._document(claimed)
        result = run_inspection(
            self._path(sha256),
            media_type,
            max_pages=self.settings.max_pages,
            max_pixels=self.settings.max_image_pixels,
            timeout_s=self.settings.worker_task_timeout_s,
            memory_mb=self.settings.worker_task_memory_mb,
            on_wait=self.heartbeat,
        )

        def apply(db: Any, document: Document) -> None:
            db.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
            for page in result.pages:
                db.add(
                    DocumentPage(
                        document_id=document.id,
                        page_no=page.page_no,
                        width_pt=page.width_pt,
                        height_pt=page.height_pt,
                        text_chars=page.text_chars,
                        text_source=page.text_source,
                    )
                )
            document.page_count = result.page_count
            document.has_text_layer = result.has_text_layer

        self._finish(
            claimed,
            started,
            DocumentStatus.PREPROCESSING,
            "document.inspected",
            {"pages": result.page_count, "text_layer": result.has_text_layer},
            apply,
            JobKind.READ_TEXT,
        )

    def _read_text(self, claimed: jobs.Claimed, started: float) -> None:
        sha256, media_type, _, _ = self._document(claimed)
        result = run_task(
            "read_text",
            {
                "path": self._path(sha256),
                "media_type": media_type,
                "languages": self.settings.ocr_languages,
            },
            timeout_s=self.settings.ocr_timeout_s,
            memory_mb=self.settings.ocr_memory_mb,
            on_wait=self.heartbeat,
        )
        pages = result["pages"]
        store.write_previews(self.settings, claimed.document_id, result["previews"])

        def apply(db: Any, document: Document) -> None:
            store.save_page_texts(db, document.id, pages)

        self._finish(
            claimed,
            started,
            DocumentStatus.PREPROCESSED,
            "document.text_read",
            {
                "pages": len(pages),
                "ocr_pages": sum(1 for p in pages if p["source"] == "ocr"),
                "mean_ocr_conf": [p["mean_conf"] for p in pages],
            },
            apply,
            JobKind.EXTRACT,
        )

    def _extract(self, claimed: jobs.Claimed, started: float) -> None:
        sha256, media_type, has_text_layer, page_count = self._document(claimed)
        with session_scope() as db:
            pages = store.page_texts(db, claimed.document_id)
        if not pages:
            raise JobFailed("no_text", "The document has no text pages", permanent=True)
        provider = make_provider(self.settings)
        images: list[bytes] = []
        pdf: bytes | None = None
        if provider.name in ("anthropic", "openai"):
            images = store.read_previews(self.settings, claimed.document_id, page_count or 0)
            if provider.name == "anthropic" and media_type == MediaType.PDF and has_text_layer:
                pdf = Path(self._path(sha256)).read_bytes()
        outcome = pipeline.extract(pages, provider, self.settings, page_images=images, pdf=pdf)

        routed: dict[str, Any] = {}

        def apply(db: Any, document: Document) -> None:
            findings, decision = validation.evaluate(
                db, self.settings, document, outcome.doc_type, outcome.status,
                outcome.data, outcome.evidence,
            )  # fmt: skip
            store.save_extraction(
                db, document.id, outcome, [f.to_dict() for f in findings], decision.route,
                decision.reasons,
            )  # fmt: skip
            document.doc_type = outcome.doc_type
            document.status = (
                DocumentStatus.AUTO_ACCEPTED
                if decision.route == "auto_accept"
                else DocumentStatus.NEEDS_REVIEW
            )
            routed.update(route=decision.route, reasons=decision.reasons)
            if decision.route == "auto_accept":
                routed["deliveries"] = deliveries.queue_for(
                    db, self.settings, document, claimed.correlation_id
                )

        self._finish(
            claimed,
            started,
            None,
            "document.extracted",
            {
                "doc_type": outcome.doc_type,
                "status": outcome.status,
                "provider": outcome.provider,
                "model": outcome.model,
                "calls": outcome.calls,
                "input_tokens": outcome.input_tokens,
                "output_tokens": outcome.output_tokens,
                "model_ms": outcome.latency_ms,
            },
            apply,
        )
        if routed:
            log.info("document routed", extra={"job_id": str(claimed.id)} | routed)

    def _deliver(self, claimed: jobs.Claimed, started: float) -> None:
        try:
            with session_scope() as db:
                deliveries.deliver(
                    db, self.settings, claimed.document_id, claimed.kind, claimed.attempt,
                    claimed.correlation_id,
                )  # fmt: skip
                duration_ms = int((time.perf_counter() - started) * 1000)
                if not jobs.complete(db, claimed.id, self.worker_id, duration_ms):
                    log.warning("job no longer held", extra={"job_id": str(claimed.id)})
        except DeliveryError as exc:
            raise JobFailed(exc.code, exc.message, permanent=not exc.transient) from exc

    def _failed(self, claimed: jobs.Claimed, exc: JobFailed) -> None:
        if claimed.kind not in PROCESSING:
            # A failed delivery is recorded on the delivery row; the document stays accepted.
            with session_scope() as db:
                dead = jobs.fail(db, self.settings, claimed.id, self.worker_id,
                                 f"{exc.code}: {exc.message}", permanent=exc.permanent)  # fmt: skip
            log.warning("delivery failed", extra={"job_id": str(claimed.id), "code": exc.code,
                                                  "dead": dead})  # fmt: skip
            return
        with session_scope() as db:
            dead = jobs.fail(
                db,
                self.settings,
                claimed.id,
                self.worker_id,
                f"{exc.code}: {exc.message}",
                permanent=exc.permanent,
            )
            if dead is None:
                return
            document = db.get(Document, claimed.document_id, with_for_update=True)
            if document is None:
                return
            document.error_code = exc.code[:40]
            document.error_message = exc.message[:300]
            if dead:
                document.status = DocumentStatus.FAILED
            elif claimed.kind == JobKind.EXTRACT:
                document.status = DocumentStatus.PREPROCESSED
            else:
                document.status = DocumentStatus.RECEIVED
            audit.record(
                db,
                f"document.{claimed.kind.value}_failed"
                if dead
                else f"document.{claimed.kind.value}_retry",
                outcome="failure",
                actor_type="worker",
                document_id=document.id,
                correlation_id=claimed.correlation_id,
                details={"code": exc.code, "attempt": claimed.attempt, "permanent": exc.permanent},
            )
        log.warning("job failed", extra={"job_id": str(claimed.id), "code": exc.code, "dead": dead})

    # --- loop -----------------------------------------------------------------------------
    def _stop(self, _signum: int, _frame: FrameType | None) -> None:
        self.stopping = True

    def _beat(self) -> None:
        while not self.stopping:
            self.heartbeat()
            time.sleep(10)

    def sweep(self) -> None:
        """Housekeeping when idle: page images of deleted documents."""
        with session_scope() as db:
            removed = store.sweep_previews(db, self.settings)
        if removed:
            log.info("page images of deleted documents removed", extra={"documents": removed})

    def sync_master(self) -> None:
        """Refresh the master data from the ERP (when one is configured)."""
        try:
            with session_scope() as db:
                counts = deliveries.sync_master(db, self.settings)
            if counts:
                log.info("master data synced from the ERP", extra=counts)
        except DeliveryError as exc:
            log.warning("master data sync failed", extra={"code": exc.code})

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        threading.Thread(target=self._beat, name="heartbeat", daemon=True).start()
        log.info("worker started", extra={"worker_id": self.worker_id})
        last_sweep = 0.0
        last_sync = -1e9
        sync_every = self.settings.erp_sync_interval_s
        while not self.stopping:
            try:
                busy = self.run_once()
                if not busy and time.monotonic() - last_sweep > SWEEP_INTERVAL_S:
                    self.sweep()
                    last_sweep = time.monotonic()
                if not busy and sync_every and time.monotonic() - last_sync > sync_every:
                    last_sync = time.monotonic()
                    self.sync_master()
            except Exception:
                log.exception("worker round failed")
                busy = False
            if not busy:
                time.sleep(self.settings.worker_poll_s)
        log.info("worker stopped", extra={"worker_id": self.worker_id})


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    Worker(settings).run()


if __name__ == "__main__":
    main()
