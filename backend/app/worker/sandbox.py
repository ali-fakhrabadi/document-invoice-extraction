"""Run document parsing in a short-lived child process with resource limits.

PDF and image parsers are large C libraries. Each document is handled by a fresh child process
(``spawn``, so nothing from the parent leaks in) with an address-space limit and a CPU-time
limit, and the parent kills it after a wall-clock timeout. A crash, a hang or a memory blow-up
in the parser then costs one child process, never the worker.
"""

from __future__ import annotations

import multiprocessing
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from app.worker.inspect import Inspection, InspectionError, inspect

_CTX = multiprocessing.get_context("spawn")


def _limit_resources(memory_mb: int, cpu_s: int) -> None:
    import resource

    limit = memory_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 5))


def _child(conn: Connection, args: dict[str, Any], memory_mb: int, cpu_s: int) -> None:
    try:
        _limit_resources(memory_mb, cpu_s)
        result = inspect(**args)
        conn.send({"ok": True, "result": result.to_dict()})
    except InspectionError as exc:
        conn.send({"ok": False, "code": exc.code, "message": exc.message, "perm": exc.permanent})
    except MemoryError:
        conn.send(
            {
                "ok": False,
                "code": "memory_limit",
                "message": "Parser memory limit hit",
                "perm": True,
            }
        )
    except Exception as exc:  # noqa: BLE001 - reported to the parent, never re-raised
        conn.send(
            {"ok": False, "code": "parser_error", "message": type(exc).__name__, "perm": False}
        )
    finally:
        conn.close()


def run_inspection(
    path: str,
    media_type: str,
    *,
    max_pages: int,
    max_pixels: int,
    timeout_s: float,
    memory_mb: int,
    on_wait: Callable[[], None] | None = None,
    wait_step_s: float = 5.0,
    target: Callable[[Connection, dict[str, Any], int, int], None] = _child,
) -> Inspection:
    """Inspect one file in a fresh child process. ``target`` is replaceable for tests only."""
    parent, child = _CTX.Pipe(duplex=False)
    args = {
        "path": path,
        "media_type": media_type,
        "max_pages": max_pages,
        "max_pixels": max_pixels,
    }
    process = _CTX.Process(
        target=target, args=(child, args, memory_mb, int(timeout_s) + 1), daemon=True
    )
    process.start()
    child.close()
    deadline = time.monotonic() + timeout_s
    message: dict[str, Any] | None = None
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise InspectionError(
                    "timeout", f"Parsing took longer than {timeout_s:.0f} s", permanent=False
                )
            if parent.poll(min(wait_step_s, remaining)):
                try:
                    message = parent.recv()
                except EOFError:
                    message = None
                break
            if not process.is_alive():
                break
            if on_wait is not None:
                on_wait()
    finally:
        if process.is_alive():
            process.kill()
        process.join(5)
        parent.close()
    if message is None:
        raise InspectionError(
            "parser_crashed",
            f"The parser process ended without a result (exit code {process.exitcode})",
            permanent=False,
        )
    if message["ok"]:
        return Inspection.from_dict(message["result"])
    raise InspectionError(message["code"], message["message"], permanent=message["perm"])
