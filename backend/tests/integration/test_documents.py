from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.helpers import INVOICE_TEXT, make_image, make_pdf
from tests.integration.conftest import upload

STORAGE = Path(os.environ["EXTRACT_STORAGE_DIR"])


def test_upload_stores_the_file_and_queues_a_job(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    data = make_pdf([INVOICE_TEXT])
    status, body = upload(api, reviewer, data, filename="../Invoice 42.pdf")
    assert status == 201, body
    document = body["document"]
    assert body["duplicate"] is False
    assert document["reference"] == "DOC-1001"
    assert document["status"] == "received"
    assert document["media_type"] == "application/pdf"
    assert document["original_filename"] == "Invoice 42.pdf"
    sha256 = hashlib.sha256(data).hexdigest()
    assert document["sha256"] == sha256
    assert (STORAGE / sha256[:2] / sha256).read_bytes() == data
    with clean_db.connect() as conn:
        jobs = conn.execute(text("SELECT kind, status, attempts FROM jobs")).all()
        audit = conn.execute(text("SELECT action FROM audit_events")).scalars().all()
    assert [tuple(j) for j in jobs] == [("inspect", "queued", 0)]
    assert "document.received" in audit


def test_same_bytes_twice_is_one_document(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    data = make_image("PNG")
    first_status, first = upload(api, reviewer, data, "scan.png", "image/png")
    second_status, second = upload(api, reviewer, data, "other-name.png", "image/png")
    assert (first_status, second_status) == (201, 200)
    assert second["duplicate"] is True
    assert second["document"]["id"] == first["document"]["id"]
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM documents")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar() == 1


def test_type_comes_from_the_content(api: TestClient, reviewer: dict[str, str]) -> None:
    # A PNG named .pdf and sent as application/pdf is stored as a PNG.
    status, body = upload(api, reviewer, make_image("PNG"), "invoice.pdf", "application/pdf")
    assert status == 201
    assert body["document"]["media_type"] == "image/png"
    assert body["document"]["original_filename"] == "invoice.png"


@pytest.mark.parametrize(
    "data",
    [b"<html><script>alert(1)</script></html>", b"PK\x03\x04zip", b""],
    ids=["html", "zip", "empty"],
)
def test_other_files_are_refused(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine, data: bytes
) -> None:
    status, body = upload(api, reviewer, data, "invoice.pdf")
    assert status == 415
    assert body["error"]["code"] == "unsupported_media_type"
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM documents")).scalar() == 0
    assert [p for p in STORAGE.rglob("*") if p.is_file()] == []


def test_size_limit(
    api: TestClient, reviewer: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("EXTRACT_MAX_UPLOAD_BYTES", "4096")
    get_settings.cache_clear()
    status, body = upload(api, reviewer, b"%PDF-1.4\n" + b"0" * 5000)
    assert status == 413
    assert body["error"]["code"] == "payload_too_large"
    assert [p for p in STORAGE.rglob("*") if p.is_file()] == []


def test_large_json_bodies_are_refused_before_reading(api: TestClient) -> None:
    response = api.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * 70_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_list_filter_and_detail(
    api: TestClient, reviewer: dict[str, str], viewer: dict[str, str]
) -> None:
    upload(api, reviewer, make_pdf(["first document text " * 3]))
    _, second = upload(api, reviewer, make_pdf(["second document text " * 3]))
    listing = api.get("/api/v1/documents", headers=viewer).json()
    assert listing["total"] == 2
    assert listing["items"][0]["id"] == second["document"]["id"]  # newest first
    assert api.get("/api/v1/documents?status=failed", headers=viewer).json()["total"] == 0
    detail = api.get(f"/api/v1/documents/{second['document']['id']}", headers=viewer).json()
    assert detail["pages"] == []
    assert [j["status"] for j in detail["jobs"]] == ["queued"]
    missing = api.get("/api/v1/documents/00000000-0000-0000-0000-000000000000", headers=viewer)
    assert missing.status_code == 404


def test_download_is_an_attachment_with_a_sandbox(
    api: TestClient, reviewer: dict[str, str], viewer: dict[str, str]
) -> None:
    data = make_pdf([INVOICE_TEXT])
    _, body = upload(api, reviewer, data, "Invoice 42.pdf")
    response = api.get(f"/api/v1/documents/{body['document']['id']}/file", headers=viewer)
    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_reprocess_and_delete_are_admin_only(
    api: TestClient,
    reviewer: dict[str, str],
    admin: dict[str, str],
    clean_db: Engine,
) -> None:
    data = make_pdf([INVOICE_TEXT])
    _, body = upload(api, reviewer, data)
    doc_id = body["document"]["id"]
    assert api.post(f"/api/v1/documents/{doc_id}/reprocess", headers=reviewer).status_code == 403
    # The first job is still queued: no second one.
    again = api.post(f"/api/v1/documents/{doc_id}/reprocess", headers=admin)
    assert again.status_code == 202
    assert again.json() == {"queued": False}

    assert api.delete(f"/api/v1/documents/{doc_id}", headers=reviewer).status_code == 403
    assert api.delete(f"/api/v1/documents/{doc_id}", headers=admin).status_code == 204
    sha256 = hashlib.sha256(data).hexdigest()
    assert not (STORAGE / sha256[:2] / sha256).exists()
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM documents")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar() == 0
        # The audit trail outlives the document.
        actions = conn.execute(text("SELECT action FROM audit_events")).scalars().all()
    assert "document.deleted" in actions
    # The same file can be uploaded again after a delete.
    assert upload(api, reviewer, data)[0] == 201


def test_health_and_readiness(api: TestClient) -> None:
    assert api.get("/api/health").json()["status"] == "ok"
    ready = api.get("/api/ready")
    assert ready.status_code == 200
    assert ready.headers["x-frame-options"] == "DENY"


def test_page_images_of_deleted_documents_are_swept(
    api: TestClient, reviewer: dict[str, str], admin: dict[str, str]
) -> None:
    from app.core.config import get_settings
    from app.services import extraction as store
    from app.worker.main import Worker

    _, body = upload(api, reviewer, make_pdf([INVOICE_TEXT]))
    doc_id = body["document"]["id"]
    worker = Worker(get_settings(), worker_id="w")
    while worker.run_once():
        pass
    folder = store.preview_dir(get_settings(), uuid.UUID(doc_id))
    assert (folder / "page-1.png").is_file()
    assert api.delete(f"/api/v1/documents/{doc_id}", headers=admin).status_code == 204
    assert folder.is_dir()  # the API cannot write the page-image volume
    worker.sweep()
    assert not folder.exists()
