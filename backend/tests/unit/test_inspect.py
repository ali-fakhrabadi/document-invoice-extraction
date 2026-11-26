from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
import pytest

from app.worker.inspect import MIN_TEXT_CHARS, InspectionError, inspect
from tests.helpers import INVOICE_TEXT, make_image, make_pdf

LIMITS = {"max_pages": 50, "max_pixels": 40_000_000}


def _write(tmp_path: Path, data: bytes, name: str = "doc") -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_pdf_with_text_layer_and_a_scanned_page(tmp_path: Path) -> None:
    path = _write(tmp_path, make_pdf([INVOICE_TEXT, ""]))
    result = inspect(path, "application/pdf", **LIMITS)
    assert result.page_count == 2
    first, second = result.pages
    assert (first.width_pt, first.height_pt) == (595.0, 842.0)
    assert first.text_source == "text_layer"
    assert first.text_chars >= MIN_TEXT_CHARS
    assert second.text_source == "needs_ocr"
    assert second.text_chars == 0
    assert result.has_text_layer is False


def test_short_stray_text_still_counts_as_scanned(tmp_path: Path) -> None:
    path = _write(tmp_path, make_pdf(["p. 1"]))
    result = inspect(path, "application/pdf", **LIMITS)
    assert result.pages[0].text_source == "needs_ocr"


def test_pdf_page_limit(tmp_path: Path) -> None:
    path = _write(tmp_path, make_pdf(["page"] * 4))
    with pytest.raises(InspectionError) as info:
        inspect(path, "application/pdf", max_pages=3, max_pixels=LIMITS["max_pixels"])
    assert info.value.code == "too_many_pages"
    assert info.value.permanent


def test_broken_pdf(tmp_path: Path) -> None:
    path = _write(tmp_path, b"%PDF-1.4\nthis is not really a pdf\n%%EOF")
    with pytest.raises(InspectionError) as info:
        inspect(path, "application/pdf", **LIMITS)
    assert info.value.code == "invalid_pdf"
    assert info.value.permanent


def test_password_protected_pdf_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_args: object, **_kwargs: object) -> None:
        raise pdfium.PdfiumError("Failed to load document (PDFium: Incorrect password error).")

    monkeypatch.setattr(pdfium, "PdfDocument", locked)
    with pytest.raises(InspectionError) as info:
        inspect(_write(tmp_path, b"%PDF-1.7"), "application/pdf", **LIMITS)
    assert info.value.code == "encrypted_pdf"


@pytest.mark.parametrize(("fmt", "media_type"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_image_page_size_from_dpi(tmp_path: Path, fmt: str, media_type: str) -> None:
    path = _write(tmp_path, make_image(fmt, size=(1700, 2200), dpi=200))
    result = inspect(path, media_type, **LIMITS)
    assert result.page_count == 1
    page = result.pages[0]
    assert (page.width_pt, page.height_pt) == (612.0, 792.0)  # US Letter at 200 dpi
    assert page.text_source == "needs_ocr"
    assert result.has_text_layer is False


def test_image_without_dpi_assumes_300(tmp_path: Path) -> None:
    path = _write(tmp_path, make_image("PNG", size=(2550, 3300), dpi=None))
    page = inspect(path, "image/png", **LIMITS).pages[0]
    assert (page.width_pt, page.height_pt) == (612.0, 792.0)


def test_multi_page_tiff(tmp_path: Path) -> None:
    path = _write(tmp_path, make_image("TIFF", frames=3))
    result = inspect(path, "image/tiff", **LIMITS)
    assert [p.page_no for p in result.pages] == [1, 2, 3]
    with pytest.raises(InspectionError) as info:
        inspect(path, "image/tiff", max_pages=2, max_pixels=LIMITS["max_pixels"])
    assert info.value.code == "too_many_pages"


def test_pixel_limit(tmp_path: Path) -> None:
    path = _write(tmp_path, make_image("PNG", size=(2000, 2000)))
    with pytest.raises(InspectionError) as info:
        inspect(path, "image/png", max_pages=5, max_pixels=1_000_000)
    assert info.value.code == "image_too_large"


def test_truncated_image(tmp_path: Path) -> None:
    data = make_image("JPEG", size=(1200, 1600))
    path = _write(tmp_path, data[: len(data) // 3])
    with pytest.raises(InspectionError) as info:
        inspect(path, "image/jpeg", **LIMITS)
    assert info.value.code == "invalid_image"


def test_unknown_type(tmp_path: Path) -> None:
    with pytest.raises(InspectionError) as info:
        inspect(_write(tmp_path, b"x"), "text/html", **LIMITS)
    assert info.value.code == "unsupported_type"
