"""Accepted documents reach the ERP and the webhook receiver (the demo ERP, in-process)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.config import get_settings
from app.integrations.netsuite import NetSuiteClient
from app.services import deliveries
from tests.integration.test_review import ANSWER, INVOICE, MASTER, _doc, drain, model  # noqa: F401

ADMIN = {"X-Admin-Token": "erp-admin"}


@pytest.fixture
def erp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_db: Engine) -> Iterator[TestClient]:
    from erp_demo import app as erp_app

    monkeypatch.setenv("ERP_DEMO_DB", str(tmp_path / "erp.sqlite3"))
    monkeypatch.setenv("ERP_DEMO_TOKEN", "erp-token")
    monkeypatch.setenv("ERP_DEMO_ADMIN_TOKEN", "erp-admin")
    monkeypatch.setenv("ERP_DEMO_WEBHOOK_SECRET", "hook-secret")
    monkeypatch.setenv("EXTRACT_ERP_PROVIDER", "netsuite")
    monkeypatch.setenv("EXTRACT_ERP_BASE_URL", "http://erp")
    monkeypatch.setenv("EXTRACT_ERP_TOKEN", "erp-token")
    monkeypatch.setenv("EXTRACT_WEBHOOK_URL", "http://erp/sink/webhook")
    monkeypatch.setenv("EXTRACT_WEBHOOK_SECRET", "hook-secret")
    get_settings.cache_clear()
    erp_app.STATE.clear()
    with TestClient(erp_app.app) as client:
        transport = client._transport
        monkeypatch.setattr(deliveries, "WEBHOOK_TRANSPORT", transport)
        monkeypatch.setattr(
            deliveries,
            "erp_client",
            lambda s: NetSuiteClient(s.erp_base_url, "erp-token", transport=transport),
        )
        client.put("/admin/seed", headers=ADMIN, json={
            "vendors": [{"id": "V001", "name": "Northwind Paper Supplies Ltd",
                         "tax_id": "GB980780684", "iban": "GB82WEST12345698765432",
                         "country": "GB"}]})  # fmt: skip
        yield client
    erp_app.STATE.clear()
    get_settings.cache_clear()


def _bills(erp: TestClient) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = erp.get("/admin/records/vendorBill", headers=ADMIN).json()
    return result


def test_an_accepted_invoice_reaches_the_erp_and_the_webhook(
    api: TestClient,
    admin: dict[str, str],
    reviewer: dict[str, str],
    model: dict[str, Any],  # noqa: F811
    erp: TestClient,
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    detail = api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()
    assert detail["status"] == "exported"
    rows = api.get(f"/api/v1/documents/{doc_id}/deliveries", headers=reviewer).json()
    assert sorted((d["target"], d["status"]) for d in rows) == [
        ("erp", "delivered"), ("webhook", "delivered"),
    ]  # fmt: skip
    erp_row = next(d for d in rows if d["target"] == "erp")
    assert erp_row["external_id"] == "inv-V001-INV-2026-0042"
    bills = _bills(erp)
    assert len(bills) == 1
    assert bills[0]["entity"] == {"id": "V001"} and bills[0]["custbody_total"] == "294.00"
    inbox = erp.get("/admin/inbox", headers=ADMIN).json()
    assert [m["valid"] for m in inbox] == [True]
    assert inbox[0]["body"]["document"]["reference"] == detail["reference"]

    # A correction after export: a new version, delivered again, the same ERP record updated.
    body = {"decision": "approve", "corrections": {"due_date": "2026-12-16"}}
    assert (
        api.post(f"/api/v1/documents/{doc_id}/review", headers=reviewer, json=body).status_code
        == 200
    )
    drain()
    bills = _bills(erp)
    assert len(bills) == 1 and bills[0]["dueDate"] == "2026-12-16"
    assert len(api.get(f"/api/v1/documents/{doc_id}/deliveries", headers=reviewer).json()) == 4


def test_erp_outages_are_retried(
    api: TestClient,
    admin: dict[str, str],
    reviewer: dict[str, str],
    model: dict[str, Any],  # noqa: F811
    erp: TestClient,
    clean_db: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXTRACT_WORKER_BACKOFF_BASE_S", "60")  # the retry waits
    get_settings.cache_clear()
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    erp.post(
        "/admin/faults",
        headers=ADMIN,
        json={"path": "/services/rest/record/v1/vendorBill", "status": 503, "count": 1},
    )
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    rows = api.get(f"/api/v1/documents/{doc_id}/deliveries", headers=reviewer).json()
    erp_row = next(d for d in rows if d["target"] == "erp")
    assert erp_row["status"] == "pending" and "http_503" in erp_row["last_error"]
    assert _bills(erp) == []
    with clean_db.begin() as conn:  # the retry is due now instead of after the backoff
        conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
    drain()
    rows = api.get(f"/api/v1/documents/{doc_id}/deliveries", headers=reviewer).json()
    assert next(d for d in rows if d["target"] == "erp")["status"] == "delivered"
    assert len(_bills(erp)) == 1
    assert api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()["status"] == "exported"


def test_a_vendor_unknown_to_the_erp_fails_visibly(
    api: TestClient,
    admin: dict[str, str],
    reviewer: dict[str, str],
    model: dict[str, Any],  # noqa: F811
    erp: TestClient,
) -> None:
    master = MASTER | {"vendors": [MASTER["vendors"][0] | {"id": "V999"}]}
    api.put("/api/v1/master-data", headers=admin, json=master)
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    rows = api.get(f"/api/v1/documents/{doc_id}/deliveries", headers=reviewer).json()
    erp_row = next(d for d in rows if d["target"] == "erp")
    assert erp_row["status"] == "failed"
    assert "http_400" in erp_row["last_error"]
    # The document stays accepted; the webhook still went out.
    assert (
        api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()["status"] == "auto_accepted"
    )
    assert next(d for d in rows if d["target"] == "webhook")["status"] == "delivered"


def test_master_data_sync_from_the_erp(erp: TestClient) -> None:
    from app.db.session import session_scope
    from app.services import master

    with session_scope() as db:
        assert deliveries.sync_master(db, get_settings()) == {
            "vendors": 1, "purchase_orders": 0, "goods_receipts": 0,
        }  # fmt: skip
    with session_scope() as db:
        assert master.load(db).vendors[0]["tax_id"] == "GB980780684"


def test_exports(
    api: TestClient,
    admin: dict[str, str],
    reviewer: dict[str, str],
    model: dict[str, Any],  # noqa: F811
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    model["vendor_name"] = "Northwind Paper Supplies Ltd"
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    exported = api.get(f"/api/v1/documents/{doc_id}/export.json", headers=reviewer)
    assert exported.headers["content-disposition"].startswith("attachment;")
    assert exported.json()["data"]["total"] == "294.00"
    table = api.get("/api/v1/exports/documents.csv", headers=reviewer)
    assert table.headers["content-type"].startswith("text/csv")
    lines = table.text.strip().splitlines()
    assert lines[0].startswith("reference,document_type,status,invoice_number")
    assert "INV-2026-0042" in lines[1] and "294.00" in lines[1]
    items = api.get("/api/v1/exports/line-items.csv?doc_type=invoice", headers=reviewer).text
    assert "A4 copy paper" in items
    assert Decimal(ANSWER["total"]) == Decimal("294.00")
