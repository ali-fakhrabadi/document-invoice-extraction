"""Worker: claims jobs from the PostgreSQL queue and runs them.

    python -m app.worker.main

Several workers can run at once (``FOR UPDATE SKIP LOCKED``). The loop touches a heartbeat
file that the container health check reads, also while a long job is running. SIGTERM lets
the current job finish, then the worker exits.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import uuid
from pathlib import Path
from types import FrameType

from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.models import Document, DocumentPage, DocumentStatus, JobKind
from app.db.session import session_scope
from app.intake import storage
from app.services import audit, jobs
from app.worker.inspect import InspectionError
from app.worker.sandbox import run_inspection

log = logging.getLogger("extract.worker")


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

    def run_once(self) -> bool:
        """Claim and run one job. Returns False when no job was due."""
        with session_scope() as db:
            claimed = jobs.claim(db, self.settings, self.worker_id)
            if claimed is None:
                return False
            document = db.get(Document, claimed.document_id)
            if document is not None:
                document.status = DocumentStatus.PREPROCESSING
        started = time.perf_counter()
        log.info(
            "job started",
            extra={
                "job_id": str(claimed.id),
                "kind": claimed.kind.value,
                "document_id": str(claimed.document_id),
                "attempt": claimed.attempt,
                "correlation_id": claimed.correlation_id,
            },
        )
        if claimed.kind == JobKind.INSPECT:
            self._inspect(claimed, started)
        return True

    def _inspect(self, claimed: jobs.Claimed, started: float) -> None:
        with session_scope() as db:
            document = db.get(Document, claimed.document_id)
            if document is None:
                jobs.fail(
                    db, self.settings, claimed.id, self.worker_id, "document gone", permanent=True
                )
                return
            sha256, media_type = document.sha256, document.media_type.value
        path = storage.path_for(self.settings.storage_dir, sha256)
        try:
            if not path.is_file():
                raise InspectionError("file_missing", "The stored file is missing", permanent=True)
            result = run_inspection(
                str(path),
                media_type,
                max_pages=self.settings.max_pages,
                max_pixels=self.settings.max_image_pixels,
                timeout_s=self.settings.worker_task_timeout_s,
                memory_mb=self.settings.worker_task_memory_mb,
                on_wait=self.heartbeat,
            )
        except InspectionError as exc:
            self._failed(claimed, exc)
            return
        duration_ms = int((time.perf_counter() - started) * 1000)
        with session_scope() as db:
            if not jobs.complete(db, claimed.id, self.worker_id, duration_ms):
                log.warning("job no longer held; result dropped", extra={"job_id": str(claimed.id)})
                return
            document = db.get(Document, claimed.document_id, with_for_update=True)
            if document is None:
                return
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
            document.status = DocumentStatus.PREPROCESSED
            document.error_code = None
            document.error_message = None
            audit.record(
                db,
                "document.preprocessed",
                actor_type="worker",
                document_id=document.id,
                correlation_id=claimed.correlation_id,
                details={
                    "pages": result.page_count,
                    "text_layer": result.has_text_layer,
                    "duration_ms": duration_ms,
                },
            )
        log.info(
            "job done",
            extra={
                "job_id": str(claimed.id),
                "duration_ms": duration_ms,
                "pages": result.page_count,
            },
        )

    def _failed(self, claimed: jobs.Claimed, exc: InspectionError) -> None:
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
            document.error_code = exc.code
            document.error_message = exc.message[:300]
            document.status = DocumentStatus.FAILED if dead else DocumentStatus.RECEIVED
            audit.record(
                db,
                "document.preprocess_failed" if dead else "document.preprocess_retry",
                outcome="failure",
                actor_type="worker",
                document_id=document.id,
                correlation_id=claimed.correlation_id,
                details={"code": exc.code, "attempt": claimed.attempt, "permanent": exc.permanent},
            )
        log.warning(
            "job failed",
            extra={"job_id": str(claimed.id), "code": exc.code, "dead": dead},
        )

    def _stop(self, _signum: int, _frame: FrameType | None) -> None:
        self.stopping = True

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        log.info("worker started", extra={"worker_id": self.worker_id})
        while not self.stopping:
            self.heartbeat()
            try:
                busy = self.run_once()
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
