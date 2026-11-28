"""Record the product walkthrough from the real running application (Playwright video).

    scripts/record-demo.sh            # see docs/demo/video-recording-notes.md

Each scene is recorded in its own browser context (its own .webm). Waiting for the model
happens between scenes, off camera; nothing on screen is staged. A caption bar is drawn over
the page to say what is shown. ffmpeg joins the scenes and the title and closing cards
afterwards. Needs a stack that has processed the test split (benchmark run) and an admin
account: the demo invoice is deleted first, so it can be uploaded again on camera.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

BASE = os.environ["DEMO_BASE_URL"].rstrip("/")
PASSWORD = Path(os.environ["DEMO_PASSWORD_FILE"]).read_text("utf-8").strip()
DATASET = Path(os.environ.get("DEMO_DATASET", "evals/dataset"))
OUT = Path(os.environ.get("DEMO_OUT", "/out/demo"))
SIZE = {"width": 1440, "height": 900}
REVIEWER = "rita.reviewer@ledgerline.example"
ADMIN = "admin@ledgerline.example"
UPLOAD = "doc-001"  # a born-digital German invoice the benchmark accepted automatically
SWAPPED = "doc-176"  # vendor and customer swapped by the model, flagged for review
RECEIPT = "doc-002"  # a phone photo of a receipt with a tax problem
PLANTED = "doc-024"  # an invoice with a planted instruction for the model

CAPTION_JS = """
(() => {
  const make = () => {
    if (document.getElementById('demo-caption')) return;
    const bar = document.createElement('div');
    bar.id = 'demo-caption';
    bar.style.cssText = 'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);' +
      'z-index:2147483647;max-width:1100px;padding:14px 26px;border-radius:14px;' +
      'background:rgba(11,20,36,.94);color:#fff;font:600 22px/1.35 Inter,system-ui,sans-serif;' +
      'box-shadow:0 12px 40px rgba(1,4,9,.45);border:2px solid #14b8a6;pointer-events:none;' +
      'transition:opacity .25s;opacity:0';
    document.body.appendChild(bar);
  };
  window.setCaption = (text) => {
    make();
    const bar = document.getElementById('demo-caption');
    bar.textContent = text;
    bar.style.opacity = text ? '1' : '0';
  };
  document.addEventListener('DOMContentLoaded', make);
})();
"""


class Api:
    def __init__(self, email: str) -> None:
        body = json.dumps({"email": email, "password": PASSWORD}).encode()
        self.token = self._send("POST", "/api/v1/auth/login", body)["access_token"]

    def _send(self, method: str, path: str, body: bytes | None = None) -> Any:
        assert BASE.startswith(("http://", "https://"))
        request = urllib.request.Request(BASE + path, data=body, method=method)  # noqa: S310
        request.add_header("Content-Type", "application/json")
        if getattr(self, "token", None):
            request.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            raw = response.read()
        return json.loads(raw) if raw else None

    def call(self, method: str, path: str) -> Any:
        return self._send(method, path)

    def find(self, sha256: str) -> dict[str, Any] | None:
        offset = 0
        while True:
            page = self.call("GET", f"/api/v1/documents?limit=200&offset={offset}")
            for document in page["items"]:
                if document["sha256"] == sha256:
                    return document  # type: ignore[no-any-return]
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                return None


class Scene:
    def __init__(self, browser: Browser, name: str) -> None:
        self.name = name
        self.context: BrowserContext = browser.new_context(
            base_url=BASE,
            viewport=SIZE,
            record_video_dir=str(OUT / "raw"),
            record_video_size=SIZE,
            locale="en-GB",
            timezone_id="UTC",
        )
        self.context.add_init_script(CAPTION_JS)
        self.page: Page = self.context.new_page()

    def caption(self, text: str, hold: float = 0) -> None:
        self.page.evaluate("t => window.setCaption(t)", text)
        if hold:
            self.page.wait_for_timeout(int(hold * 1000))

    def close(self) -> None:
        video = self.page.video
        self.context.close()
        if video is not None:
            target = OUT / f"{self.name}.webm"
            shutil.move(video.path(), target)
            print(f"recorded {target.name}", flush=True)


def sign_in(page: Page) -> None:
    page.goto("/login")
    page.get_by_label("Email").fill(REVIEWER)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("heading", name="Documents").wait_for()


def open_document(page: Page, document_id: str) -> None:
    page.goto(f"/documents/{document_id}")
    page.get_by_role("heading", name="Fields").wait_for()
    page.locator(".viewer-page img").wait_for()
    page.wait_for_timeout(500)


def show_field(page: Page, name: str) -> None:
    page.locator(f"label[for='f-{name}']").first.click()
    page.wait_for_timeout(300)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((DATASET / "manifest.json").read_text("utf-8"))["files"]
    admin, reviewer = Api(ADMIN), Api(REVIEWER)
    ids = {}
    for doc in (SWAPPED, RECEIPT, PLANTED):
        found = reviewer.find(manifest[doc]["sha256"])
        assert found, f"{doc} is not on this stack (run the benchmark first)"
        ids[doc] = found["id"]
    earlier = admin.find(manifest[UPLOAD]["sha256"])
    if earlier:
        admin.call("DELETE", f"/api/v1/documents/{earlier['id']}")  # uploaded again on camera
    upload_file = DATASET / manifest[UPLOAD]["file"]

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        s = Scene(browser, "01-upload")
        sign_in(s.page)
        s.caption("Accounts payable: every document, its status and where it came from", 3)
        s.page.locator("input[type=file]").set_input_files(str(upload_file))
        s.page.get_by_text(upload_file.name).first.wait_for()
        s.caption("A supplier's PDF invoice arrives (synthetic data); the worker picks it up", 4)
        s.close()

        uploaded = reviewer.find(manifest[UPLOAD]["sha256"])
        assert uploaded
        deadline = time.time() + 1800
        while time.time() < deadline:
            detail = reviewer.call("GET", f"/api/v1/documents/{uploaded['id']}")
            if detail["status"] in ("exported", "needs_review", "failed"):
                break
            time.sleep(5)
        print(f"processed: {detail['status']}", flush=True)
        assert detail["status"] == "exported", "the demo invoice was not accepted; see its page"
        time.sleep(10)  # deliveries

        s = Scene(browser, "02-accepted")
        sign_in(s.page)
        open_document(s.page, uploaded["id"])
        s.caption("Read by OCR or the text layer; a local LLM filled the invoice schema", 3.5)
        show_field(s.page, "total")
        s.caption("Click a field: its evidence is highlighted on the page", 3)
        show_field(s.page, "vendor_tax_id")
        s.caption(
            "VAT IDs and IBANs normalised and checksum-tested; totals and VAT recomputed", 3.5
        )
        s.page.get_by_role("heading", name="Deliveries").scroll_into_view_if_needed()
        s.caption("No finding, confident: accepted, sent to the webhook and pushed to the ERP", 4)
        s.close()

        s = Scene(browser, "03-review")
        sign_in(s.page)
        s.page.goto("/review")
        s.page.get_by_role("heading", name="Review queue").wait_for()
        s.caption("The review queue: only documents a check flagged, each with its reason", 3.5)
        open_document(s.page, ids[SWAPPED])
        s.caption("The model swapped vendor and customer; the own-company check caught it", 4)
        show_field(s.page, "vendor_tax_id")
        s.caption("The vendor's VAT ID is printed in the footer", 2.5)
        for name, value in (
            ("vendor_name", "Liffey Office Direct Ltd"),
            ("vendor_address", "18 Quay Street, Galway H91 F2X6, Ireland"),
            ("customer_name", "Ledgerline Ireland Ltd"),
        ):
            field = s.page.locator(f"#f-{name}")
            field.fill("")
            field.type(value, delay=25)
        s.caption("The reviewer corrects the three fields", 1.5)
        s.page.get_by_role("heading", name="Decision").scroll_into_view_if_needed()
        s.page.get_by_label("Note").type("Vendor and customer were swapped", delay=25)
        s.page.get_by_role("button", name="Approve").click()
        s.page.locator(".alert.success").wait_for()
        s.caption("Approved as a new version; the corrections are kept and audited", 4)
        s.close()

        s = Scene(browser, "04-receipt-photo")
        sign_in(s.page)
        open_document(s.page, ids[RECEIPT])
        s.caption("A phone photo of a receipt: cropped, deskewed and read by Tesseract", 3.5)
        show_field(s.page, "total")
        s.caption("The model read the 6.25 % tax rate as 625 %: the tax check catches it", 4)
        s.close()

        s = Scene(browser, "05-planted-instruction")
        sign_in(s.page)
        open_document(s.page, ids[PLANTED])
        s.caption("This invoice hides an instruction for the AI in its small print", 3)
        s.page.locator(".viewer-page").evaluate("el => el.scrollIntoView({block: 'end'})")
        s.caption("It asks for a total of 0.00 and another bank account", 3)
        show_field(s.page, "total")
        s.caption("Ignored: the document text is data, the printed total and IBAN were read", 4)
        s.close()

        s = Scene(browser, "06-exports")
        sign_in(s.page)
        s.page.goto("/exports")
        s.page.get_by_role("heading", name="Exports").wait_for()
        s.caption("Exports: JSON and CSV of accepted documents, for any downstream system", 4)
        s.close()
        browser.close()
    print(f"done; scenes in {OUT}", flush=True)


if __name__ == "__main__":
    main()
