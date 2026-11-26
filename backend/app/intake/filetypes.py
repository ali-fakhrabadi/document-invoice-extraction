"""File type detection by content and safe file names.

The type of an upload is decided from its first bytes only. The client's file name and
Content-Type are never trusted: a file named ``invoice.pdf`` that starts like a ZIP archive is
rejected, and an HTML page sent as ``image/png`` is rejected.
"""

from __future__ import annotations

import re
import unicodedata

from app.db.models import MediaType

_SIGNATURES: tuple[tuple[bytes, MediaType], ...] = (
    (b"%PDF-", MediaType.PDF),
    (b"\x89PNG\r\n\x1a\n", MediaType.PNG),
    (b"\xff\xd8\xff", MediaType.JPEG),
    (b"II*\x00", MediaType.TIFF),
    (b"MM\x00*", MediaType.TIFF),
)
# Some PDF writers put a few bytes (for example a BOM or whitespace) before the header; the
# PDF specification lets readers look for it within the first 1024 bytes.
_PDF_HEADER_WINDOW = 1024

EXTENSIONS = {
    MediaType.PDF: ".pdf",
    MediaType.PNG: ".png",
    MediaType.JPEG: ".jpg",
    MediaType.TIFF: ".tif",
}

_UNSAFE = re.compile(r"[^A-Za-z0-9._ ()-]+")


class UnsupportedFileType(ValueError):
    """The content is not one of the accepted document types."""


def detect_media_type(head: bytes) -> MediaType:
    """Return the media type of a file from its first bytes (at least 1 KiB if available)."""
    for signature, media_type in _SIGNATURES:
        if head.startswith(signature):
            return media_type
    if b"%PDF-" in head[:_PDF_HEADER_WINDOW]:
        return MediaType.PDF
    raise UnsupportedFileType("Only PDF, PNG, JPEG and TIFF documents are accepted")


def safe_filename(name: str | None, media_type: MediaType) -> str:
    """A display name without paths, control characters or shell/HTML metacharacters.

    Only used for display and the download's Content-Disposition; files are stored under
    their SHA-256, never under a client-supplied name.
    """
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    base = _UNSAFE.sub("_", base).strip(" ._")
    stem = base.rsplit(".", 1)[0] if "." in base else base
    stem = stem[:120] or "document"
    return stem + EXTENSIONS[media_type]
