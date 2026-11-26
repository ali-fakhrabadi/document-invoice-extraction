"""Render document specs to files: Chromium prints the HTML to PDF, Pillow turns pages into
scans, faxes, phone photos or plain images.

Every random choice comes from the document's own ``render.seed``, so one document can be
re-rendered on its own. Chromium's PDFs carry creation timestamps; they are replaced by a fixed
value of the same length (the cross-reference table stays valid). Rendering is still tied to the
Chromium and font versions of the image, so the manifest records each file's SHA-256.
"""

from __future__ import annotations

import io
import random
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from datasetgen.templates import render_html

FIXED_STAMP = b"D:20261126000000+00'00'"
_STAMP = re.compile(rb"D:\d{14}[+\-Z][^)]{0,8}")
FIXED_TIME = time.strptime("2026-11-26", "%Y-%m-%d")
MARGINS = {"top": "16mm", "bottom": "18mm", "left": "16mm", "right": "16mm"}
_FOOTER = {
    "de-DE": "Seite <span class='pageNumber'></span> von <span class='totalPages'></span>",
}
_FOOTER_DEFAULT = "Page <span class='pageNumber'></span> of <span class='totalPages'></span>"


def _fix_stamps(pdf: bytes) -> bytes:
    def same_length(match: re.Match[bytes]) -> bytes:
        value = match.group(0)
        return (FIXED_STAMP + b" " * 40)[: len(value)] if len(value) >= len(FIXED_STAMP) else value

    return _STAMP.sub(same_length, pdf)


def print_pdf(page: Any, doc: dict[str, Any]) -> bytes:
    html = render_html(doc)
    page.emulate_media(media="print")
    if doc["doc_type"] == "receipt":
        page.set_viewport_size({"width": 302, "height": 900})
        page.set_content(html, wait_until="load")
        height_px = page.evaluate("Math.ceil(document.body.getBoundingClientRect().height)")
        pdf = page.pdf(
            width="80mm",
            height=f"{int(height_px) + 40}px",
            margin={"top": "4mm", "bottom": "4mm", "left": "4mm", "right": "4mm"},
            print_background=True,
        )
        return _fix_stamps(pdf)
    page.set_viewport_size({"width": 794, "height": 1123})
    page.set_content(html, wait_until="load")
    numbers = bool(doc.get("style", {}).get("page_numbers"))
    footer = _FOOTER.get(doc["locale"], _FOOTER_DEFAULT)
    pdf = page.pdf(
        format="Letter" if doc["locale"] == "en-US" else "A4",
        margin=MARGINS,
        print_background=True,
        display_header_footer=numbers,
        header_template="<span></span>",
        footer_template=(
            f"<div style='font-size:8px;width:100%;text-align:center;color:#666;"
            f"font-family:Liberation Sans'>{footer}</div>"
        ),
    )
    return _fix_stamps(pdf)


def rasterize(pdf: bytes, dpi: int, *, grayscale: bool = True) -> list[Image.Image]:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    try:
        images = []
        for index in range(len(document)):
            page = document[index]
            try:
                bitmap = page.render(scale=dpi / 72, grayscale=grayscale)
                images.append(bitmap.to_pil().convert("L" if grayscale else "RGB"))
            finally:
                page.close()
        return images
    finally:
        document.close()


def page_texts(pdf: bytes) -> list[str]:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    try:
        texts = []
        for index in range(len(document)):
            page = document[index]
            textpage = page.get_textpage()
            texts.append(textpage.get_text_range())
            textpage.close()
            page.close()
        return texts
    finally:
        document.close()


def _noise(rng: random.Random, size: tuple[int, int]) -> Image.Image:
    return Image.frombytes("L", size, rng.randbytes(size[0] * size[1]))


