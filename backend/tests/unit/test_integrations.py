"""Exports, webhook signatures, the NetSuite adapter (against recorded shapes) and the demo ERP."""

from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db.models import Document, DocumentStatus, Extraction, MediaType, Source
from app.integrations import exports, netsuite, webhook
from app.integrations.netsuite import DeliveryError, NetSuiteClient


def _pair(**data: Any) -> tuple[Document, Extraction]:
    document = Document(id=uuid.uuid4(), reference=1001, sha256="a" * 64,
                        original_filename="x.pdf", media_type=MediaType.PDF, size_bytes=1,
                        source=Source.UPLOAD, status=DocumentStatus.APPROVED)  # fmt: skip
    run = Extraction(id=uuid.uuid4(), document_id=document.id, version=2, status="extracted",
                     doc_type="invoice", data=data, findings=[], provider="review", model="human",
                     route="reviewed", reasons=[], created_at=datetime.now(UTC))  # fmt: skip
    return document, run


def test_csv_neutralises_formulas_but_keeps_numbers() -> None:
    pair = _pair(invoice_number="=HYPERLINK(\"x\")", vendor_name="@evil", total="-12.50",
                 line_items=[{"description": "+cmd", "amount": "5.00"}])  # fmt: skip
    rows = list(csv.DictReader(io.StringIO(exports.headers_csv([pair]))))
    assert rows[0]["invoice_number"].startswith("'=")
    assert rows[0]["vendor_name"] == "'@evil"
    assert rows[0]["total"] == "-12.50"  # a negative amount is a number, not a formula
    assert rows[0]["reference"] == "DOC-1001"
    lines = list(csv.DictReader(io.StringIO(exports.lines_csv([pair]))))
    assert lines[0]["description"] == "'+cmd" and lines[0]["line"] == "1"


def test_envelope() -> None:
    document, run = _pair(total="10.00")
    body = exports.envelope(document, run)
    assert body["document"]["reference"] == "DOC-1001"
    assert body["provenance"] == body["provenance"] | {"extraction_version": 2, "reviewed": True}
    json.dumps(body)  # serialisable as it is


def test_webhook_signature() -> None:
    body = b'{"a": 1}'
    header = webhook.sign("s3cret", body)
    assert webhook.verify("s3cret", body, header)
    assert not webhook.verify("other", body, header)
    assert not webhook.verify("s3cret", body + b" ", header)
    old = webhook.sign("s3cret", body, int(time.time()) - 600)
    assert not webhook.verify("s3cret", body, old)  # replayed later


def test_webhook_delivery_errors() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(int(request.url.params.get("status", "200")))

    transport = httpx.MockTransport(handler)
    assert webhook.deliver("http://sink/x", "k", b"{}", "key-1", transport=transport) == 200
    assert seen[0].headers["x-idempotency-key"] == "key-1"
    assert webhook.verify("k", b"{}", seen[0].headers["x-extraction-signature"])
    for status, transient in ((503, True), (429, True), (400, False)):
        with pytest.raises(DeliveryError) as info:
            webhook.deliver(f"http://sink/x?status={status}", "k", b"{}", "k", transport=transport)
        assert info.value.transient is transient


# --- NetSuite adapter against recorded response shapes ----------------------------------------
def test_adapter_reads_master_data_and_upserts_by_external_id() -> None:
    records = {
        "vendor": [{"id": "V1", "companyName": "Northwind", "vatRegNumber": "GB980780684",
                    "custentity_iban": "GB82WEST12345698765432", "custentity_country": "GB"}],
        "purchaseOrder": [{"id": "PO-1", "tranId": "PO-1", "entity": {"id": "V1"},
                           "item": {"items": [{"description": "Paper", "quantity": 10,
                                               "rate": 24.5}]}}],
        "itemReceipt": [{"id": "IR-1", "createdFrom": {"id": "PO-1"},
                         "item": {"items": [{"description": "Paper", "quantity": 8}]}}],
    }  # fmt: skip
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path.removeprefix("/services/rest/record/v1/")
        if request.method == "PUT":
            return httpx.Response(
                204, headers={"Location": "https://acct/services/rest/record/v1/vendorBill/9001"}
            )
        kind, _, rid = path.partition("/")
        if rid:
            return httpx.Response(200, json=next(r for r in records[kind] if r["id"] == rid))
        items = [{"id": r["id"]} for r in records[kind]]
        return httpx.Response(200, json={"items": items, "count": len(items), "hasMore": False})

    client = NetSuiteClient("https://acct", "tok", transport=httpx.MockTransport(handler))
    data = client.master_data()
    assert data["vendors"][0] == {"id": "V1", "name": "Northwind", "tax_id": "GB980780684",
                                  "iban": "GB82WEST12345698765432", "country": "GB"}  # fmt: skip
    assert data["purchase_orders"][0]["lines"] == [
        {"description": "Paper", "quantity": "10", "unit_price": "24.5"}
    ]
    assert data["goods_receipts"][0]["lines"][0]["quantity_received"] == "8"
    assert seen[0].headers["authorization"] == "Bearer tok"
    result = client.push("vendorBill", "inv-V1-INV-1", {"entity": {"id": "V1"}})
    assert result.remote_id == "9001"
    assert seen[-1].url.path.endswith("/vendorBill/eid:inv-V1-INV-1")
    assert seen[-1].method == "PUT"


def test_adapter_error_mapping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(int(request.url.path.rsplit("/", 1)[-1].split(":")[-1]))

    client = NetSuiteClient("https://acct", "t", transport=httpx.MockTransport(handler))
    for status, transient in ((429, True), (502, True), (400, False), (401, False)):
        with pytest.raises(DeliveryError) as info:
            client.push("vendorBill", str(status), {})
        assert info.value.transient is transient


