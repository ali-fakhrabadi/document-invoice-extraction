"""OCR of page images with Tesseract.

Before OCR a page is converted to grayscale, small rotations (scanner skew, a phone held at an
angle) are found with a projection profile and removed, and the contrast is stretched. Tesseract
runs single-threaded (``OMP_THREAD_LIMIT=1``) so it never takes over a shared host.
"""

from __future__ import annotations

import os
import re
from itertools import pairwise
from typing import Any, cast

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from app.extraction.layout import Line, Word, group_lines

DESKEW_RANGE = 7.0
DESKEW_STEP = 0.25


def _values(image: Image.Image) -> list[float]:
    """Pixel values of a single-band image."""
    return cast("list[float]", list(image.get_flattened_data()))


def _profile_score(image: Image.Image) -> float:
    rows = _values(image.resize((1, image.height), Image.Resampling.BOX))
    return float(sum((a - b) ** 2 for a, b in pairwise(rows)))


def skew_angle(image: Image.Image) -> float:
    """The rotation (degrees) that makes the text rows sharpest; 0 if none is clearly better."""
    small = image.convert("L")
    # The central part only: corners of a photo can still show background, which would
    # dominate the profile.
    w, h = small.size
    small = small.crop((int(w * 0.1), int(h * 0.1), int(w * 0.9), int(h * 0.9)))
    small.thumbnail((900, 1200))
    small = ImageOps.invert(ImageOps.autocontrast(small))
    best_angle, best_score = 0.0, _profile_score(small)
    baseline = best_score
    steps = int(DESKEW_RANGE / DESKEW_STEP)
    for i in range(-steps, steps + 1):
        angle = i * DESKEW_STEP
        if angle == 0:
            continue
        score = _profile_score(small.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=0))
        if score > best_score:
            best_angle, best_score = angle, score
    return best_angle if best_score > baseline * 1.02 else 0.0


def _bright_span(profile: list[float], threshold: float) -> tuple[int, int] | None:
    """The longest run of profile values above the threshold."""
    best: tuple[int, int] | None = None
    start = None
    for i, value in enumerate([*profile, -1.0]):
        if value > threshold and start is None:
            start = i
        elif value <= threshold and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    return best


def crop_to_paper(gray: Image.Image) -> tuple[Image.Image, bool]:
    """Cut away a darker background around a photographed page (phone photos). Returns the
    image and whether it was a photo with a background."""
    small = gray.copy()
    small.thumbnail((600, 600))
    binary = ImageOps.autocontrast(small, cutoff=2).point(lambda v: 255 if v > 150 else 0)
    cols = _values(binary.resize((binary.width, 1), Image.Resampling.BOX))
    rows = _values(binary.resize((1, binary.height), Image.Resampling.BOX))
    x = _bright_span([float(v) for v in cols], 0.45 * 255)
    y = _bright_span([float(v) for v in rows], 0.45 * 255)
    if not x or not y:
        return gray, False
    area = (x[1] - x[0]) * (y[1] - y[0]) / (binary.width * binary.height)
    if area > 0.92 or area < 0.15:
        return gray, False
    # Only a dark surround is background. A scan has white margins; a grey table header must
    # not be mistaken for the edge of the paper.
    total = sum(_values(small))
    inside = sum(_values(small.crop((x[0], y[0], x[1], y[1]))))
    outside_pixels = small.width * small.height - (x[1] - x[0]) * (y[1] - y[0])
    if outside_pixels <= 0 or (total - inside) / outside_pixels > 110:
        return gray, False
    sx, sy = gray.width / binary.width, gray.height / binary.height
    pad_x, pad_y = 0.01 * gray.width, 0.01 * gray.height
    box = (
        max(0, int(x[0] * sx - pad_x)),
        max(0, int(y[0] * sy - pad_y)),
        min(gray.width, int(x[1] * sx + pad_x)),
        min(gray.height, int(y[1] * sy + pad_y)),
    )
    return gray.crop(box), True


def paper_level(gray: Image.Image) -> int:
    """Brightness of the paper: the 90th percentile of the grey levels."""
    histogram = gray.histogram()
    target = 0.9 * sum(histogram)
    running = 0
    for level, count in enumerate(histogram):
        running += count
        if running >= target:
            return level
    return 255


def _rule_mask(gray: Image.Image, threshold: int) -> bytearray:
    """Mark thin horizontal lines (table rules, underlines) spanning at least 6 % of the width:
    1 = erase. Thick dark areas (a coloured header band) are not marked: a run counts only
    when the rows a few pixels above or below are light at the same place."""
    width, height = gray.size
    dark = bytes(0 if v < threshold else 1 for v in range(256))
    binary = gray.tobytes().translate(dark)
    mask = bytearray(width * height)
    min_run = max(40, int(width * 0.06))
    # Blurred rules are several pixels wide; look clearly beyond them.
    gap = 10
    pattern = re.compile(rb"\x00{%d,}" % min_run)
    for y in range(gap, height - gap):
        row = binary[y * width : (y + 1) * width]
        for m in pattern.finditer(row):
            start, end = m.span()
            above = binary[(y - gap) * width + start : (y - gap) * width + end]
            below = binary[(y + gap) * width + start : (y + gap) * width + end]
            if above.count(1) > 0.8 * (end - start) or below.count(1) > 0.8 * (end - start):
                mask[y * width + start : y * width + end] = b"\x01" * (end - start)
    return mask


