from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.extraction import normalize as n
from app.extraction import schema as schemas
from app.extraction.classify import classify
from app.extraction.layout import Word, group_lines


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,234.56", "1234.56"),
        ("1.234,56", "1234.56"),
        ("£3,873.68", "3873.68"),
        ("4.502,03 €", "4502.03"),
        ("1 234,56", "1234.56"),
        ("12,5", "12.5"),
        ("1,234", "1234"),  # comma + three digits: thousands
        ("8.875", "8.875"),  # point + three digits: a decimal (rates, model output)
        ("-5.00", "-5.00"),
        ("(5.00)", "-5.00"),
        ("23%", "23"),
        (294, "294"),
        (Decimal("7.5"), "7.5"),
    ],
)
def test_decimal(raw: object, expected: str) -> None:
    assert n.decimal(raw) == Decimal(expected)


def test_money_rounds_and_rejects_text() -> None:
    assert n.money("12.345") == Decimal("12.35")
    assert n.money("n/a") is None
    assert n.money(None) is None
    assert n.decimal(True) is None


def test_numbers_in_a_line() -> None:
    assert n.numbers_in("Carpet deep clean 100 £3.76 20% £376.00") == {
        Decimal("100"), Decimal("3.76"), Decimal("20"), Decimal("376.00"),
    }  # fmt: skip
    # Dates are not numbers; an ambiguous "1.250" gives both readings.
    assert n.numbers_in("Datum 31.05.2026 total 1.250") == {Decimal("1.250"), Decimal("1250")}
    # Columns separated by spaces are separate numbers.
    assert n.numbers_in("backup      5     135.92") == {Decimal("5"), Decimal("135.92")}


@pytest.mark.parametrize(
    ("raw", "order", "expected"),
    [
        ("2026-11-02", "dmy", date(2026, 11, 2)),
        ("04/03/2026", "dmy", date(2026, 3, 4)),
        ("04/03/2026", "mdy", date(2026, 4, 3)),
        ("31.05.2026", "dmy", date(2026, 5, 31)),
        ("4. März 2026", "dmy", date(2026, 3, 4)),
        ("Mar 4, 2026", "dmy", date(2026, 3, 4)),
        ("8 September 2026", "mdy", date(2026, 9, 8)),
        ("31/02/2026", "dmy", None),
        ("soon", "dmy", None),
    ],
)
def test_dates(raw: str, order: n.DayOrder, expected: date | None) -> None:
    assert n.parse_date(raw, order) == expected


def test_identifiers() -> None:
    assert n.tax_id("GB 123 4567 89") == "GB123456789"
    assert n.tax_id("de 123.456.789") == "DE123456789"
    assert n.tax_id("12-3456789") == "12-3456789"
    assert n.iban("de73 0698 8003 3440 4757 34") == "DE73069880033440475734"
    assert n.time_of_day("16.34 Uhr") == "16:34"
    assert n.time_of_day("25:00") is None
    assert n.currency("€") == "EUR"
    assert n.currency("gbp") == "GBP"
    assert n.currency("pounds") is None
    assert n.boolean("yes") is True
    assert n.day_order("USD") == "mdy"
    assert n.day_order("EUR") == "dmy"


# --- schemas ----------------------------------------------------------------------------------
def test_registry_and_strict_json_schema() -> None:
    registry = schemas.registry()
    assert set(registry) == {"invoice", "credit_note", "receipt", "purchase_order", "claim_form"}
    invoice = registry["invoice"]
    js = invoice.json_schema()
    assert js["additionalProperties"] is False
    assert set(js["required"]) == set(js["properties"])
    assert js["properties"]["total"] == {"type": ["number", "null"]}
    items = js["properties"]["line_items"]["items"]
    assert items["additionalProperties"] is False and set(items["required"]) == set(
        items["properties"]
    )
    claim = registry["claim_form"].json_schema()
    assert claim["properties"]["incident_type"]["enum"][-1] is None
    assert "total" in invoice.critical_fields and "customer_name" not in invoice.critical_fields
    assert "- vendor_iban (as printed)" in invoice.field_guide()


def test_normalise_model_answer() -> None:
    invoice = schemas.get("invoice")
    raw = {
        "invoice_number": " INV-2026-0042 ",
        "invoice_date": "02/11/2026",
        "due_date": None,
        "vendor_tax_id": "GB 123 4567 89",
        "vendor_iban": "gb82 west 1234 5698 7654 32",
        "currency": "£",
        "total": Decimal("294"),
        "subtotal": "245,00",
        "unexpected": "dropped",
        "line_items": [
            {
                "description": "Paper",
                "quantity": Decimal("10.0"),
                "unit_price": "24.5",
                "tax_rate": 20,
                "amount": "245",
            },
            {
                "description": None,
                "quantity": None,
                "unit_price": None,
                "tax_rate": None,
                "amount": None,
            },
        ],
    }
    out = invoice.normalise(raw, "dmy")
    assert out["invoice_number"] == "INV-2026-0042"
    assert out["invoice_date"] == "2026-11-02"
    assert out["vendor_tax_id"] == "GB123456789"
    assert out["vendor_iban"] == "GB82WEST12345698765432"
    assert out["currency"] == "GBP"
    assert (out["total"], out["subtotal"], out["tax_total"]) == ("294.00", "245.00", None)
    assert "unexpected" not in out
    assert out["line_items"] == [
        {
            "description": "Paper",
            "quantity": "10",
            "unit_price": "24.50",
            "tax_rate": "20",
            "amount": "245.00",
        }
    ]
    assert out["tax_lines"] == []
    claim = schemas.get("claim_form").normalise(
        {"incident_type": "Water damage", "signed": "true", "line_items": []}, "dmy"
    )
    assert claim["incident_type"] == "water_damage"
    assert claim["signed"] is True
    with pytest.raises(KeyError):
        schemas.get("passport")


