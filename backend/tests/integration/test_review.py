from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text

from app.core.config import get_settings
from app.db.session import get_engine
from app.extraction.providers import ExtractionRequest, ProviderResult
from app.worker import main as worker_main
from app.worker.main import Worker
from tests.helpers import make_pdf
from tests.integration.conftest import upload

INVOICE = (
    "Northwind Paper Supplies Ltd\n"
    "VAT No. GB980780684\n"
    "Invoice INV-2026-0042\n"
    "Invoice date: 02/11/2026   Due date: 02/12/2026\n"
    "A4 copy paper  10  24.50  245.00\n"
    "Subtotal 245.00  VAT 20% 49.00  Total due GBP 294.00\n"
    "IBAN GB82 WEST 1234 5698 7654 32"
)
ANSWER: dict[str, Any] = {
    "invoice_number": "INV-2026-0042", "invoice_date": "02/11/2026", "due_date": "02/12/2026",
    "po_number": None, "vendor_name": "Northwind Paper Supplies Ltd", "vendor_address": None,
    "vendor_tax_id": "GB980780684", "vendor_iban": "GB82 WEST 1234 5698 7654 32",
    "customer_name": None, "customer_tax_id": None, "currency": "GBP",
    "subtotal": Decimal("245.00"), "tax_total": Decimal("49.00"), "total": Decimal("294.00"),
    "line_items": [{"description": "A4 copy paper", "quantity": 10, "unit_price": Decimal("24.50"),
                    "tax_rate": 20, "amount": Decimal("245.00")}],
    "tax_lines": [{"rate": 20, "base": Decimal("245.00"), "amount": Decimal("49.00")}],
}  # fmt: skip
MASTER = {
    "vendors": [{"id": "V001", "name": "Northwind Paper Supplies Ltd", "tax_id": "GB980780684",
                 "iban": "GB82WEST12345698765432", "country": "GB"}],
    "companies": [{"name": "Ledgerline Trading Ltd", "tax_id": "GB123456782"}],
    "purchase_orders": [],
    "goods_receipts": [],
}  # fmt: skip


