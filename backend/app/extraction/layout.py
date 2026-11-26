"""Words with positions -> text lines that keep the page's columns.

The PDF text layer and Tesseract both return words with boxes. Words are grouped into rows by
their vertical centre, sorted left to right, and joined with spaces proportional to the gap, so
a table row reads ``Toner cartridge    2    £64.00    £128.00`` instead of the words of each
column in separate blocks. The model reads these lines; the boxes become evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 100.0


@dataclass
class Line:
    text: str
    # Box as fractions of the page size (0..1), so it is independent of the render scale.
    bbox: tuple[float, float, float, float]
    conf: float
    words: list[Word] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "bbox": [round(v, 4) for v in self.bbox],
            "conf": round(self.conf, 1),
        }


def group_lines(words: list[Word], width: float, height: float) -> list[Line]:
    words = [w for w in words if w.text.strip()]
    if not words:
        return []
    heights = [w.y1 - w.y0 for w in words if w.y1 > w.y0]
    tolerance = (median(heights) if heights else 10.0) * 0.55
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: ((w.y0 + w.y1) / 2, w.x0)):
        centre = (word.y0 + word.y1) / 2
        if rows:
            row = rows[-1]
            row_centre = sum((w.y0 + w.y1) / 2 for w in row) / len(row)
            if abs(centre - row_centre) <= tolerance:
                row.append(word)
                continue
        rows.append([word])
    lines = []
    for row in rows:
        row.sort(key=lambda w: w.x0)
        char_w = median((w.x1 - w.x0) / max(len(w.text), 1) for w in row) or 5.0
        parts = [row[0].text]
        for prev, word in pairwise(row):
            gap = word.x0 - prev.x1
            spaces = 1 if gap < char_w * 2.2 else min(8, max(2, round(gap / char_w / 2)))
            parts.append(" " * spaces + word.text)
        x0 = min(w.x0 for w in row)
        y0 = min(w.y0 for w in row)
        x1 = max(w.x1 for w in row)
        y1 = max(w.y1 for w in row)
        lines.append(
            Line(
                text="".join(parts),
                bbox=(x0 / width, y0 / height, x1 / width, y1 / height),
                conf=sum(w.conf for w in row) / len(row),
                words=row,
            )
        )
    return lines
