#!/usr/bin/env python3
"""OCR quality of a benchmark run: the text the service read from scanned pages, faxes and
photos against the text of the clean PDF the page was rendered from (standard library).

    python3 evals/ocr_quality.py --run evals/out/test-run1 --split test

Inputs: ``texts.jsonl`` written by ``run_extraction.py`` (the service's text per page, as the
``/documents/{id}/text`` endpoint returns it) and the dataset's ``page_text.jsonl`` (the text
layer of the born-digital PDF before any degradation). Only pages the service read with OCR
are scored.

Two measures, because the reading order is not the same in both texts (the PDF lists text in
drawing order, OCR goes line by line down the page, so side-by-side blocks interleave):

- CER: character error rate, the Levenshtein distance between the two texts divided by the
  length of the reference, after Unicode NFKC and collapsing all whitespace to single spaces.
  Order-sensitive, so it also counts reading-order differences as errors (pessimistic).
- Word recall / precision: the share of reference words (whitespace-separated, as printed)
  that the OCR text contains, and the share of OCR words that are in the reference, counted
  as multisets. Order-insensitive.

Reported per capture channel and overall: micro averages (sum of distances / sum of
reference characters) and the median page CER. Written to ``ocr_quality.json`` in the run.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parent / "dataset"


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


def distance(a: str, b: str) -> int:
    """Levenshtein distance (insertions, deletions, substitutions), two rows of memory."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def score_page(ocr: str, reference: str) -> dict[str, Any]:
    hyp, ref = normalise(ocr), normalise(reference)
    want, got = Counter(ref.split()), Counter(hyp.split())
    common = sum((want & got).values())
    return {
        "distance": distance(hyp, ref),
        "reference_chars": len(ref),
        "reference_words": sum(want.values()),
        "ocr_words": sum(got.values()),
        "common_words": common,
    }


def _totals(pages: list[dict[str, Any]]) -> dict[str, Any]:
    chars = sum(p["reference_chars"] for p in pages)
    words = sum(p["reference_words"] for p in pages)
    ocr_words = sum(p["ocr_words"] for p in pages)
    common = sum(p["common_words"] for p in pages)
    cers = [p["distance"] / p["reference_chars"] for p in pages if p["reference_chars"]]
    return {
        "pages": len(pages),
        "cer": round(sum(p["distance"] for p in pages) / chars, 4) if chars else None,
        "cer_median_page": round(statistics.median(cers), 4) if cers else None,
        "word_recall": round(common / words, 4) if words else None,
        "word_precision": round(common / ocr_words, 4) if ocr_words else None,
    }


def summarise(scored: list[dict[str, Any]]) -> dict[str, Any]:
    by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in scored:
        by_channel[page["channel"]].append(page)
    return {
        "all": _totals(scored),
        "by_channel": {k: _totals(v) for k, v in sorted(by_channel.items())},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="output folder of run_extraction.py")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="test")
    args = parser.parse_args()
    run = Path(args.run)
    labels = {
        d["id"]: d
        for d in map(json.loads, (DATASET / "labels.jsonl").read_text("utf-8").splitlines())
        if args.split == "all" or d["split"] == args.split
    }
    references = {
        r["id"]: r["pages"]
        for r in map(json.loads, (DATASET / "page_text.jsonl").read_text("utf-8").splitlines())
    }
    scored = []
    for record in map(json.loads, (run / "texts.jsonl").read_text("utf-8").splitlines()):
        label = labels.get(record["id"])
        if label is None:
            continue
        for page in record["pages"]:
            if page["source"] != "ocr":
                continue
            reference = references[record["id"]][page["page_no"] - 1]
            scored.append(
                {"id": record["id"], "page": page["page_no"], "channel": label["channel"]}
                | score_page(page["text"], reference)
            )
    result = summarise(scored) | {"page_scores": scored}
    (run / "ocr_quality.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("all", "by_channel")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
