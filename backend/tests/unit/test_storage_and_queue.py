from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.intake import storage
from app.services.jobs import backoff_s


def test_spool_hashes_and_keeps_the_head(tmp_path: Path) -> None:
    data = b"%PDF-1.4\n" + b"x" * 5000
    tmp, sha256, size, head = storage.spool(io.BytesIO(data), str(tmp_path), max_bytes=10_000)
    assert sha256 == hashlib.sha256(data).hexdigest()
    assert size == len(data)
    assert head == data[:2048]
    target = storage.commit(tmp, str(tmp_path), sha256)
    assert target == tmp_path / sha256[:2] / sha256
    assert target.read_bytes() == data
    assert oct(target.stat().st_mode & 0o777) == "0o640"


def test_spool_stops_at_the_limit_and_cleans_up(tmp_path: Path) -> None:
    with pytest.raises(storage.TooLarge):
        storage.spool(io.BytesIO(b"x" * 3_000_000), str(tmp_path), max_bytes=1_000_000)
    assert list(tmp_path.iterdir()) == []


def test_commit_of_known_content_discards_the_copy(tmp_path: Path) -> None:
    data = b"same bytes"
    first, sha256, _, _ = storage.spool(io.BytesIO(data), str(tmp_path), 100)
    storage.commit(first, str(tmp_path), sha256)
    second, _, _, _ = storage.spool(io.BytesIO(data), str(tmp_path), 100)
    storage.commit(second, str(tmp_path), sha256)
    assert not second.exists()
    assert [p.name for p in (tmp_path / sha256[:2]).iterdir()] == [sha256]


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ABC", "g" * 64, ""])
def test_storage_paths_only_from_hashes(tmp_path: Path, bad: str) -> None:
    with pytest.raises(storage.StorageError):
        storage.path_for(str(tmp_path), bad)


def test_backoff_grows_and_is_capped() -> None:
    settings = get_settings().model_copy(
        update={"worker_backoff_base_s": 5.0, "worker_backoff_cap_s": 60.0}
    )
    delays = [backoff_s(settings, attempt) for attempt in range(1, 8)]
    assert 4.0 <= delays[0] <= 6.0
    assert 8.0 <= delays[1] <= 12.0
    assert all(d <= 72.0 for d in delays)  # cap plus 20 % jitter
