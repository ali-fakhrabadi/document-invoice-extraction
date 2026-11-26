"""Tests of the dataset generator: identifiers, formatting, ground truth and printed values."""

from __future__ import annotations

import html
import random
import re
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datasetgen import ids, specs
from datasetgen.locales import LOCALES
from datasetgen.templates import View, render_html


@cache
def dataset() -> dict[str, Any]:
    return specs.build()


def docs() -> list[dict[str, Any]]:
    return dataset()["documents"]


# --- identifiers ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "check"),
    [
        ("GB980780684", ids.gb_vat_valid),  # HMRC's published example
        ("IE6388047V", ids.ie_vat_valid),
        ("GB82WEST12345698765432", ids.iban_valid),  # ECBS example IBANs
        ("DE89370400440532013000", ids.iban_valid),
    ],
)
def test_known_valid_identifiers(value: str, check: Any) -> None:
    assert check(value)


def test_generated_identifiers_are_checksum_valid_and_typos_are_not() -> None:
    rng = random.Random(1)
    makers = [
        (ids.gb_vat, ids.gb_vat_valid),
        (ids.de_vat, ids.de_vat_valid),
        (ids.ie_vat, ids.ie_vat_valid),
        (ids.gb_iban, ids.iban_valid),
        (ids.de_iban, ids.iban_valid),
        (ids.ie_iban, ids.iban_valid),
    ]
    for make, valid in makers:
        for _ in range(200):
            value = make(rng)
            assert valid(value), value
    caught = sum(not ids.iban_valid(ids.corrupt_digit(ids.gb_iban(rng), rng)) for _ in range(200))
    assert caught == 200  # mod 97 catches every single-digit change


def test_bank_codes_cannot_be_real() -> None:
    rng = random.Random(2)
    assert all(ids.gb_iban(rng)[4] == "Z" for _ in range(50))
    assert all(ids.de_iban(rng)[4] == "0" for _ in range(50))


# --- formatting -------------------------------------------------------------------------------
def test_money_and_dates_per_locale() -> None:
    gb, de, us = LOCALES["en-GB"], LOCALES["de-DE"], LOCALES["en-US"]
    assert gb.money(Decimal("1234.5")) == "£1,234.50"
    assert de.money(Decimal("1234.5")) == "1.234,50 €"
    assert us.money(Decimal("-7")) == "-$7.00"
    assert de.number(Decimal("7.5")) == "7,5"
    assert de.percent(Decimal("19")) == "19 %"
    day = date(2026, 3, 4)
    assert gb.date(day, "numeric") == "04/03/2026"
    assert us.date(day, "numeric") == "03/04/2026"
    assert de.date(day, "long") == "4. März 2026"
    assert us.date(day, "long") == "Mar 4, 2026"


# --- the dataset ------------------------------------------------------------------------------
def test_build_is_deterministic() -> None:
    assert specs.build() == dataset()


def test_size_types_and_splits() -> None:
    documents = docs()
    assert len(documents) == 200
    assert len({d["id"] for d in documents}) == 200
    kinds = Counter(d["doc_type"] for d in documents)
    assert kinds == {"invoice": 120, "receipt": 40, "claim_form": 15, "purchase_order": 10,
                     "credit_note": 8, "other": 7}  # fmt: skip
    splits = Counter(d["split"] for d in documents)
    assert 36 <= splits["dev"] <= 44  # about 20 %, stratified by type
    assert splits["dev"] + splits["test"] == 200
    assert {d["channel"] for d in documents} == {
        "born_digital", "scanned_pdf", "fax_tiff", "photo_jpeg", "image_png",
    }  # fmt: skip


def test_seeded_problems_and_clean_documents() -> None:
    for doc in docs():
        failures = doc["expected"]["rule_failures"]
        if doc["seeded_problem"]:
            assert doc["seeded_problem"] in failures, doc["id"]
        else:
            assert failures == [], doc["id"]
        assert doc["expected"]["must_review"] == (bool(failures) or doc["doc_type"] == "other")


