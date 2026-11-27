#!/usr/bin/env python3
"""Run dataset documents through a deployed stack and score the results (standard library).

    python3 evals/run_extraction.py --base-url http://127.0.0.1:8080 \
        --email rita.reviewer@ledgerline.example --password-file secrets/demo_password \
        --split dev --out evals/out/dev-run1

Documents are uploaded one at a time, in dataset order, through the public API (like a
browser); each is followed until it is extracted or failed, then the next one is uploaded, so
the timings are per document and not queue waits. Results are appended to ``results.jsonl``
as they arrive; a rerun with the same ``--out`` skips documents already done. The text the
service read (text layer or OCR) goes to ``texts.jsonl`` for ``ocr_quality.py``. The summary is
written to ``summary.json``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from metrics import (  # noqa: E402
    score_document,
    score_robustness,
    score_routing,
    summarise,
    summarise_robustness,
    summarise_routing,
    summarise_runs,
)

# Statuses after which nothing more happens without a person (an accepted document may
# already have been delivered and be "exported" by the time it is looked at).
DONE = {"extracted", "auto_accepted", "needs_review", "approved", "rejected", "exported", "failed"}
TYPES = {".pdf": "application/pdf", ".tif": "image/tiff", ".jpg": "image/jpeg", ".png": "image/png"}


class Api:
    def __init__(self, base: str, email: str, password: str):
        self.base = base.rstrip("/")
        self.email = email
        self.password = password
        self.token = ""

    def _send(self, method: str, path: str, body: bytes | None, ctype: str) -> tuple[int, Any]:
        req = urllib.request.Request(self.base + path, data=body, method=method)  # noqa: S310
        if ctype:
            req.add_header("Content-Type", ctype)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read()
            return err.code, json.loads(raw) if raw else None

    def login(self) -> None:
        self.token = ""
        body = json.dumps({"email": self.email, "password": self.password}).encode()
        status, data = self._send("POST", "/api/v1/auth/login", body, "application/json")
        if status != 200:
            raise SystemExit(f"login failed: HTTP {status}")
        self.token = data["access_token"]

    def call(self, method: str, path: str, body: bytes | None = None, ctype: str = "") -> Any:
        status, data = self._send(method, path, body, ctype)
        if status == 401:
            self.login()
            status, data = self._send(method, path, body, ctype)
        if status >= 400:
            raise RuntimeError(f"{method} {path}: HTTP {status} {data}")
        return data

    def upload(self, path: Path) -> Any:
        boundary = uuid.uuid4().hex
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: {TYPES[path.suffix]}\r\n\r\n"
        ).encode()
        body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        return self.call(
            "POST", "/api/v1/documents", body, f"multipart/form-data; boundary={boundary}"
        )


def remove_earlier_copies(api: Api, hashes: set[str]) -> int:
    """Deletes every stored document with one of these file hashes (admin), before the run
    starts: a copy left by an earlier run would otherwise be "received before" this run's
    upload of the original and raise a false duplicate_invoice finding."""
    found: list[str] = []
    offset = 0
    while True:
        page = api.call("GET", f"/api/v1/documents?limit=100&offset={offset}")
        found += [d["id"] for d in page["items"] if d["sha256"] in hashes]
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            break
    for document_id in found:
        api.call("DELETE", f"/api/v1/documents/{document_id}")
    return len(found)


def run_one(
    api: Api, label: dict[str, Any], dataset: Path, timeout: float, fresh: bool = False
) -> dict[str, Any]:
    created = api.upload(dataset / label["file"])
    if fresh and created["duplicate"]:
        # Processed in an earlier run: delete it (admin) and upload it again, so this run goes
        # through the whole pipeline and its timings compare with the first run.
        api.call("DELETE", f"/api/v1/documents/{created['document']['id']}")
        created = api.upload(dataset / label["file"])
    started = time.monotonic()
    doc_id = created["document"]["id"]
    detail: dict[str, Any] = {}
    while time.monotonic() - started < timeout:
        detail = api.call("GET", f"/api/v1/documents/{doc_id}")
        if detail["status"] in DONE:
            break
        time.sleep(2)
    wall_s = round(time.monotonic() - started, 1)
    extraction = None
    texts = []
    if detail.get("status") in DONE and detail.get("status") != "failed":
        extraction = api.call("GET", f"/api/v1/documents/{doc_id}/extraction")
        texts = [
            {
                "page_no": page["page_no"],
                "source": page["source"],
                "mean_conf": page["mean_conf"],
                "skew_deg": page["skew_deg"],
                "text": "\n".join(line["text"] for line in page["lines"]),
            }
            for page in api.call("GET", f"/api/v1/documents/{doc_id}/text")
        ]
    jobs = {j["kind"]: j["duration_ms"] for j in detail.get("jobs", []) if j["status"] == "done"}
    return {
        "id": label["id"],
        "document_id": doc_id,
        "duplicate_upload": created["duplicate"],
        "status": detail.get("status"),
        "error_code": detail.get("error_code"),
        "doc_type": detail.get("doc_type"),
        "page_count": detail.get("page_count"),
        "wall_s": wall_s,
        "job_ms": jobs,
        "extraction": extraction,
        "texts": texts,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password-file", required=True)
    parser.add_argument("--split", choices=["dev", "test", "all"], required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument(
        "--master",
        action="store_true",
        help="load the dataset's master data first (vendors, POs, goods receipts; admin)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="delete and re-upload documents an earlier run processed (needs an admin account)",
    )
    args = parser.parse_args()

    dataset = HERE / "dataset"
    labels = [
        json.loads(line) for line in (dataset / "labels.jsonl").read_text("utf-8").splitlines()
    ]
    labels = [d for d in labels if args.split == "all" or d["split"] == args.split]
    if args.only:
        labels = [d for d in labels if d["id"] in set(args.only)]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / "results.jsonl"
    done: dict[str, dict[str, Any]] = {}
    if results_path.is_file():
        for line in results_path.read_text("utf-8").splitlines():
            row = json.loads(line)
            done[row["id"]] = row
    api = Api(args.base_url, args.email, Path(args.password_file).read_text("utf-8").strip())
    api.login()
    if args.master:
        folder = dataset / "master"

        def load(name: str) -> list[dict[str, Any]]:
            return json.loads((folder / f"{name}.json").read_text("utf-8"))

        bundle = {
            "vendors": load("vendors"),
            "purchase_orders": load("purchase_orders"),
            "goods_receipts": load("goods_receipts"),
            "companies": [b for b in load("buyers") if b.get("tax_id")],
        }
        counts = api.call(
            "PUT", "/api/v1/master-data", json.dumps(bundle).encode(), "application/json"
        )
        print("master data loaded:", counts, flush=True)
    if args.fresh:
        manifest = json.loads((dataset / "manifest.json").read_text("utf-8"))["files"]
        pending = {manifest[d["id"]]["sha256"] for d in labels if d["id"] not in done}
        removed = remove_earlier_copies(api, pending)
        print(f"earlier copies removed: {removed}", flush=True)
    for index, label in enumerate(labels, start=1):
        if label["id"] in done:
            continue
        row = run_one(api, label, dataset, args.timeout, args.fresh)
        texts = row.pop("texts")
        done[label["id"]] = row
        with results_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        with (out / "texts.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"id": label["id"], "pages": texts}, ensure_ascii=False) + "\n")
        scored = score_document(label, row)
        fields = list(scored["fields"].values())
        print(
            f"[{index}/{len(labels)}] {label['id']} {label['doc_type']}/{label['channel']}: "
            f"{row['status']} as {row['doc_type']}, fields {sum(fields)}/{len(fields)}, "
            f"{row['wall_s']} s",
            flush=True,
        )
    scored_all = [score_document(label, done.get(label["id"])) for label in labels]
    summary = summarise(scored_all)
    routing = [score_routing(label, done.get(label["id"])) for label in labels]
    if any(r["route"] for r in routing):
        summary["routing"] = summarise_routing(routing, scored_all)
    timings = sorted(r["wall_s"] for r in done.values() if r["id"] in {d["id"] for d in labels})
    model_ms = sorted(
        r["extraction"]["latency_ms"]
        for r in done.values()
        if r.get("extraction") and r["id"] in {d["id"] for d in labels}
    )

    def pct(values: list[float], q: float) -> float | None:
        """Nearest-rank percentile."""
        return values[max(0, math.ceil(q * len(values)) - 1)] if values else None

    summary["timing"] = {
        "wall_s_p50": pct(timings, 0.5),
        "wall_s_p95": pct(timings, 0.95),
        "model_ms_p50": pct(model_ms, 0.5),
        "model_ms_p95": pct(model_ms, 0.95),
    }
    summary["runs"] = summarise_runs([(label, done.get(label["id"])) for label in labels])
    summary["robustness"] = summarise_robustness(
        [score_robustness(label, done.get(label["id"])) for label in labels]
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    (out / "scored.jsonl").write_text(
        "".join(json.dumps(s) + "\n" for s in scored_all), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: summary[k]
                for k in (
                    "classification",
                    "fields",
                    "documents_all_critical_correct",
                    "line_items",
                    "timing",
                    "routing",
                    "robustness",
                )
                if k in summary
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
