"""Document inspection: page count, page sizes and whether each page has a text layer.

Runs inside the sandboxed child process (see ``sandbox.py``), so a malformed or hostile file
can only crash or exhaust that child. Errors are reported as ``InspectionError`` with a stable
code; ``permanent`` errors are not retried.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# A page counts as having a usable text layer from this many non-whitespace characters on.
# Scanned PDFs often carry a few stray characters (page numbers, a producer stamp).
MIN_TEXT_CHARS = 20
# Images carry no physical size unless the file says so; scans are commonly 300 dpi.
DEFAULT_IMAGE_DPI = 300.0


@dataclass
class PageInfo:
    page_no: int
    width_pt: float
    height_pt: float
    text_chars: int
    text_source: str  # text_layer | needs_ocr


@dataclass
class Inspection:
    page_count: int
    has_text_layer: bool
    pages: list[PageInfo] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Inspection:
        return cls(
            page_count=data["page_count"],
            has_text_layer=data["has_text_layer"],
            pages=[PageInfo(**p) for p in data["pages"]],
        )


class InspectionError(Exception):
    def __init__(self, code: str, message: str, *, permanent: bool):
        super().__init__(message)
        self.code = code
        self.message = message
        self.permanent = permanent


def inspect_pdf(path: str, max_pages: int) -> Inspection:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise InspectionError(
                "encrypted_pdf", "The PDF is password-protected", permanent=True
            ) from exc
        raise InspectionError("invalid_pdf", "The PDF could not be read", permanent=True) from exc
    try:
        count = len(pdf)
        if count == 0:
            raise InspectionError("empty_pdf", "The PDF has no pages", permanent=True)
        if count > max_pages:
            raise InspectionError(
                "too_many_pages",
                f"The PDF has {count} pages; the limit is {max_pages}",
                permanent=True,
            )
        pages: list[PageInfo] = []
        for index in range(count):
            page = pdf[index]
            try:
                width, height = page.get_size()
                textpage = page.get_textpage()
                try:
                    text = textpage.get_text_range()
                finally:
                    textpage.close()
            finally:
                page.close()
            chars = sum(1 for c in text if not c.isspace())
            pages.append(
                PageInfo(
                    page_no=index + 1,
                    width_pt=round(float(width), 2),
                    height_pt=round(float(height), 2),
                    text_chars=chars,
                    text_source="text_layer" if chars >= MIN_TEXT_CHARS else "needs_ocr",
                )
            )
    finally:
        pdf.close()
    return Inspection(
        page_count=count,
        has_text_layer=all(p.text_source == "text_layer" for p in pages),
        pages=pages,
    )


def inspect_image(path: str, max_pages: int, max_pixels: int) -> Inspection:
    from PIL import Image, UnidentifiedImageError

    # Pillow raises DecompressionBombError above twice this value; anything above the limit
    # itself is rejected below before a frame is decoded.
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(path) as image:
            frames = getattr(image, "n_frames", 1)
            if frames > max_pages:
                raise InspectionError(
                    "too_many_pages",
                    f"The image has {frames} pages; the limit is {max_pages}",
                    permanent=True,
                )
            pages: list[PageInfo] = []
            for index in range(frames):
                image.seek(index)
                width_px, height_px = image.size
                if width_px * height_px > max_pixels:
                    raise InspectionError(
                        "image_too_large",
                        f"Page {index + 1} has {width_px}x{height_px} pixels; "
                        f"the limit is {max_pixels}",
                        permanent=True,
                    )
                dpi_x, dpi_y = _dpi(image.info.get("dpi"))
                # Decode the frame: a truncated or corrupt file fails here, not during OCR.
                image.load()
                pages.append(
                    PageInfo(
                        page_no=index + 1,
                        width_pt=round(width_px * 72.0 / dpi_x, 2),
                        height_pt=round(height_px * 72.0 / dpi_y, 2),
                        text_chars=0,
                        text_source="needs_ocr",
                    )
                )
    except Image.DecompressionBombError as exc:
        raise InspectionError(
            "image_too_large", "The image exceeds the pixel limit", permanent=True
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise InspectionError(
            "invalid_image", "The image could not be read", permanent=True
        ) from exc
    return Inspection(page_count=len(pages), has_text_layer=False, pages=pages)


def _dpi(value: Any) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in value)
    except (TypeError, ValueError):
        return DEFAULT_IMAGE_DPI, DEFAULT_IMAGE_DPI
    if not (30 <= x <= 2400 and 30 <= y <= 2400):
        return DEFAULT_IMAGE_DPI, DEFAULT_IMAGE_DPI
    return x, y


def inspect(path: str, media_type: str, max_pages: int, max_pixels: int) -> Inspection:
    if media_type == "application/pdf":
        return inspect_pdf(path, max_pages)
    if media_type in ("image/png", "image/jpeg", "image/tiff"):
        return inspect_image(path, max_pages, max_pixels)
    raise InspectionError("unsupported_type", f"Unsupported type {media_type}", permanent=True)
