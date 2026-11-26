from __future__ import annotations

import pytest

from app.db.models import MediaType
from app.intake.filetypes import UnsupportedFileType, detect_media_type, safe_filename
from tests.helpers import make_image, make_pdf


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (make_pdf(["hello"]), MediaType.PDF),
        (make_image("PNG"), MediaType.PNG),
        (make_image("JPEG"), MediaType.JPEG),
        (make_image("TIFF"), MediaType.TIFF),
        (b"\xef\xbb\xbf  %PDF-1.7\n...", MediaType.PDF),  # BOM and spaces before the header
    ],
)
def test_detects_by_content(data: bytes, expected: MediaType) -> None:
    assert detect_media_type(data[:2048]) == expected


@pytest.mark.parametrize(
    "data",
    [
        b"PK\x03\x04 zip archive renamed to .pdf",
        b"<!doctype html><script>alert(1)</script>",
        b"GIF89a....",
        b"",
        b"x" * 1100 + b"%PDF-1.4",  # header too far into the file
    ],
)
def test_rejects_other_content(data: bytes) -> None:
    with pytest.raises(UnsupportedFileType):
        detect_media_type(data)


@pytest.mark.parametrize(
    ("name", "media_type", "expected"),
    [
        ("invoice.pdf", MediaType.PDF, "invoice.pdf"),
        ("../../etc/passwd", MediaType.PDF, "passwd.pdf"),
        ("C:\\Users\\a\\Scan 01.JPG", MediaType.JPEG, "Scan 01.jpg"),
        ("rechnung-märz.pdf", MediaType.PDF, "rechnung-marz.pdf"),
        ("<script>.png", MediaType.PNG, "script_.png"),
        ("photo.png", MediaType.JPEG, "photo.jpg"),  # the extension follows the content
        ("", MediaType.TIFF, "document.tif"),
        (None, MediaType.PDF, "document.pdf"),
        ("a" * 300 + ".pdf", MediaType.PDF, "a" * 120 + ".pdf"),
        ("...", MediaType.PDF, "document.pdf"),
    ],
)
def test_safe_filename(name: str | None, media_type: MediaType, expected: str) -> None:
    assert safe_filename(name, media_type) == expected