class Scripted:
    name = "scripted"
    model = "scripted-1"

    def __init__(self, answer: dict[str, Any]):
        self.answer = answer

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        del request
        return ProviderResult(dict(self.answer), self.name, self.model, 3, 10, 5)


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The answer the (scripted) model gives; tests change it."""
    answer = dict(ANSWER)
    monkeypatch.setattr(worker_main, "make_provider", lambda _settings: Scripted(answer))
    return answer


def drain() -> None:
    worker = Worker(get_settings(), worker_id="w")
    while worker.run_once():
        pass


def _doc(api: TestClient, headers: dict[str, str], body: str) -> str:
    status, created = upload(api, headers, make_pdf([body]))
    assert status == 201, created
    return str(created["document"]["id"])


def test_master_data_import(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str]
) -> None:
    assert api.put("/api/v1/master-data", headers=reviewer, json=MASTER).status_code == 403
    response = api.put("/api/v1/master-data", headers=admin, json=MASTER)
    assert response.json() == {"vendors": 1, "companies": 1, "purchase_orders": 0,
                               "goods_receipts": 0}  # fmt: skip
    assert api.get("/api/v1/master-data", headers=reviewer).json()["vendors"] == 1
    repeated = {"vendors": MASTER["vendors"] * 2}
    assert api.put("/api/v1/master-data", headers=admin, json=repeated).status_code == 422


def test_a_clean_known_invoice_is_accepted_automatically(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    detail = api.get(f"/api/v1/documents/{doc_id}", headers=reviewer).json()
    run = api.get(f"/api/v1/documents/{doc_id}/extraction", headers=reviewer).json()
    assert (detail["status"], run["route"], run["reasons"], run["findings"]) == (
        "auto_accepted", "auto_accept", [], [],
    )  # fmt: skip
    assert run["data"]["invoice_date"] == "2026-11-02"  # printed form parsed by the service
    assert list(run["data"])[:3] == ["invoice_number", "invoice_date", "due_date"]  # schema order


def test_findings_send_documents_to_review(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    model["total"] = Decimal("295.00")
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    run = api.get(f"/api/v1/documents/{doc_id}/extraction", headers=reviewer).json()
    assert run["route"] == "review"
    assert "rule:total_mismatch" in run["reasons"]
    # 295.00 is not printed: the value is ungrounded, so its confidence is low as well.
    assert "low_confidence:total" in run["reasons"]
    queue = api.get("/api/v1/review/queue", headers=reviewer).json()
    assert [item["document"]["id"] for item in queue["items"]] == [doc_id]
    assert queue["items"][0]["findings"][0]["code"] == "total_mismatch"


def test_the_queue_shows_the_newest_run_with_a_fixed_number_of_queries(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    model["total"] = Decimal("295.00")
    first = _doc(api, reviewer, INVOICE)
    drain()
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(args[2])

    event.listen(get_engine(), "before_cursor_execute", count)
    try:
        api.get("/api/v1/review/queue", headers=reviewer)
        with_one = len(statements)
        others = [_doc(api, reviewer, f"{INVOICE}\nCopy {i}") for i in range(3)]
        drain()
        assert api.post(f"/api/v1/documents/{first}/extract", headers=admin).status_code == 202
        drain()
        statements.clear()
        queue = api.get("/api/v1/review/queue", headers=reviewer).json()
        # k6 (phase 6): the queue loaded each document's whole extraction, one query each.
        assert len(statements) == with_one
    finally:
        event.remove(get_engine(), "before_cursor_execute", count)
    versions = {item["document"]["id"]: item["extraction_version"] for item in queue["items"]}
    assert versions == {first: 2} | dict.fromkeys(others, 1)
    assert all(item["findings"] for item in queue["items"])


def test_the_same_invoice_twice_is_a_duplicate(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    first = _doc(api, reviewer, INVOICE)
    drain()
    second = _doc(api, reviewer, INVOICE + "\nCopy")  # other bytes, same invoice
    drain()
    runs = [api.get(f"/api/v1/documents/{d}/extraction", headers=reviewer).json()
            for d in (first, second)]  # fmt: skip
    assert runs[0]["route"] == "auto_accept"
    assert runs[1]["reasons"] == ["rule:duplicate_invoice"]
    assert "DOC-1001" in runs[1]["findings"][0]["message"]


def test_own_company_as_vendor_is_flagged(
    api: TestClient, admin: dict[str, str], reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    model["vendor_tax_id"] = "GB123456782"
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    run = api.get(f"/api/v1/documents/{doc_id}/extraction", headers=reviewer).json()
    assert "rule:vendor_is_own_company" in run["reasons"]


def test_approve_with_corrections(
    api: TestClient,
    admin: dict[str, str],
    reviewer: dict[str, str],
    viewer: dict[str, str],
    model: dict[str, Any],
    clean_db: Engine,
) -> None:
    api.put("/api/v1/master-data", headers=admin, json=MASTER)
    model["total"] = Decimal("295.00")
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    body = {"decision": "approve", "corrections": {"total": "294.00"}, "note": "checked"}
    assert (
        api.post(f"/api/v1/documents/{doc_id}/review", headers=viewer, json=body).status_code == 403
    )
    bad = {"decision": "approve", "corrections": {"passport": "x"}}
    assert (
        api.post(f"/api/v1/documents/{doc_id}/review", headers=reviewer, json=bad).status_code
        == 422
    )
    approved = api.post(f"/api/v1/documents/{doc_id}/review", headers=reviewer, json=body)
    assert approved.json()["status"] == "approved"
    run = api.get(f"/api/v1/documents/{doc_id}/extraction", headers=reviewer).json()
    assert (run["version"], run["provider"], run["route"]) == (2, "review", "reviewed")
    assert (run["attempts"], run["repaired"]) == (0, False)  # a person, not a model call
    assert run["data"]["total"] == "294.00"
    assert run["findings"] == []  # the rules ran again on the corrected values
    corrections = api.get(f"/api/v1/documents/{doc_id}/corrections", headers=reviewer).json()
    assert [(c["field"], c["old_value"], c["new_value"]) for c in corrections] == [
        ("total", "295.00", "294.00")
    ]
    again = api.post(f"/api/v1/documents/{doc_id}/review", headers=reviewer, json=body)
    assert again.status_code == 409
    with clean_db.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_events")).scalars().all()
    assert "document.approved" in actions


def test_reject_needs_a_note(
    api: TestClient, reviewer: dict[str, str], model: dict[str, Any]
) -> None:
    doc_id = _doc(api, reviewer, INVOICE)
    drain()
    path = f"/api/v1/documents/{doc_id}/review"
    assert api.post(path, headers=reviewer, json={"decision": "reject"}).status_code == 422
    rejected = api.post(path, headers=reviewer, json={"decision": "reject", "note": "not ours"})
    assert rejected.json()["status"] == "rejected"
    assert api.get("/api/v1/review/queue", headers=reviewer).json()["total"] == 0
