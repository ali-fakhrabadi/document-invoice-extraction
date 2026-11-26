from __future__ import annotations

import time
from pathlib import Path

import pytest

from app.worker.inspect import InspectionError
from app.worker.sandbox import run_inspection
from tests.helpers import INVOICE_TEXT, make_pdf
from tests.unit import sandbox_targets

LIMITS = {"max_pages": 50, "max_pixels": 40_000_000, "memory_mb": 512}


def test_inspects_in_a_child_process(tmp_path: Path) -> None:
    path = tmp_path / "invoice.pdf"
    path.write_bytes(make_pdf([INVOICE_TEXT]))
    result = run_inspection(str(path), "application/pdf", timeout_s=60, **LIMITS)
    assert result.page_count == 1
    assert result.has_text_layer is True


def test_parser_errors_cross_the_process_boundary(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4 broken")
    with pytest.raises(InspectionError) as info:
        run_inspection(str(path), "application/pdf", timeout_s=60, **LIMITS)
    assert info.value.code == "invalid_pdf"
    assert info.value.permanent


def test_a_hanging_parser_is_killed_and_heartbeats_continue(tmp_path: Path) -> None:
    beats: list[float] = []
    started = time.monotonic()
    with pytest.raises(InspectionError) as info:
        run_inspection(
            str(tmp_path / "x"),
            "application/pdf",
            timeout_s=3,
            wait_step_s=0.5,
            on_wait=lambda: beats.append(time.monotonic()),
            target=sandbox_targets.hang,
            **LIMITS,
        )
    assert info.value.code == "timeout"
    assert not info.value.permanent
    assert time.monotonic() - started < 15
    assert len(beats) >= 3


def test_a_crashing_parser_is_reported(tmp_path: Path) -> None:
    with pytest.raises(InspectionError) as info:
        run_inspection(
            str(tmp_path / "x"),
            "application/pdf",
            timeout_s=30,
            target=sandbox_targets.crash,
            **LIMITS,
        )
    assert info.value.code == "parser_crashed"
    assert "exit code 3" in info.value.message


def test_memory_is_limited(tmp_path: Path) -> None:
    with pytest.raises(InspectionError) as info:
        run_inspection(
            str(tmp_path / "x"),
            "application/pdf",
            timeout_s=30,
            target=sandbox_targets.allocate,
            **LIMITS,
        )
    assert info.value.code == "memory_limit"