def scan(image: Image.Image, p: dict[str, Any], rng: random.Random) -> Image.Image:
    img = ImageEnhance.Contrast(image).enhance(p["contrast"])
    img = img.rotate(p["rotation"], resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    if p["blur"] > 0.05:
        img = img.filter(ImageFilter.GaussianBlur(p["blur"]))
    return Image.blend(img, _noise(rng, img.size), p["noise"])


def fax(image: Image.Image, p: dict[str, Any], rng: random.Random) -> Image.Image:
    img = image.rotate(p["rotation"], resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    threshold = p["threshold"]
    img = img.point(lambda v: 255 if v > threshold else 0).convert("1")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for _ in range(int(w * h * p["speckle"] / 50)):
        x, y = rng.randrange(w), rng.randrange(h)
        draw.point((x, y), fill=0)
    return img


def photo(image: Image.Image, p: dict[str, Any], rng: random.Random) -> Image.Image:
    paper = image.convert("RGB")
    tint = Image.new("RGB", paper.size, (250, 247, 238))
    paper = Image.blend(paper, tint, 0.08)
    if p["shadow"] > 0:
        gradient = (
            Image.linear_gradient("L").rotate(rng.choice([0, 90, 180, 270])).resize(paper.size)
        )
        dark = Image.new("RGB", paper.size, (60, 60, 60))
        mask = gradient.point(lambda v: int(v * p["shadow"]))
        paper = Image.composite(dark, paper, mask)
    margin_x, margin_y = int(paper.width * 0.09), int(paper.height * 0.07)
    canvas = Image.new(
        "RGB", (paper.width + 2 * margin_x, paper.height + 2 * margin_y), p["background"]
    )
    texture = _noise(rng, canvas.size).convert("RGB")
    canvas = Image.blend(canvas, texture, 0.06)
    canvas.paste(paper, (margin_x, margin_y))
    w, h = canvas.size
    k = p["perspective"]

    def jitter(x: float, y: float) -> tuple[float, float]:
        return x + rng.uniform(-k, k) * w, y + rng.uniform(-k, k) * h

    quad = (*jitter(0, 0), *jitter(0, h), *jitter(w, h), *jitter(w, 0))
    img = canvas.transform(canvas.size, Image.Transform.QUAD, quad, Image.Resampling.BICUBIC)
    img = img.rotate(
        p["rotation"], resample=Image.Resampling.BICUBIC, expand=False, fillcolor=p["background"]
    )
    img = img.filter(ImageFilter.GaussianBlur(p["blur"]))
    scale = p["long_side"] / max(img.size)
    return img.resize(
        (round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS
    )


def convert(doc: dict[str, Any], pdf: bytes) -> tuple[bytes, int]:
    """Return (file bytes, page count) for the document's channel."""
    channel = doc["channel"]
    p = doc["render"]
    rng = random.Random(p["seed"])
    if channel == "born_digital":
        return pdf, len(page_texts(pdf))
    if channel == "scanned_pdf":
        pages = [scan(img, p, rng) for img in rasterize(pdf, p["dpi"])]
        out = io.BytesIO()
        pages[0].save(
            out, "PDF", save_all=True, append_images=pages[1:], resolution=float(p["dpi"]),
            quality=p["jpeg_quality"], title=doc["id"], producer="dataset scanner",
            creationDate=FIXED_TIME, modDate=FIXED_TIME,
        )  # fmt: skip
        return out.getvalue(), len(pages)
    if channel == "fax_tiff":
        pages = [fax(img, p, rng) for img in rasterize(pdf, p["dpi"])]
        out = io.BytesIO()
        pages[0].save(
            out,
            "TIFF",
            save_all=True,
            append_images=pages[1:],
            compression="group4",
            dpi=(p["dpi"], p["dpi"]),
        )
        return out.getvalue(), len(pages)
    images = rasterize(pdf, 150 if channel == "photo_jpeg" else p["dpi"], grayscale=False)
    if len(images) != 1:
        raise ValueError(f"{doc['id']}: {channel} needs a one-page document, got {len(images)}")
    out = io.BytesIO()
    if channel == "photo_jpeg":
        photo(images[0], p, rng).save(out, "JPEG", quality=p["jpeg_quality"], optimize=True)
    else:
        images[0].save(out, "PNG", dpi=(p["dpi"], p["dpi"]), optimize=True)
    return out.getvalue(), 1


def render_all(
    documents: list[dict[str, Any]], out_dir: Path, only: set[str] | None = None
) -> list[dict[str, Any]]:
    """Render documents; return one record per document (file, sha256, bytes, pages, text)."""
    import hashlib

    from playwright.sync_api import sync_playwright

    records = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        for doc in documents:
            if only and doc["id"] not in only:
                continue
            pdf = print_pdf(page, doc)
            data, pages = convert(doc, pdf)
            target = out_dir / doc["file"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            records.append(
                {
                    "id": doc["id"],
                    "file": doc["file"],
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "bytes": len(data),
                    "pages": pages,
                    "page_text": page_texts(pdf),
                }
            )
            print(
                f"{doc['id']} {doc['channel']:<12} {pages}p {len(data) / 1024:8.1f} KiB", flush=True
            )
        browser.close()
    return records
