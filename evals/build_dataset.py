#!/usr/bin/env python3
"""Build the synthetic labelled dataset.

    python evals/build_dataset.py            # write labels and master data (pure Python)
    python evals/build_dataset.py --check    # verify committed labels, master data and files
    python evals/build_dataset.py --render   # render the files (Chromium, Pillow, pypdfium2;
                                             # run in the evals image, see evals/README.md)

Labels and master data are a pure function of the seed. Rendered files depend on the Chromium
and font versions of the image, so their SHA-256 values are recorded in ``manifest.json`` and
``--check`` verifies the committed files against it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from datasetgen import specs  # noqa: E402

OUT = HERE / "dataset"
LABELS = OUT / "labels.jsonl"
MASTER = OUT / "master"
MANIFEST = OUT / "manifest.json"
PAGE_TEXT = OUT / "page_text.jsonl"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def label_lines(dataset: dict[str, Any]) -> str:
    return "".join(_json(doc) + "\n" for doc in dataset["documents"])


def master_files(dataset: dict[str, Any]) -> dict[str, str]:
    return {
        f"{name}.json": json.dumps(rows, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
        for name, rows in dataset["master"].items()
    }


def write(dataset: dict[str, Any]) -> None:
    OUT.mkdir(exist_ok=True)
    MASTER.mkdir(exist_ok=True)
    LABELS.write_text(label_lines(dataset), encoding="utf-8", newline="\n")
    for name, text in master_files(dataset).items():
        (MASTER / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(dataset['documents'])} documents labelled -> {LABELS.relative_to(HERE.parent)}")


def check(dataset: dict[str, Any]) -> int:
    problems = []
    if not LABELS.is_file() or LABELS.read_text(encoding="utf-8") != label_lines(dataset):
        problems.append("labels.jsonl differs from the generator (run build_dataset.py)")
    for name, text in master_files(dataset).items():
        path = MASTER / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            problems.append(f"master/{name} differs from the generator")
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        ids = {d["id"] for d in dataset["documents"]}
        if set(manifest["files"]) != ids:
            problems.append("manifest.json does not list exactly the labelled documents")
        for doc_id, record in manifest["files"].items():
            path = OUT / record["file"]
            if not path.is_file():
                problems.append(f"missing {record['file']}")
            elif hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
                problems.append(f"{record['file']} does not match its manifest hash")
            del doc_id
    else:
        problems.append("manifest.json missing (run --render)")
    for problem in problems:
        print("FAIL", problem)
    if not problems:
        count = len(dataset["documents"])
        print(f"ok: {count} labels, master data and rendered files match")
    return 1 if problems else 0


def render(dataset: dict[str, Any], only: set[str] | None) -> None:
    from datasetgen.render import render_all

    write(dataset)
    records = render_all(dataset["documents"], OUT, only)
    manifest: dict[str, Any] = {"seed": dataset["seed"], "files": {}}
    texts: dict[str, list[str]] = {}
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if PAGE_TEXT.is_file():
        for line in PAGE_TEXT.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            texts[row["id"]] = row["pages"]
    for record in records:
        texts[record["id"]] = record.pop("page_text")
        manifest["files"][record["id"]] = record
    known = {d["id"] for d in dataset["documents"]}
    manifest["files"] = {k: manifest["files"][k] for k in sorted(manifest["files"]) if k in known}
    MANIFEST.write_text(
        json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    PAGE_TEXT.write_text(
        "".join(_json({"id": k, "pages": texts[k]}) + "\n" for k in sorted(texts) if k in known),
        encoding="utf-8",
        newline="\n",
    )
    total = sum(r["bytes"] for r in manifest["files"].values())
    print(f"rendered {len(records)} files; dataset total {total / 1024 / 1024:.1f} MiB")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--only", nargs="*", help="document ids to render")
    args = parser.parse_args()
    dataset = specs.build()
    if args.check:
        return check(dataset)
    if args.render:
        render(dataset, set(args.only) if args.only else None)
        return 0
    write(dataset)
    return 0


if __name__ == "__main__":
    sys.exit(main())
