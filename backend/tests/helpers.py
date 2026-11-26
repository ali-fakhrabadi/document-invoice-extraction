"""Small, dependency-free builders for test documents.

``make_pdf`` writes a valid PDF 1.4 file with one Helvetica text block per page (an empty
string gives a page without a text layer, like a scan). Images come from Pillow.
"""

from __future__ import annotations

import io

from PIL import Image


def _escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(page_texts: list[str], width: int = 595, height: int = 842) -> bytes:
    objects: dict[int, bytes] = {}
    count = len(page_texts)
    page_ids = [4 + 2 * i for i in range(count)]
    content_ids = [5 + 2 * i for i in range(count)]
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode()
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for index, text in enumerate(page_texts):
        ops = ["BT", "/F1 11 Tf", "14 TL", f"50 {height - 60} Td"]
        ops += [f"({_escape(line)}) Tj T*" for line in text.split("\n") if line]
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects[content_ids[index]] = (
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        )
        objects[page_ids[index]] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_ids[index]} 0 R >>"
        ).encode()
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for oid in sorted(objects):
        offsets[oid] = len(out)
        out += f"{oid} 0 obj\n".encode() + objects[oid] + b"\nendobj\n"
    xref = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n".encode()
    out += b"0000000000 65535 f \n"
    for oid in range(1, size):
        out += f"{offsets[oid]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


INVOICE_TEXT = (
    "Northwind Paper Supplies Ltd\n"
    "Invoice INV-2026-0042\n"
    "Invoice date: 2026-11-02   Due date: 2026-12-02\n"
    "A4 copy paper, 10 boxes x 24.50 = 245.00\n"
    "Subtotal 245.00  VAT 20% 49.00  Total 294.00 GBP"
)


def make_image(
    fmt: str, size: tuple[int, int] = (850, 1100), dpi: int | None = 200, frames: int = 1
) -> bytes:
    buffer = io.BytesIO()
    images = [Image.new("L", size, color=255 - 10 * i) for i in range(frames)]
    kwargs: dict[str, object] = {}
    if dpi:
        kwargs["dpi"] = (dpi, dpi)
    if frames > 1:
        kwargs["save_all"] = True
        kwargs["append_images"] = images[1:]
    images[0].save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()
