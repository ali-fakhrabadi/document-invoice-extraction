"""The OCR quality measures, on hand-made examples."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ocr_quality import distance, normalise, score_page, summarise


def test_distance() -> None:
    assert distance("", "") == 0
    assert distance("kitten", "sitting") == 3
    assert distance("Total 294.00", "Total 294.00") == 0
    assert distance("abc", "") == 3


def test_whitespace_and_unicode_forms_do_not_count() -> None:
    assert normalise("Total\r\n  due\t£294.00 ") == "Total due £294.00"
    assert normalise("ﬁle") == "file"  # NFKC folds the ligature


def test_page_scores() -> None:
    page = score_page("Invoice INV-1\nTota1 294.00", "Invoice INV-1\r\nTotal 294.00")
    assert page["distance"] == 1
    assert page["reference_chars"] == len("Invoice INV-1 Total 294.00")
    assert (page["reference_words"], page["ocr_words"], page["common_words"]) == (4, 4, 3)


def test_reading_order_counts_for_cer_but_not_for_words() -> None:
    page = score_page("Total 294.00 Invoice INV-1", "Invoice INV-1 Total 294.00")
    assert page["distance"] > 0
    assert page["common_words"] == 4


def test_summary_by_channel() -> None:
    pages = [
        {"channel": "fax_tiff", **score_page("abcd", "abcd")},
        {"channel": "photo_jpeg", **score_page("abxd efgh", "abcd efgh")},
    ]
    summary = summarise(pages)
    assert summary["all"]["pages"] == 2
    assert summary["all"]["cer"] == round(1 / 13, 4)
    assert summary["by_channel"]["fax_tiff"]["cer"] == 0.0
    assert summary["by_channel"]["photo_jpeg"]["word_recall"] == 0.5