def test_bill_body_and_external_id() -> None:
    data = {"invoice_number": "INV/2026 1", "invoice_date": "2026-11-02", "due_date": "2026-12-02",
            "currency": "GBP", "total": "294.00", "po_number": "PO-1",
            "line_items": [{"description": "Paper", "quantity": "10", "unit_price": "24.50",
                            "amount": "245.00", "tax_rate": "20"}]}  # fmt: skip
    assert netsuite.external_id("V1", "INV-2026-1", credit=False) == "inv-V1-INV-2026-1"
    assert netsuite.external_id("V1", "INV-2026-1", credit=True) == "crd-V1-INV-2026-1"
    body = netsuite.bill_body(data, "V1", "DOC-1001", credit=False)
    assert body["entity"] == {"id": "V1"} and body["tranId"] == "INV/2026 1"
    assert body["dueDate"] == "2026-12-02" and body["item"]["items"][0]["rate"] == "24.50"
    credit = netsuite.bill_body(data | {"original_invoice_number": "INV-0"}, "V1", "D", credit=True)
    assert "dueDate" not in credit and credit["custbody_original_invoice"] == "INV-0"


# --- the demo ERP ------------------------------------------------------------------------------
@pytest.fixture
def erp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    from erp_demo import app as erp_app

    monkeypatch.setenv("ERP_DEMO_DB", str(tmp_path / "erp.sqlite3"))
    monkeypatch.setenv("ERP_DEMO_TOKEN", "erp-token")
    monkeypatch.setenv("ERP_DEMO_ADMIN_TOKEN", "erp-admin")
    monkeypatch.setenv("ERP_DEMO_WEBHOOK_SECRET", "hook-secret")
    erp_app.STATE.clear()
    with TestClient(erp_app.app) as client:
        yield client
    erp_app.STATE.clear()


def test_demo_erp_round_trip(erp: TestClient) -> None:
    admin = {"X-Admin-Token": "erp-admin"}
    assert erp.put("/admin/seed", json={"vendors": []}).status_code == 401
    seeded = erp.put("/admin/seed", headers=admin, json={
        "vendors": [{"id": "V1", "name": "Northwind", "tax_id": "GB980780684"}],
        "purchase_orders": [], "goods_receipts": []})  # fmt: skip
    assert seeded.json() == {"vendor": 1}
    client = NetSuiteClient("http://erp", "erp-token", transport=erp._transport)
    assert client.master_data()["vendors"][0]["tax_id"] == "GB980780684"
    first = client.push("vendorBill", "inv-V1-1", {"entity": {"id": "V1"}, "tranId": "1"})
    again = client.push("vendorBill", "inv-V1-1", {"entity": {"id": "V1"}, "tranId": "1",
                                                   "memo": "updated"})  # fmt: skip
    assert first.remote_id == again.remote_id  # the same record, updated
    bills = erp.get("/admin/records/vendorBill", headers=admin).json()
    assert len(bills) == 1 and bills[0]["memo"] == "updated"
    with pytest.raises(DeliveryError) as info:
        client.push("vendorBill", "inv-X", {"entity": {"id": "nope"}})
    assert not info.value.transient
    bad = NetSuiteClient("http://erp", "wrong", transport=erp._transport)
    with pytest.raises(DeliveryError):
        bad.master_data()


def test_demo_erp_faults_and_webhook_inbox(erp: TestClient) -> None:
    admin = {"X-Admin-Token": "erp-admin"}
    erp.post(
        "/admin/faults",
        headers=admin,
        json={"path": "/services/rest/record/v1/vendor", "status": 503, "count": 1},
    )
    client = NetSuiteClient("http://erp", "erp-token", transport=erp._transport)
    with pytest.raises(DeliveryError) as info:
        client.master_data()
    assert info.value.transient
    assert client.master_data()["vendors"] == []  # the fault fired once
    body = b'{"event": "document.accepted"}'
    ok = erp.post(
        "/sink/webhook",
        content=body,
        headers={"X-Extraction-Signature": webhook.sign("hook-secret", body)},
    )
    forged = erp.post(
        "/sink/webhook",
        content=body,
        headers={"X-Extraction-Signature": webhook.sign("guess", body)},
    )
    assert (ok.status_code, forged.status_code) == (200, 401)
    inbox = erp.get("/admin/inbox", headers=admin).json()
    assert [m["valid"] for m in inbox] == [True, False]


def test_external_ids_never_merge_two_document_numbers() -> None:
    # Cleaning "INV/2026 1" to "INV-2026-1" alone would let one invoice overwrite another
    # vendor bill of the same vendor in the ERP.
    plain = netsuite.external_id("V1", "INV-2026-1", credit=False)
    slashed = netsuite.external_id("V1", "INV/2026 1", credit=False)
    spaced = netsuite.external_id("V1", "INV 2026/1", credit=False)
    assert len({plain, slashed, spaced}) == 3
    assert slashed.startswith("inv-V1-INV-2026-1_")
    assert slashed == netsuite.external_id("V1", "INV/2026 1", credit=False)  # stable
    assert netsuite.external_id("V2", "INV/2026 1", credit=False) != slashed
    long_a, long_b = "A" * 100 + "1", "A" * 100 + "2"
    assert netsuite.external_id("V1", long_a, False) != netsuite.external_id("V1", long_b, False)
    assert all(
        re.fullmatch(r"[A-Za-z0-9_-]{1,90}", x)
        for x in (plain, slashed, netsuite.external_id("V1", long_a, False))
    )
