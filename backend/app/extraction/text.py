"""Read the text of every page: the PDF text layer where there is one, OCR everywhere else.

Runs inside the sandboxed child process (``worker/sandbox.py``) because it parses the uploaded
file. Also renders a preview image of each page (PNG, about 110 dpi) for the review screen and
for model providers that read images.
"""

from __future__ import annotations

import io
import time
from typing import Any

from PIL import Image

from app.extraction.layout import Word, group_lines
from app.extraction.ocr import ocr_page
from app.worker.inspect import MIN_TEXT_CHARS

OCR_DPI = 300
PREVIEW_DPI = 110
PREVIEW_MAX = 1600


def _preview(image: Image.Image) -> bytes:
    copy = image.convert("RGB")
    copy.thumbnail((PREVIEW_MAX, PREVIEW_MAX))
    out = io.BytesIO()
    copy.save(out, "PNG", optimize=True)
    return out.getvalue()


def _text_layer_page(plumber_page: Any) -> dict[str, Any]:
    words = [
        Word(w["text"], float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]))
        for w in plumber_page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
    ]
    lines = group_lines(words, float(plumber_page.width), float(plumber_page.height))
    return {"lines": [line.to_dict() for line in lines], "mean_conf": 100.0, "skew_deg": 0.0}


def read_pdf(path: str, languages: str) -> dict[str, Any]:
    import pdfplumber
    import pypdfium2 as pdfium

    pages: list[dict[str, Any]] = []
    previews: list[bytes] = []
    document = pdfium.PdfDocument(path)
    try:
        with pdfplumber.open(path) as plumber:
            for index in range(len(document)):
                started = time.perf_counter()
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    chars = sum(1 for c in textpage.get_text_range() if not c.isspace())
                    textpage.close()
                    if chars >= MIN_TEXT_CHARS:
                        result = _text_layer_page(plumber.pages[index]) | {"source": "text_layer"}
                        image = page.render(scale=PREVIEW_DPI / 72).to_pil()
                    else:
                        scan = page.render(scale=OCR_DPI / 72, grayscale=True).to_pil()
                        result = ocr_page(scan, languages) | {"source": "ocr"}
                        image = result.pop("image")
                    previews.append(_preview(image))
                finally:
                    page.close()
                result["page_no"] = index + 1
                result["duration_ms"] = int((time.perf_counter() - started) * 1000)
                pages.append(result)
    finally:
        document.close()
    return {"pages": pages, "previews": previews}


def read_image(path: str, languages: str) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    previews: list[bytes] = []
    with Image.open(path) as image:
        for index in range(getattr(image, "n_frames", 1)):
            started = time.perf_counter()
            image.seek(index)
            frame = image.convert("L")
            # Very small images (screenshots, low-resolution exports) are scaled up for OCR.
            if max(frame.size) < 1800:
                factor = 1800 / max(frame.size)
                frame = frame.resize(
                    (round(frame.width * factor), round(frame.height * factor)),
                    Image.Resampling.LANCZOS,
                )
            result = ocr_page(frame, languages) | {"source": "ocr"}
            previews.append(_preview(result.pop("image")))
            result["page_no"] = index + 1
            result["duration_ms"] = int((time.perf_counter() - started) * 1000)
            pages.append(result)
    return {"pages": pages, "previews": previews}


def read_text(path: str, media_type: str, languages: str = "eng+deu") -> dict[str, Any]:
    if media_type == "application/pdf":
        return read_pdf(path, languages)
    return read_image(path, languages)
