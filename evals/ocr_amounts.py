#!/usr/bin/env python3
"""OCR check used while tuning: does the OCR text contain the labelled amounts?

Runs the service's OCR (``app.extraction.ocr``) on the first page of the dataset documents
that need OCR and counts how many of the labelled line amounts and totals appear in the text.
Run it in the backend's devtools image with the dataset mounted:

    docker run --rm -u "$(id -u)" -e HOME=/tmp -v "$PWD/backend:/app" \
        -v "$PWD/evals:/evals:ro" -w /app invoice-extraction-backend:devtools \
        python /evals/ocr_amounts.py --split dev
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, "/app")

import pypdfium2 as pdfium
from app.extraction import ocr
from app.extraction.normalize import numbers_in
from PIL import Image

DATASET = Path(__file__).resolve().parent / "dataset"
AMOUNT_TYPES = ("invoice", "receipt", "purchase_order", "credit_note")


def first_page(path: Path) -> Image.Image:
    if path.suffix == ".pdf":
        document = pdfium.PdfDocument(str(path))
        try:
            return document[0].render(scale=300 / 72, grayscale=True).to_pil()
        finally:
            document.close()
    image = Image.open(path)
    image.seek(0)
    return image.convert("L")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    args = parser.parse_args()
    labels = [
        json.loads(line) for line in (DATASET / "labels.jsonl").read_text("utf-8").splitlines()
    ]
    found_total = wanted_total = 0
    for doc in labels:
        if doc["split"] != args.split or doc["channel"] == "born_digital":
            continue
        if doc["doc_type"] not in AMOUNT_TYPES:
            continue
        wanted = {Decimal(li["amount"]) for li in doc["line_items"]} | {
            Decimal(doc["fields"]["total"])
        }
        started = time.perf_counter()
        result = ocr.ocr_page(first_page(DATASET / doc["file"]))
        seconds = time.perf_counter() - started
        found = set().union(*(numbers_in(line["text"]) for line in result["lines"]))
        hits = len(wanted & found)
        found_total += hits
        wanted_total += len(wanted)
        print(
            f"{doc['id']} {doc['channel']:<12} conf={result['mean_conf']:<5} "
            f"skew={result['skew_deg']:<5} amounts {hits}/{len(wanted)} {seconds:.1f}s"
        )
    print(f"amounts found in the OCR text: {found_total}/{wanted_total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
