"""Signed webhook delivery.

Header ``X-Extraction-Signature: t=<unix seconds>,v1=<hex>`` where ``v1`` is
HMAC-SHA256(secret, ``"<t>." + body``). Receivers check the signature and reject timestamps
older than five minutes (replays). ``X-Idempotency-Key`` is the same for every retry of one
delivery, so a receiver can drop repeats.
"""

from __future__ import annotations

import hashlib
import hmac
import time

import httpx

from app.integrations.netsuite import DeliveryError


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def verify(secret: str, body: bytes, header: str, tolerance_s: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        t = int(parts.get("t", ""))
    except ValueError:
        return False
    if abs(time.time() - t) > tolerance_s:
        return False
    return hmac.compare_digest(sign(secret, body, t), header)


def deliver(
    url: str,
    secret: str,
    body: bytes,
    idempotency_key: str,
    timeout_s: float = 15.0,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """POST one delivery; returns the HTTP status. Failures that a retry can fix raise a
    transient error; a 4xx answer (other than 408/429) is permanent."""
    headers = {
        "Content-Type": "application/json",
        "X-Extraction-Signature": sign(secret, body),
        "X-Extraction-Event": "document.accepted",
        "X-Idempotency-Key": idempotency_key,
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout_s, connect=5.0), transport=transport) as c:
            response = c.post(url, content=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise DeliveryError(
            "timeout", "The webhook receiver did not answer", transient=True
        ) from exc
    except httpx.TransportError as exc:
        raise DeliveryError(
            "unreachable", f"Webhook receiver unreachable: {type(exc).__name__}", transient=True
        ) from exc
    if response.status_code in (408, 429) or response.status_code >= 500:
        raise DeliveryError(
            f"http_{response.status_code}", "The receiver is busy or failing", transient=True
        )
    if response.status_code >= 400:
        raise DeliveryError(
            f"http_{response.status_code}",
            f"The receiver refused the delivery: {response.text[:200]}",
            transient=False,
        )
    return response.status_code
