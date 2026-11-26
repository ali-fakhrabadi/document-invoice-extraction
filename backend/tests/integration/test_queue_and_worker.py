from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.config import get_settings
from app.db.models import JobKind
from app.db.session import session_scope
from app.services import jobs
from app.worker.main import Worker
from tests.helpers import INVOICE_TEXT, make_image, make_pdf
from tests.integration.conftest import upload


def _doc(api: TestClient, headers: dict[str, str], data: bytes, name: str = "a.pdf") -> str:
    status, body = upload(api, headers, data, name)
    assert status == 201, body
    return str(body["document"]["id"])


def _row(engine: Engine, sql: str, **params: object) -> tuple[object, ...]:
    with engine.connect() as conn:
        return tuple(conn.execute(text(sql), params).one())


def test_worker_preprocesses_a_pdf(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    doc_id = _doc(api, reviewer, make_pdf([INVOICE_TEXT, ""]))
    worker = Worker(get_settings(), worker_id="test-worker")
    assert worker.run_once() is True
    assert worker.run_once() is False  # nothing else due

    detail = api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()
    assert detail["status"] == "preprocessed"
    assert detail["page_count"] == 2
    assert detail["has_text_layer"] is False
    assert [p["text_source"] for p in detail["pages"]] == ["text_layer", "needs_ocr"]
    job = detail["jobs"][0]
    assert job["status"] == "done"
    assert job["attempts"] == 1
    assert job["duration_ms"] is not None


def test_worker_handles_images(api: TestClient, reviewer: dict[str, str]) -> None:
    doc_id = _doc(api, reviewer, make_image("TIFF", frames=2), "scan.tif")
    Worker(get_settings(), worker_id="w").run_once()
    detail = api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()
    assert detail["status"] == "preprocessed"
    assert detail["media_type"] == "image/tiff"
    assert [p["text_source"] for p in detail["pages"]] == ["needs_ocr", "needs_ocr"]


def test_a_broken_file_fails_permanently(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    doc_id = _doc(api, reviewer, b"%PDF-1.4\nnot a real pdf body\n")
    Worker(get_settings(), worker_id="w").run_once()
    status, code = _row(
        clean_db, "SELECT status, error_code FROM documents WHERE id = :id", id=doc_id
    )
    assert (status, code) == ("failed", "invalid_pdf")
    job_status, attempts = _row(clean_db, "SELECT status, attempts FROM jobs")
    assert (job_status, attempts) == ("dead", 1)  # permanent: no retry


def test_page_limit_from_settings(
    api: TestClient,
    reviewer: dict[str, str],
    clean_db: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXTRACT_MAX_PAGES", "2")
    get_settings.cache_clear()
    doc_id = _doc(api, reviewer, make_pdf(["page"] * 3))
    Worker(get_settings(), worker_id="w").run_once()
    assert _row(clean_db, "SELECT error_code FROM documents WHERE id = :id", id=doc_id) == (
        "too_many_pages",
    )


def test_transient_failures_are_retried_then_given_up(
    api: TestClient,
    reviewer: dict[str, str],
    clean_db: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker import main as worker_main
    from app.worker.inspect import InspectionError

    def flaky(*_args: object, **_kwargs: object) -> None:
        raise InspectionError("timeout", "Parsing took too long", permanent=False)

    monkeypatch.setattr(worker_main, "run_inspection", flaky)
    doc_id = _doc(api, reviewer, make_pdf([INVOICE_TEXT]))
    settings = get_settings()
    worker = Worker(settings, worker_id="w")
    for attempt in range(1, settings.worker_max_attempts + 1):
        # Make the scheduled retry due now instead of waiting for the backoff.
        with clean_db.begin() as conn:
            conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        assert worker.run_once() is True
        status, _ = _row(
            clean_db, "SELECT status, error_code FROM documents WHERE id = :id", id=doc_id
        )
        if attempt < settings.worker_max_attempts:
            assert status == "received"
            job = _row(clean_db, "SELECT status, run_after > now() FROM jobs")
            assert job == ("queued", True)
    assert _row(clean_db, "SELECT status, attempts FROM jobs") == (
        "dead",
        settings.worker_max_attempts,
    )
    assert _row(clean_db, "SELECT status, error_code FROM documents") == ("failed", "timeout")


def test_two_workers_never_get_the_same_job(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    for i in range(2):
        _doc(api, reviewer, make_pdf([f"document {i} " * 5]))
    settings = get_settings()
    with session_scope() as first, session_scope() as second:
        a = jobs.claim(first, settings, "worker-a")
        b = jobs.claim(second, settings, "worker-b")
        c = jobs.claim(second, settings, "worker-b")
        assert a is not None and b is not None
        assert a.id != b.id
        assert c is None  # the only other job is locked by the first transaction


def test_one_active_job_per_document_and_kind(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    doc_id = uuid.UUID(_doc(api, reviewer, make_pdf([INVOICE_TEXT])))
    with session_scope() as db:
        assert jobs.enqueue(db, get_settings(), JobKind.INSPECT, doc_id, "cid") is False
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar() == 1


def test_an_expired_lease_is_claimed_again_and_the_late_result_ignored(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    _doc(api, reviewer, make_pdf([INVOICE_TEXT]))
    settings = get_settings()
    with session_scope() as db:
        first = jobs.claim(db, settings, "worker-dead")
    assert first is not None
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE jobs SET lease_expires_at = now() - interval '1 second'"))
    with session_scope() as db:
        second = jobs.claim(db, settings, "worker-alive")
    assert second is not None and second.id == first.id and second.attempt == 2
    with session_scope() as db:
        assert jobs.complete(db, first.id, "worker-dead", 10) is False
        assert jobs.complete(db, second.id, "worker-alive", 10) is True


def test_a_job_lost_on_its_last_attempt_fails_the_document(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    doc_id = _doc(api, reviewer, make_pdf([INVOICE_TEXT]))
    expired = datetime.now(UTC) - timedelta(seconds=5)
    with clean_db.begin() as conn:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'running', attempts = max_attempts, "
                "lease_expires_at = :t, locked_by = 'gone'"
            ),
            {"t": expired},
        )
    with session_scope() as db:
        assert jobs.claim(db, get_settings(), "worker") is None
    assert _row(clean_db, "SELECT status FROM jobs") == ("dead",)
    assert _row(clean_db, "SELECT status, error_code FROM documents WHERE id = :id", id=doc_id) == (
        "failed",
        "worker_lost",
    )


def test_reprocess_after_a_failure(
    api: TestClient, reviewer: dict[str, str], admin: dict[str, str]
) -> None:
    doc_id = _doc(api, reviewer, b"%PDF-1.4\nbroken\n")
    Worker(get_settings(), worker_id="w").run_once()
    response = api.post(f"/api/v1/documents/{doc_id}/reprocess", headers=admin)
    assert response.json() == {"queued": True}
    detail = api.get(f"/api/v1/documents/{doc_id}", headers=admin).json()
    assert detail["status"] == "received"
    assert detail["error_code"] is None
    assert [j["status"] for j in detail["jobs"]] == ["dead", "queued"]
