"""Tests of the benchmark runner's --fresh clean-up."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from run_extraction import remove_earlier_copies


class FakeApi:
    def __init__(self, documents: list[dict[str, str]]):
        self.documents = documents
        self.deleted: list[str] = []

    def call(self, method: str, path: str) -> Any:
        if method == "DELETE":
            self.deleted.append(path.rsplit("/", 1)[-1])
            return None
        query = dict(part.split("=") for part in path.split("?", 1)[1].split("&"))
        start, size = int(query["offset"]), int(query["limit"])
        return {"items": self.documents[start : start + size], "total": len(self.documents)}


def test_every_earlier_copy_of_the_run_files_is_deleted_across_pages() -> None:
    documents = [{"id": f"d{i}", "sha256": "keep" if i % 3 else "old"} for i in range(250)]
    api = FakeApi(documents)
    removed = remove_earlier_copies(api, {"old", "absent"})  # type: ignore[arg-type]
    assert removed == 84
    assert api.deleted == [f"d{i}" for i in range(0, 250, 3)]


def test_nothing_stored_nothing_deleted() -> None:
    api = FakeApi([])
    assert remove_earlier_copies(api, {"old"}) == 0  # type: ignore[arg-type]
    assert api.deleted == []
