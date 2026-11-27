"""Browser end-to-end tests: the React app, the API, the worker and the demo ERP together.

They run against a stack in fixture mode (the regex extractor instead of a model, so the
results are deterministic); ``scripts/e2e.sh`` starts a throwaway one, runs them and removes
it. Every run uses new invoice numbers, so they also pass against a stack that is kept.

    E2E_BASE_URL=http://127.0.0.1:8092 E2E_PASSWORD_FILE=secrets/demo_password \
        python -m pytest -q e2e

The documents are generated here: invoices from a vendor in the demo ERP's master data (the
dataset's vendor V001), one with a changed IBAN and one from a vendor the ERP does not know.
"""

from __future__ import annotations

import csv
import io
import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

BASE_URL = os.environ.get("E2E_BASE_URL", "").rstrip("/")
PASSWORD_FILE = os.environ.get("E2E_PASSWORD_FILE", "secrets/demo_password")
REVIEWER = "rita.reviewer@ledgerline.example"
VIEWER = "victor.viewer@ledgerline.example"
# The fixture extractor and the worker answer within seconds; the ERP push is a queued job.
PROCESSING_S = 120

pytestmark = pytest.mark.skipif(not BASE_URL, reason="E2E_BASE_URL is not set")

VENDOR = ["Northwind Paper Supplies Ltd", "Unit 4, Mill Lane", "Leeds LS9 8AB"]
VENDOR_VAT = "GB415964828"
VENDOR_IBAN = "GB57ZLIB64027522239579"


def iban(country: str, bban: str) -> str:
    """An IBAN with valid check digits (ISO 13616, mod 97)."""
    digits = "".join(str(int(c, 36)) for c in bban + country + "00")
    return f"{country}{98 - int(digits) % 97:02d}{bban}"


def spaced(value: str) -> str:
    return " ".join(value[i : i + 4] for i in range(0, len(value), 4))


def invoice_lines(
    number: str, vendor: list[str] = VENDOR, vat: str | None = VENDOR_VAT, account: str = ""
) -> list[str]:
    lines = [*vendor]
    if vat:
        lines.append(f"VAT No. {vat}")
    lines += [
        f"Invoice {number}",
        "Invoice date: 02/11/2026   Due date: 02/12/2026",
        "Bill to: Ledgerline Trading Ltd",
        "A4 copy paper  10  24.50  245.00",
        "Currency: GBP",
        "Total due £245.00",
        f"IBAN {spaced(account or VENDOR_IBAN)}",
    ]
    return lines