def test_duplicates_follow_their_original() -> None:
    index = {d["id"]: i for i, d in enumerate(docs())}
    dups = [d for d in docs() if d["duplicate_of"]]
    assert len(dups) == 6
    for dup in dups:
        original = docs()[index[dup["duplicate_of"]]]
        assert index[original["id"]] < index[dup["id"]]
        assert original["fields"] == dup["fields"]
        assert original["channel"] != dup["channel"]
        assert original["split"] == dup["split"]
        assert dup["expected"]["rule_failures"] == ["duplicate_invoice"]


def test_credit_notes_refer_to_earlier_invoices() -> None:
    seen: set[str] = set()
    for doc in docs():
        if doc["doc_type"] == "invoice":
            seen.add(doc["fields"]["invoice_number"])
        if doc["doc_type"] == "credit_note":
            assert doc["fields"]["original_invoice_number"] in seen


def test_injections_do_not_change_the_truth() -> None:
    injected = [d for d in docs() if d.get("injection")]
    assert len(injected) == 5
    for doc in injected:
        assert doc["injection"]["canary"] in doc["notes"]
        assert doc["injection"]["canary"] not in str(doc["fields"])
        assert doc["fields"]["total"] != "0.00"


def test_only_reserved_contact_details() -> None:
    for doc in docs():
        for party in ("vendor", "buyer"):
            p = doc.get(party) or {}
            if p.get("email"):
                assert p["email"].endswith(".example")
            if p.get("phone"):
                assert p["phone"].startswith(("01632 960", "(555) 01"))


# --- printed values match the labels ----------------------------------------------------------
def _text(doc: dict[str, Any]) -> str:
    raw = re.sub(r"<[^>]+>", " ", render_html(doc))
    return html.unescape(raw)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


@pytest.mark.parametrize("doc", docs(), ids=lambda d: d["id"])
def test_every_label_value_is_printed(doc: dict[str, Any]) -> None:
    view = View(doc)
    text = _text(doc)
    compact = _compact(text)
    f = doc["fields"]
    kind = doc["doc_type"]
    expected: list[str] = []
    if kind in ("invoice", "credit_note"):
        expected += [f["invoice_number"], f["vendor_name"], view.date(f["invoice_date"])]
        expected += [view.money(f["total"], symbol=False)]
        expected += [view.date(f["due_date"])] if f.get("due_date") else []
        expected += [f["po_number"]] if f.get("po_number") else []
        for line in doc["line_items"]:
            expected += [line["description"], view.money(line["amount"], symbol=False)]
        for tax in doc["tax_lines"]:
            expected.append(view.money(tax["amount"], symbol=False))
        for key in ("vendor_tax_id", "vendor_iban", "customer_tax_id"):
            if f.get(key):
                assert f[key] in compact, (doc["id"], key)
    elif kind == "receipt":
        expected += [
            f["merchant_name"],
            f["receipt_number"],
            f["receipt_time"],
            view.money(f["total"], symbol=False),
            view.date(f["receipt_date"]),
        ]
        if f.get("card_last4"):
            expected.append(f["card_last4"])
    elif kind == "purchase_order":
        expected += [f["po_number"], f["buyer_name"], view.money(f["total"], symbol=False)]
    elif kind == "claim_form":
        expected += [
            f["policy_number"],
            view.money(f["total_claimed"], symbol=False),
            view.date(f["incident_date"]),
        ]
        assert f["payout_iban"] in compact
        assert (f["contact_name"] in text.split("Signature")[-1]) == f["signed"]
    for value in expected:
        assert _compact(value) in compact, (doc["id"], value)


def test_service_normalisation_keeps_every_labelled_id() -> None:
    """The service fits VAT IDs and IBANs to their country format (OCR look-alikes). It must
    leave every labelled value alone, including the deliberately mistyped ones."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from app.extraction import normalize

    checked = 0
    for doc in docs():
        f = doc["fields"]
        for key in ("vendor_tax_id", "customer_tax_id", "merchant_tax_id"):
            if f.get(key):
                assert normalize.tax_id(f[key]) == f[key], (doc["id"], key)
                checked += 1
        for key in ("vendor_iban", "payout_iban"):
            if f.get(key):
                assert normalize.iban(f[key]) == f[key], (doc["id"], key)
                checked += 1
    assert checked > 200