# --- layout and classification ----------------------------------------------------------------
def test_words_become_rows_with_column_gaps() -> None:
    words = [
        Word("Toner", 10, 100, 60, 112),
        Word("cartridge", 64, 101, 140, 113),
        Word("2", 300, 99, 308, 111),
        Word("£128.00", 450, 100, 520, 112, conf=80),
        Word("Total", 10, 140, 50, 152),
    ]
    lines = group_lines(words, 600, 800)
    assert [line.text.split() for line in lines] == [
        ["Toner", "cartridge", "2", "£128.00"], ["Total"],
    ]  # fmt: skip
    assert "cartridge" + " " * 2 in lines[0].text  # a column gap is wider than one space
    assert lines[0].bbox[0] == pytest.approx(10 / 600)
    assert lines[0].conf == pytest.approx(95.0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Northwind Paper Ltd\nInvoice\nInvoice No. 42\nTotal due £10.00", "invoice"),
        ("Brightfeld GmbH\nRechnung RE-26-1\nRechnungsdatum 01.02.2026", "invoice"),
        ("Kestrel Ltd\nCredit Note\nRefers to invoice INV-1\nTotal £5.00", "credit_note"),
        ("Corner Coffee\n09/07/2026 Receipt 748205\nTOTAL $39.00\nCASH", "receipt"),
        ("Bürowelt Albers\nBon 103643\nSUMME EUR 33,69\nKarte ****1234", "receipt"),
        ("Marlow Home Retail\nPurchase Order\nOrder date 15/05/2026", "purchase_order"),
        ("Harbourside Mutual\nClaim Form\nPolicy number HMI-1\nTotal claimed £5", "claim_form"),
        ("Liffey Office\nPayment reminder\nYour invoice INV-7 is overdue.", "other"),
        ("Nordlicht GmbH\nLieferschein LS-1\nReceived by:", "other"),
        ("Hello world, nothing to see here", "other"),
    ],
)
def test_classify(text: str, expected: str) -> None:
    assert classify([text.split("\n")]).doc_type == expected


# --- OCR look-alikes in identifiers -----------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("IE79570131", "IE7957013I"),  # the check letter read as a one
        ("GB98O78O684", "GB980780684"),  # zeros read as the letter O
        ("DE 434 721 9I3", "DE434721913"),
        ("IE3416538R", "IE3416538R"),  # already right: unchanged
        ("GB980780685", "GB980780685"),  # a wrong digit is not "repaired"
        ("FR12345678901", "FR12345678901"),  # unknown format: only compacted
    ],
)
def test_vat_ids_fit_their_country_format(raw: str, expected: str) -> None:
    assert n.tax_id(raw) == expected


# Test split, run 1: the model sometimes copies the printed label with the number.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("EIN: 10-5358264", "10-5358264"),
        ("EIN 54-2862187", "54-2862187"),
        ("Tax ID: 73-2257758", "73-2257758"),
        ("VAT No.: GB984 0875 76", "GB984087576"),
        ("VAT No. GB 984 0875 76", "GB984087576"),
        ("USt-IdNr. DE 389 665 530", "DE389665530"),
        ("VAT Reg No IE 3416538R", "IE3416538R"),
        ("NO123456789MVA", "NO123456789MVA"),  # a number that starts like a label word
    ],
)
def test_labels_in_front_of_tax_ids_are_dropped(raw: str, expected: str) -> None:
    assert n.tax_id(raw) == expected


def test_ibans_fit_their_country_format() -> None:
    assert n.iban("IEO4 ZGJW 7191 2040 7523 84") == "IE04ZGJW71912040752384"
    assert n.iban("GB82 WEST 1234 5698 7654 32") == "GB82WEST12345698765432"
    assert n.iban("GB82 W3ST 1234 5698 7654 32") == "GB82W3ST12345698765432"  # 3: no look-alike
    assert n.iban("DE89 37O4 0044 0532 0130 00") == "DE89370400440532013000"
    assert n.iban("DE89 3704") == "DE893704"  # too short to fit: left alone


def test_identifiers_and_card_digits() -> None:
    assert n.identifier("HMI -930608 - C") == "HMI-930608-C"
    assert n.identifier(" RE-26 / 1187 ") == "RE-26/1187"
    assert n.last4("************5503") == "5503"
    assert n.last4("**#8#88***8545") == "8545"
    assert n.last4("ae TAL") is None
    receipt = schemas.get("receipt")
    out = receipt.normalise({"card_last4": "CARD ****0203", "receipt_date": "07/05/2026"}, "dmy")
    assert out["card_last4"] == "0203"
    assert out["receipt_date"] == "2026-05-07"