def make_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a text layer (Helvetica, WinAnsi encoding)."""

    def escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    body = " ".join(f"({escape(line)}) Tj T*" for line in lines)
    stream = f"BT /F1 11 Tf 15 TL 56 780 Td {body} ET".encode("cp1252")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture(scope="session")
def run_id() -> str:
    return time.strftime("%H%M%S") + uuid.uuid4().hex[:4].upper()


def sign_in(browser: Browser, email: str) -> Page:
    page = browser.new_context(base_url=BASE_URL, accept_downloads=True).new_page()
    page.goto("/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(Path(PASSWORD_FILE).read_text("utf-8").strip())
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Documents")).to_be_visible()
    return page


@pytest.fixture
def reviewer(browser: Browser) -> Iterator[Page]:
    page = sign_in(browser, REVIEWER)
    yield page
    page.context.close()


def upload(page: Page, name: str, data: bytes) -> None:
    page.goto("/")
    page.get_by_label("Upload documents").set_input_files(
        {"name": name, "mimeType": "application/pdf", "buffer": data}
    )


def open_document(page: Page, name: str) -> None:
    row = page.get_by_role("row").filter(has_text=name)
    expect(row).to_have_count(1, timeout=30_000)
    row.get_by_role("link").first.click()
    expect(page.locator(".crumbs")).to_be_visible()


def wait_for_status(page: Page, label: str) -> None:
    """Reload the document page until its status badge shows ``label``."""
    badge = page.locator("h1 .badge")
    deadline = time.monotonic() + PROCESSING_S
    while time.monotonic() < deadline:
        if badge.count() and badge.inner_text().strip() == label:
            return
        page.wait_for_timeout(2000)
        page.reload()
        badge.first.wait_for(timeout=30_000)
    raise AssertionError(f"status is {badge.inner_text()!r}, expected {label!r}")


def deliveries(page: Page) -> dict[str, str]:
    panel = page.locator("section.panel").filter(has=page.get_by_role("heading", name="Deliveries"))
    rows = panel.locator("tbody tr")
    return {
        rows.nth(i).locator("td").nth(0).inner_text(): rows.nth(i).locator("td").nth(1).inner_text()
        for i in range(rows.count())
    }


def test_a_clean_invoice_is_accepted_delivered_and_exported(reviewer: Page, run_id: str) -> None:
    number = f"INV-E2E-{run_id}-1"
    name = f"e2e-{run_id}-clean.pdf"
    upload(reviewer, name, make_pdf(invoice_lines(number)))
    open_document(reviewer, name)
    wait_for_status(reviewer, "Exported")
    expect(reviewer.get_by_label("Invoice number")).to_have_value(number)
    expect(reviewer.get_by_role("heading", name="Why a person should look")).to_have_count(0)
    assert deliveries(reviewer) == {"ERP": "Delivered", "Webhook": "Delivered"}

    # Selecting a field shows where it is on the page.
    reviewer.locator("label[for='f-total']").click()
    expect(reviewer.get_by_role("img", name="Page 1")).to_be_visible()
    expect(reviewer.locator(".highlight")).to_be_visible()

    reviewer.get_by_role("link", name="Exports").click()
    with reviewer.expect_download() as download:
        reviewer.get_by_role("button", name="Documents (CSV)").click()
    text = Path(download.value.path()).read_text("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert number in {row.get("invoice_number") for row in rows}


def test_a_reviewer_corrects_an_invoice_and_approves_it(reviewer: Page, run_id: str) -> None:
    name = f"e2e-{run_id}-iban.pdf"
    changed = iban("GB", "ZLIB64027522239580")
    upload(reviewer, name, make_pdf(invoice_lines(f"INV-E2E-{run_id}-2", account=changed)))
    open_document(reviewer, name)
    wait_for_status(reviewer, "Needs review")
    expect(reviewer.get_by_text("Iban differs from master").first).to_be_visible()

    field = reviewer.get_by_label("Vendor iban")
    expect(field).to_have_value(changed)
    field.fill(VENDOR_IBAN)
    reviewer.get_by_label("Note").fill("IBAN checked with the vendor by phone")
    reviewer.get_by_role("button", name="Approve").click()
    expect(reviewer.get_by_text("Approved with your corrections.")).to_be_visible()

    wait_for_status(reviewer, "Exported")
    assert deliveries(reviewer)["ERP"] == "Delivered"
    corrections = reviewer.locator("section.panel").filter(
        has=reviewer.get_by_role("heading", name="Corrections")
    )
    expect(corrections).to_contain_text(VENDOR_IBAN)


def test_a_reviewer_rejects_an_invoice_from_an_unknown_vendor(reviewer: Page, run_id: str) -> None:
    name = f"e2e-{run_id}-unknown.pdf"
    vendor = ["Quillmoor Stationers Ltd", "9 Canal Street", "Leeds LS1 4AB"]
    upload(reviewer, name, make_pdf(invoice_lines(f"Q-{run_id}", vendor=vendor, vat=None)))
    open_document(reviewer, name)
    wait_for_status(reviewer, "Needs review")
    expect(reviewer.get_by_text("Unknown vendor").first).to_be_visible()

    reviewer.get_by_role("button", name="Reject").click()
    expect(reviewer.get_by_role("alert")).to_have_text("Say why the document is rejected.")
    reviewer.get_by_label("Note").fill("not a supplier of ours")
    reviewer.get_by_role("button", name="Reject").click()
    expect(reviewer.get_by_text("Rejected.")).to_be_visible()
    wait_for_status(reviewer, "Rejected")
    expect(reviewer.get_by_role("button", name="Approve")).to_have_count(0)


def test_the_same_file_twice_is_reported_as_a_duplicate(reviewer: Page, run_id: str) -> None:
    data = make_pdf(invoice_lines(f"INV-E2E-{run_id}-3"))
    upload(reviewer, f"e2e-{run_id}-first.pdf", data)
    expect(reviewer.get_by_role("row").filter(has_text=f"e2e-{run_id}-first.pdf")).to_have_count(1)
    upload(reviewer, f"e2e-{run_id}-again.pdf", data)
    expect(reviewer.get_by_text("already uploaded as")).to_be_visible()


def test_viewers_can_read_but_not_upload_or_decide(browser: Browser, run_id: str) -> None:
    page = sign_in(browser, VIEWER)
    try:
        expect(page.get_by_label("Upload documents")).to_have_count(0)
        open_document(page, f"e2e-{run_id}-clean.pdf")
        expect(page.get_by_label("Invoice number")).to_have_attribute("readonly", "")
        expect(page.get_by_role("button", name="Approve")).to_have_count(0)
    finally:
        page.context.close()
