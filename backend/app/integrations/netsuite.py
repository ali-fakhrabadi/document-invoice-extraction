"""ERP adapter for the NetSuite REST record API (``/services/rest/record/v1``).

Reads the master data the rules need (vendors, purchase orders, item receipts) and writes
approved documents as vendor bills (invoices) or vendor credits (credit notes), upserted by
external ID: ``PUT .../vendorBill/eid:{externalId}`` creates the record the first time and
updates it after that, so a retried push never creates a second bill.

Authentication is a bearer access token. A real NetSuite account issues it through OAuth 2.0
(machine-to-machine client credentials); obtaining and refreshing that token is outside this
adapter, which is tested against the bundled demo ERP and recorded response shapes, not against
a live account.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

import httpx

RECORD = "/services/rest/record/v1"


class DeliveryError(Exception):
    def __init__(self, code: str, message: str, *, transient: bool):
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


@dataclass(frozen=True)
class PushResult:
    record_type: str
    external_id: str
    remote_id: str


class NetSuiteClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout_s: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s, connect=5.0),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            transport=transport,
        )

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise DeliveryError(
                "timeout", "The ERP did not answer in time", transient=True
            ) from exc
        except httpx.TransportError as exc:
            raise DeliveryError(
                "unreachable", f"ERP unreachable: {type(exc).__name__}", transient=True
            ) from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise DeliveryError(
                f"http_{response.status_code}", "The ERP is busy or failing", transient=True
            )
        if response.status_code >= 400:
            raise DeliveryError(
                f"http_{response.status_code}",
                f"The ERP refused the request: {response.text[:200]}",
                transient=False,
            )
        return response

    def _list(self, record_type: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._send(
                "GET", f"{RECORD}/{record_type}", params={"limit": 1000, "offset": offset}
            ).json()
            for item in page.get("items", []):
                records.append(self._send("GET", f"{RECORD}/{record_type}/{item['id']}").json())
            if not page.get("hasMore"):
                return records
            offset += int(page.get("count") or 0)

    def master_data(self) -> dict[str, list[dict[str, Any]]]:
        """Vendors, purchase orders and goods receipts in the service's master-data format."""
        vendors = [
            {
                "id": str(v["id"]),
                "name": v.get("companyName") or v.get("entityId"),
                "tax_id": (v.get("vatRegNumber") or None),
                "iban": (v.get("custentity_iban") or None),
                "country": v.get("custentity_country"),
            }
            for v in self._list("vendor")
        ]
        orders = [
            {
                "po_number": po.get("tranId") or str(po["id"]),
                "vendor_id": str((po.get("entity") or {}).get("id") or ""),
                "order_date": po.get("tranDate"),
                "currency": (po.get("currency") or {}).get("refName"),
                "lines": [
                    {"description": li.get("description"), "quantity": str(li.get("quantity")),
                     "unit_price": str(li.get("rate"))}
                    for li in (po.get("item") or {}).get("items", [])
                ],
            }
            for po in self._list("purchaseOrder")
        ]  # fmt: skip
        receipts = [
            {
                "po_number": str((r.get("createdFrom") or {}).get("id") or ""),
                "received_date": r.get("tranDate"),
                "lines": [
                    {"description": li.get("description"),
                     "quantity_received": str(li.get("quantity"))}
                    for li in (r.get("item") or {}).get("items", [])
                ],
            }
            for r in self._list("itemReceipt")
        ]  # fmt: skip
        return {"vendors": vendors, "purchase_orders": orders, "goods_receipts": receipts}

    def push(self, record_type: str, external_id: str, body: dict[str, Any]) -> PushResult:
        response = self._send("PUT", f"{RECORD}/{record_type}/eid:{external_id}", json=body)
        location = response.headers.get("location", "")
        remote_id = location.rstrip("/").rsplit("/", 1)[-1] if location else ""
        return PushResult(record_type, external_id, remote_id)


_PLAIN_ID = re.compile(r"[A-Za-z0-9-]{1,80}")


def external_id(vendor_id: str, number: str, credit: bool) -> str:
    """Stable per vendor and document number, and never shared by two different numbers:
    pushing again updates the same record, and another document cannot overwrite it.

    A number of letters, digits and dashes is used as it is. Any other number (a slash, a
    space, too long) is cleaned up for the URL and gets a short hash of the exact value after
    an underscore, which a plain number cannot contain: ``INV/1`` and ``INV-1`` are two bills.
    """
    prefix = "crd" if credit else "inv"
    raw = f"{vendor_id}-{number}"
    if _PLAIN_ID.fullmatch(raw):
        return f"{prefix}-{raw}"
    digest = hashlib.sha256(f"{vendor_id}\n{number}".encode()).hexdigest()[:12]
    return f"{prefix}-{re.sub(r'[^A-Za-z0-9-]', '-', raw)[:64]}_{digest}"


def bill_body(
    data: dict[str, Any], vendor_id: str, document_ref: str, credit: bool
) -> dict[str, Any]:
    """A vendor bill (or credit) in NetSuite's shape from canonical extraction values."""
    body: dict[str, Any] = {
        "entity": {"id": vendor_id},
        "tranId": data.get("invoice_number"),
        "tranDate": data.get("invoice_date"),
        "currency": {"refName": data.get("currency")},
        "memo": f"Captured from {document_ref}",
        "item": {
            "items": [
                {
                    "description": li.get("description"),
                    "quantity": li.get("quantity"),
                    "rate": li.get("unit_price"),
                    "amount": li.get("amount"),
                    "custcol_tax_rate": li.get("tax_rate"),
                }
                for li in data.get("line_items") or []
            ]
        },
        "custbody_subtotal": data.get("subtotal"),
        "custbody_tax_total": data.get("tax_total"),
        "custbody_total": data.get("total"),
    }
    if not credit:
        body["dueDate"] = data.get("due_date")
        body["custbody_po_number"] = data.get("po_number")
    else:
        body["custbody_original_invoice"] = data.get("original_invoice_number")
    return body
