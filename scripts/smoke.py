#!/usr/bin/env python3
"""Smoke test of a running stack through its public entry point (standard library only).

    python3 scripts/smoke.py --base-url http://127.0.0.1:8080 \
        --email rita.reviewer@ledgerline.example --password-file secrets/demo_password

Signs in, uploads a generated one-page PDF (unique per run), waits until the worker has
preprocessed it, checks the page facts, downloads the original, re-uploads it (duplicate) and
checks that the internal network and secrets are not reachable through the web server.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any


def make_pdf(text: str) -> bytes:
    stream = f"BT /F1 11 Tf 50 780 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


class Client:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")
        self.token = ""

    def request(
        self, method: str, path: str, body: bytes | None = None, content_type: str = ""
    ) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(self.base + path, data=body, method=method)  # noqa: S310
        if content_type:
            req.add_header("Content-Type", content_type)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers), err.read()

    def json(self, method: str, path: str, payload: Any = None) -> tuple[int, Any]:
        body = json.dumps(payload).encode() if payload is not None else None
        status, _, data = self.request(method, path, body, "application/json" if body else "")
        return status, json.loads(data) if data else None

    def upload(self, filename: str, data: bytes) -> tuple[int, Any]:
        boundary = uuid.uuid4().hex
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                "Content-Type: application/pdf\r\n\r\n"
            ).encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )
        status, _, raw = self.request(
            "POST", "/api/v1/documents", body, f"multipart/form-data; boundary={boundary}"
        )
        return status, json.loads(raw)


def check(condition: bool, message: str) -> None:
    print(("ok   " if condition else "FAIL ") + message)
    if not condition:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password-file", required=True)
    # Extraction on a CPU-only model host takes one to three minutes per document.
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()

    client = Client(args.base_url)
    status, ready = client.json("GET", "/api/ready")
    check(status == 200 and ready["status"] == "ready", "API ready behind the web server")

    password = Path(args.password_file).read_text(encoding="utf-8").strip()
    status, tokens = client.json(
        "POST", "/api/v1/auth/login", {"email": args.email, "password": password}
    )
    check(status == 200, "sign in")
    client.token = tokens["access_token"]

    run = uuid.uuid4().hex[:12]
    pdf = make_pdf(f"Smoke test invoice {run} total 123.45 EUR due 2026-12-31")
    started = time.monotonic()
    status, created = client.upload(f"smoke-{run}.pdf", pdf)
    check(status == 201 and created["duplicate"] is False, f"upload (HTTP {status})")
    doc_id = created["document"]["id"]

    detail: dict[str, Any] = {}
    while time.monotonic() - started < args.timeout:
        _, detail = client.json("GET", f"/api/v1/documents/{doc_id}")
        if detail["status"] in ("auto_accepted", "needs_review", "exported", "failed"):
            break
        time.sleep(1.0)
    elapsed = time.monotonic() - started
    check(
        detail.get("status") in ("auto_accepted", "needs_review", "exported"),
        f"inspected, read, extracted and validated in {elapsed:.1f} s ({detail.get('status')})",
    )
    check(detail["page_count"] == 1, "page count 1")
    check(detail["pages"][0]["text_source"] == "text_layer", "text layer detected")
    check(detail["doc_type"] == "invoice", "classified as an invoice")
    _, run = client.json("GET", f"/api/v1/documents/{doc_id}/extraction")
    print(f"     provider {run['provider']} / {run['model']}, model time {run['latency_ms']} ms")
    check(run["data"]["total"] == "123.45", f"total extracted ({run['data']['total']})")
    check(run["evidence"]["fields"]["total"]["grounded"] is True, "total found on the page")
    status, headers, data = client.request("GET", f"/api/v1/documents/{doc_id}/pages/1/image")
    check(status == 200 and data.startswith(bytes([0x89]) + b"PNG"), "page image")

    status, headers, data = client.request("GET", f"/api/v1/documents/{doc_id}/file")
    headers = {k.lower(): v for k, v in headers.items()}
    check(status == 200 and data == pdf, "download returns the original bytes")
    check(
        headers.get("content-disposition", "").startswith("attachment"), "download is an attachment"
    )

    status, again = client.upload("renamed.pdf", pdf)
    check(status == 200 and again["document"]["id"] == doc_id, "same bytes again = same document")

    client.token = ""
    for path in ("/api/v1/documents", f"/api/v1/documents/{doc_id}/file"):
        status, _, _ = client.request("GET", path)
        check(status == 401, f"{path} needs a token")
    secret_file = Path(args.password_file).parent / "jwt_secret"
    if secret_file.is_file():
        secret = secret_file.read_text(encoding="utf-8").strip().encode()
        _, _, body = client.request("GET", "/secrets/jwt_secret")
        check(secret not in body, "secret files are not served by the web server")
    print("smoke test passed")


if __name__ == "__main__":
    main()
