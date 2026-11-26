"""Demo ERP: a small stand-in for an ERP, shaped like a subset of the NetSuite REST record API.

    uvicorn erp_demo.app:app --port 8200

It is a separate system with its own storage (SQLite on its own volume) and its own tokens, so
the service talks to it over HTTP exactly as it would talk to a real ERP:

- ``GET  /services/rest/record/v1/{vendor|purchaseOrder|itemReceipt}``       list (ids)
- ``GET  /services/rest/record/v1/{type}/{id}``                             one record
- ``PUT  /services/rest/record/v1/{vendorBill|vendorCredit}/eid:{externalId}`` upsert by
  external ID (NetSuite's idempotent create-or-update); 204 with a ``Location`` header
- ``POST /sink/webhook``  an inbox for signed webhooks (HMAC-SHA256 over ``timestamp.body``)

Admin endpoints (separate token) seed master data in the dataset's format, list what arrived,
and inject faults (HTTP 429 / 500) for tests. Field names follow NetSuite where it has them
(``tranId``, ``tranDate``, ``entity``, ``vatRegNumber``, ``externalId``, sublists as
``{"items": [...]}``); IBAN and country are custom fields (``custentity_*``) as in a real setup.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse

RECORD_TYPES = {"vendor", "purchaseOrder", "itemReceipt", "vendorBill", "vendorCredit"}
_LOCK = threading.Lock()


def _secret(name: str, default: str = "") -> str:
    path = os.environ.get(f"{name}_FILE")
    if path and Path(path).is_file():
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


def _db() -> sqlite3.Connection:
    path = os.environ.get("ERP_DEMO_DB", "/data/erp/erp.sqlite3")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS records (type TEXT, id TEXT, external_id TEXT, data TEXT, "
        "updated REAL, PRIMARY KEY (type, id))"
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_eid ON records (type, external_id)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inbox (id INTEGER PRIMARY KEY, received REAL, "
        "headers TEXT, body TEXT, valid INTEGER)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS faults (path TEXT, status INTEGER, remaining INTEGER)")
    return conn


app = FastAPI(title="Demo ERP (NetSuite-shaped)", docs_url=None, redoc_url=None)
STATE: dict[str, Any] = {}


def conn() -> sqlite3.Connection:
    if "db" not in STATE:
        STATE["db"] = _db()
    db: sqlite3.Connection = STATE["db"]
    return db


def require_token(authorization: str = Header("")) -> None:
    expected = _secret("ERP_DEMO_TOKEN")
    given = authorization.removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, {"type": "auth", "title": "Invalid login attempt."})


def require_admin(x_admin_token: str = Header("")) -> None:
    expected = _secret("ERP_DEMO_ADMIN_TOKEN")
    if not expected or not hmac.compare_digest(x_admin_token.encode(), expected.encode()):
        raise HTTPException(401, "admin token required")


@app.middleware("http")
async def _faults(request: Request, call_next: Any) -> Any:
    path = request.url.path
    if path.startswith("/services/"):
        with _LOCK:
            row = (
                conn()
                .execute(
                    "SELECT rowid, status, remaining FROM faults WHERE ? LIKE path || '%' "
                    "AND remaining > 0 LIMIT 1",
                    (path,),
                )
                .fetchone()
            )
            if row:
                conn().execute(
                    "UPDATE faults SET remaining = remaining - 1 WHERE rowid = ?", (row[0],)
                )
                conn().commit()
        if row:
            return JSONResponse({"title": "Injected fault"}, status_code=row[1])
    return await call_next(request)


def _store(kind: str, record_id: str, data: dict[str, Any], external_id: str | None) -> None:
    with _LOCK:
        conn().execute(
            "INSERT INTO records (type, id, external_id, data, updated) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (type, id) DO UPDATE SET data = excluded.data, updated = excluded.updated",
            (kind, record_id, external_id, json.dumps(data), time.time()),
        )
        conn().commit()


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/services/rest/record/v1"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/services/rest/record/v1/{kind}", dependencies=[Depends(require_token)])
def list_records(kind: str, request: Request, limit: int = 1000, offset: int = 0) -> dict[str, Any]:
    if kind not in RECORD_TYPES:
        raise HTTPException(404, {"title": f"Record type {kind} not found"})
    rows = (
        conn()
        .execute(
            "SELECT id FROM records WHERE type = ? ORDER BY id LIMIT ? OFFSET ?",
            (kind, min(limit, 1000), offset),
        )
        .fetchall()
    )
    total = conn().execute("SELECT count(*) FROM records WHERE type = ?", (kind,)).fetchone()[0]
    base = _base(request)
    return {
        "links": [],
        "count": len(rows),
        "hasMore": offset + len(rows) < total,
        "offset": offset,
        "totalResults": total,
        "items": [
            {"id": r[0], "links": [{"rel": "self", "href": f"{base}/{kind}/{r[0]}"}]} for r in rows
        ],
    }


@app.get("/services/rest/record/v1/{kind}/{record_id}", dependencies=[Depends(require_token)])
def get_record(kind: str, record_id: str) -> dict[str, Any]:
    if record_id.startswith("eid:"):
        row = (
            conn()
            .execute(
                "SELECT data FROM records WHERE type = ? AND external_id = ?", (kind, record_id[4:])
            )
            .fetchone()
        )
    else:
        row = (
            conn()
            .execute("SELECT data FROM records WHERE type = ? AND id = ?", (kind, record_id))
            .fetchone()
        )
    if row is None:
        raise HTTPException(404, {"title": "Record not found"})
    data: dict[str, Any] = json.loads(row[0])
    return data


@app.put("/services/rest/record/v1/{kind}/{ref}", dependencies=[Depends(require_token)],
         status_code=204)  # fmt: skip
async def upsert(kind: str, ref: str, request: Request) -> Response:
    if kind not in ("vendorBill", "vendorCredit") or not ref.startswith("eid:"):
        raise HTTPException(400, {"title": "Only vendor bills and credits by external ID"})
    external_id = ref[4:]
    body = await request.json()
    vendor_id = str((body.get("entity") or {}).get("id") or "")
    if (
        not conn()
        .execute("SELECT 1 FROM records WHERE type = 'vendor' AND id = ?", (vendor_id,))
        .fetchone()
    ):
        raise HTTPException(400, {"title": f"Invalid entity reference key {vendor_id}"})
    existing = (
        conn()
        .execute("SELECT id FROM records WHERE type = ? AND external_id = ?", (kind, external_id))
        .fetchone()
    )
    record_id = (
        existing[0]
        if existing
        else str(
            conn().execute("SELECT count(*) FROM records WHERE type = ?", (kind,)).fetchone()[0]
            + 9001
        )
    )
    body |= {"id": record_id, "externalId": external_id}
    _store(kind, record_id, body, external_id)
    return Response(status_code=204, headers={"Location": f"{_base(request)}/{kind}/{record_id}"})


@app.post("/sink/webhook")
async def webhook(request: Request) -> JSONResponse:
    raw = await request.body()
    signature = request.headers.get("x-extraction-signature", "")
    parts = dict(p.split("=", 1) for p in signature.split(",") if "=" in p)
    secret = _secret("ERP_DEMO_WEBHOOK_SECRET").encode()
    expected = hmac.new(secret, f"{parts.get('t', '')}.".encode() + raw, hashlib.sha256).hexdigest()
    fresh = abs(time.time() - float(parts.get("t", "0") or 0)) < 300
    valid = bool(secret) and fresh and hmac.compare_digest(parts.get("v1", ""), expected)
    with _LOCK:
        conn().execute(
            "INSERT INTO inbox (received, headers, body, valid) VALUES (?, ?, ?, ?)",
            (time.time(), json.dumps({k: v for k, v in request.headers.items()
                                      if k.startswith("x-")}), raw.decode("utf-8", "replace"),
             int(valid)),
        )  # fmt: skip
        conn().commit()
    if not valid:
        return JSONResponse({"accepted": False}, status_code=401)
    return JSONResponse({"accepted": True})


# --- admin: seeding, inspection, faults --------------------------------------------------------
@app.put("/admin/seed", dependencies=[Depends(require_admin)])
def seed(bundle: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    """Load master data in the dataset's format, stored in NetSuite's shape."""
    with _LOCK:
        conn().execute(
            "DELETE FROM records WHERE type IN ('vendor', 'purchaseOrder', 'itemReceipt')"
        )
        conn().commit()
    for v in bundle.get("vendors", []):
        _store("vendor", v["id"], {
            "id": v["id"], "entityId": v["id"], "companyName": v["name"],
            "vatRegNumber": v.get("tax_id"), "custentity_iban": v.get("iban"),
            "custentity_country": v.get("country"), "email": v.get("email"),
            "terms": {"refName": f"Net {v.get('payment_terms_days', 30)}"},
        }, None)  # fmt: skip
    for po in bundle.get("purchase_orders", []):
        _store("purchaseOrder", po["po_number"], {
            "id": po["po_number"], "tranId": po["po_number"], "entity": {"id": po["vendor_id"]},
            "tranDate": po.get("order_date"), "currency": {"refName": po.get("currency")},
            "item": {"items": [{"description": li["description"], "quantity": li["quantity"],
                                "rate": li["unit_price"]} for li in po.get("lines", [])]},
        }, None)  # fmt: skip
    for gr in bundle.get("goods_receipts", []):
        _store("itemReceipt", f"IR-{gr['po_number']}", {
            "id": f"IR-{gr['po_number']}", "createdFrom": {"id": gr["po_number"]},
            "tranDate": gr.get("received_date"),
            "item": {"items": [{"description": li["description"],
                                "quantity": li["quantity_received"]}
                               for li in gr.get("lines", [])]},
        }, None)  # fmt: skip
    counts = conn().execute("SELECT type, count(*) FROM records GROUP BY type").fetchall()
    return dict(counts)


@app.get("/admin/records/{kind}", dependencies=[Depends(require_admin)])
def admin_records(kind: str) -> list[dict[str, Any]]:
    rows = conn().execute("SELECT data FROM records WHERE type = ? ORDER BY updated", (kind,))
    return [json.loads(r[0]) for r in rows]


@app.get("/admin/inbox", dependencies=[Depends(require_admin)])
def admin_inbox() -> list[dict[str, Any]]:
    rows = conn().execute("SELECT received, headers, body, valid FROM inbox ORDER BY id")
    return [{"received": r[0], "headers": json.loads(r[1]), "body": json.loads(r[2]) if r[3] else
             r[2], "valid": bool(r[3])} for r in rows]  # fmt: skip


@app.post("/admin/faults", dependencies=[Depends(require_admin)])
def add_fault(fault: dict[str, Any]) -> dict[str, str]:
    with _LOCK:
        conn().execute(
            "INSERT INTO faults (path, status, remaining) VALUES (?, ?, ?)",
            (fault["path"], int(fault["status"]), int(fault.get("count", 1))),
        )
        conn().commit()
    return {"status": "ok"}


@app.delete("/admin/all", dependencies=[Depends(require_admin)])
def reset() -> dict[str, str]:
    with _LOCK:
        for table in ("records", "inbox", "faults"):
            conn().execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
        conn().commit()
    return {"status": "ok"}
