"""Misbehaving parsers for the sandbox tests. They run in the spawned child process, which
imports them by module path."""

from __future__ import annotations

import os
import time
from multiprocessing.connection import Connection
from typing import Any

from app.worker import sandbox


def hang(conn: Connection, _payload: dict[str, Any], memory_mb: int, cpu_s: int) -> None:
    sandbox._limit_resources(memory_mb, cpu_s)
    time.sleep(60)
    conn.close()


def crash(conn: Connection, _payload: dict[str, Any], memory_mb: int, cpu_s: int) -> None:
    sandbox._limit_resources(memory_mb, cpu_s)
    os._exit(3)


def allocate(conn: Connection, payload: dict[str, Any], memory_mb: int, cpu_s: int) -> None:
    """Behaves like the real child, but the 'parser' allocates far more than the limit."""
    sandbox._limit_resources(memory_mb, cpu_s)
    try:
        blob = bytearray(2 * 1024 * 1024 * 1024)
        conn.send({"ok": True, "result": {"page_count": len(blob), **payload}})
    except MemoryError:
        conn.send({"ok": False, "code": "memory_limit", "message": "limit", "perm": True})
    finally:
        conn.close()
