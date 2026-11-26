"""Content-addressed file storage on a private volume.

Files are written under ``<storage_dir>/<sha256[:2]>/<sha256>`` with a temporary name first
and renamed into place, so a reader never sees a half-written file and two uploads of the same
content end with one file. Nothing here is served by the web server: downloads go through the
authenticated API.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import BinaryIO

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CHUNK = 1024 * 1024


class StorageError(Exception):
    pass


class TooLarge(StorageError):
    pass


def path_for(storage_dir: str, sha256: str) -> Path:
    if not _SHA256.match(sha256):
        raise StorageError("invalid content hash")
    return Path(storage_dir) / sha256[:2] / sha256


def spool(source: BinaryIO, storage_dir: str, max_bytes: int) -> tuple[Path, str, int, bytes]:
    """Copy a stream into a temporary file inside the storage directory.

    Returns (temporary path, SHA-256, size, first 2 KiB). Raises TooLarge as soon as the
    stream exceeds ``max_bytes``, without reading the rest.
    """
    root = Path(storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    head = b""
    fd, name = tempfile.mkstemp(prefix=".upload-", dir=root)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := source.read(_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise TooLarge(f"file is larger than {max_bytes} bytes")
                if len(head) < 2048:
                    head += chunk[: 2048 - len(head)]
                digest.update(chunk)
                out.write(chunk)
        tmp.chmod(0o640)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp, digest.hexdigest(), size, head


def commit(tmp: Path, storage_dir: str, sha256: str) -> Path:
    """Move a spooled file to its content address. If the content is already stored, the
    temporary copy is discarded."""
    target = path_for(storage_dir, sha256)
    target.parent.mkdir(mode=0o750, exist_ok=True)
    if target.exists():
        tmp.unlink(missing_ok=True)
    else:
        os.replace(tmp, target)
    return target


def discard(tmp: Path) -> None:
    tmp.unlink(missing_ok=True)


def remove(storage_dir: str, sha256: str) -> None:
    path_for(storage_dir, sha256).unlink(missing_ok=True)