def remove_rules(gray: Image.Image) -> Image.Image:
    """Erase horizontal and vertical table rules, which make Tesseract drop table rows. Both
    directions are found on the original image (erasing one first would cut the other into
    pieces too short to be recognised as rules)."""
    width, height = gray.size
    # Rules are clearly darker than the paper; grey paper (a photo) must not count as a rule.
    threshold = int(paper_level(gray) * 0.86)
    horizontal = Image.frombytes("L", (width, height), bytes(_rule_mask(gray, threshold)))
    rotated = gray.transpose(Image.Transpose.ROTATE_90)
    vertical = Image.frombytes("L", rotated.size, bytes(_rule_mask(rotated, threshold))).transpose(
        Image.Transpose.ROTATE_270
    )
    mask = ImageChops.lighter(horizontal, vertical).point(lambda v: 255 if v else 0)
    return Image.composite(Image.new("L", gray.size, 255), gray, mask)


def clear_dark_borders(gray: Image.Image) -> Image.Image:
    """Paint the dark background that touches the image edges white (left around a
    photographed page after cropping). Works on a quarter-size mask for speed."""
    w, h = gray.size
    small = gray.resize((max(1, w // 4), max(1, h // 4)), Image.Resampling.BOX)
    dark = int(paper_level(small) * 0.7)
    mask = small.point(lambda v: 255 if v < dark else 0)
    sw, sh = mask.size
    seeds = [(x, 0) for x in range(0, sw, 8)] + [(x, sh - 1) for x in range(0, sw, 8)]
    seeds += [(0, y) for y in range(0, sh, 8)] + [(sw - 1, y) for y in range(0, sh, 8)]
    found = False
    for seed in seeds:
        if mask.getpixel(seed) == 255:
            ImageDraw.floodfill(mask, seed, 128)
            found = True
    if not found:
        return gray
    background = mask.point(lambda v: 255 if v == 128 else 0).filter(ImageFilter.MaxFilter(5))
    background = background.resize((w, h), Image.Resampling.NEAREST)
    return Image.composite(Image.new("L", (w, h), 255), gray, background)


def prepare(image: Image.Image) -> tuple[Image.Image, float]:
    ocr_image, angle, _display = prepare_with_display(image)
    return ocr_image, angle


def prepare_with_display(image: Image.Image) -> tuple[Image.Image, float, Image.Image]:
    """Photos: crop to the paper, enlarge narrow crops, clear the background left at the edges.
    Scans: erase table rules. Both: remove skew, stretch contrast."""
    gray, photo = crop_to_paper(image.convert("L"))
    if photo:
        # Narrow crops (a photographed till receipt) have small text; Tesseract reads text
        # best at about 20-30 px per line.
        if gray.width < 1400:
            factor = min(3.0, 1400 / gray.width)
            gray = gray.resize(
                (round(gray.width * factor), round(gray.height * factor)), Image.Resampling.LANCZOS
            )
        gray = clear_dark_borders(gray)
    angle = skew_angle(gray)
    if angle:
        gray = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    # The display image has the same geometry as the OCR image (same crop and rotation), so
    # line boxes fit it, but keeps the table rules a person expects to see.
    return (gray if photo else remove_rules(gray)), angle, gray


def ocr_page(image: Image.Image, languages: str = "eng+deu", psm: int = 6) -> dict[str, Any]:
    """OCR one page image. Returns lines (with boxes and confidence), mean confidence, skew."""
    import pytesseract

    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    prepared, angle, display = prepare_with_display(image)
    data = pytesseract.image_to_data(
        prepared,
        lang=languages,
        config=f"--psm {psm}",
        output_type=pytesseract.Output.DICT,
    )
    words = []
    for i, text in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if not text.strip() or conf < 0:
            continue
        left, top, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(Word(text.strip(), left, top, left + w, top + h, conf))
    lines: list[Line] = group_lines(words, prepared.width, prepared.height)
    confs = [w.conf for w in words]
    return {
        "lines": [line.to_dict() for line in lines],
        "mean_conf": round(sum(confs) / len(confs), 1) if confs else 0.0,
        "skew_deg": angle,
        "words": len(words),
        # The line boxes are fractions of this image (cropped and deskewed); the page preview is
        # made from it, so highlighted evidence lines up with what the reviewer sees.
        "image": display,
    }
