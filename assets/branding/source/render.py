"""Render the branding images from the HTML templates with headless Chromium.

    python assets/branding/source/render.py \
        --summary docs/evaluation/test/run2/summary.json --fonts-dir /path/to/fonts

Numbers on the images are read from a benchmark summary, never typed by hand. Fonts (Inter,
JetBrains Mono; both SIL OFL 1.1) are not committed: pass a directory containing
inter-latin-wght-normal.woff2, jetbrains-mono-latin-400-normal.woff2 and
jetbrains-mono-latin-700-normal.woff2 (from the @fontsource npm packages). Screenshots are read
from assets/screenshots. Runs in the evals image, which has Playwright and Chromium.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
IMAGES = {
    "10-document-invoice-extraction-cover.png": ("cover.html", 1600, 1200),
    "github-social-preview.png": ("social.html", 1280, 640),
    "upwork-catalog-hero.png": ("catalog-hero.html", 1600, 1200),
    "upwork-catalog-features.png": ("catalog-features.html", 1600, 1200),
    "upwork-catalog-architecture.png": ("architecture.html", 1600, 1200),
    "invoice-extraction-architecture.png": ("architecture.html", 1600, 1200),
    "../demo/cards/title.png": ("video-title.html", 1440, 900),
    "../demo/cards/end.png": ("video-end.html", 1440, 900),
}


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _of(part: dict[str, Any], key: str = "correct") -> str:
    return f"{part[key]}/{part['total']}"


def values(summary: dict[str, Any]) -> dict[str, str]:
    routing = summary["routing"]
    false_accepts = routing["false_accepts"]
    fit = summary["runs"]["schema_fit"]
    answered = fit["first_try"] + fit["after_retry"] + fit["after_repair"]
    return {
        "documents": str(summary["documents"]),
        "fields_rate": _pct(summary["fields"]["rate"]),
        "fields": _of(summary["fields"]),
        "all_critical": _of(summary["documents_all_critical_correct"]),
        "must_review": _of(routing["must_review_sent_to_review"]),
        "false_accepts": f"{false_accepts['count']}/{routing['auto_accepted']}",
        "rules": _of(routing["rule_detection"]),
        "duplicates": _of(routing["rule_detection_by_code"]["duplicate_invoice"]),
        "injections": _of(summary["robustness"]["passed"]),
        "line_f1": f"{summary['line_items']['f1']:.2f}",
        "schema_first_try": f"{fit['first_try']}/{answered + sum(fit['failed'].values())}",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary", required=True)
    parser.add_argument("--fonts-dir", required=True)
    args = parser.parse_args()

    data = values(json.loads(Path(args.summary).read_text(encoding="utf-8")))
    fonts = HERE / "fonts"
    shutil.rmtree(fonts, ignore_errors=True)
    shutil.copytree(args.fonts_dir, fonts)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            for name, (template, width, height) in IMAGES.items():
                html = (HERE / template).read_text(encoding="utf-8")
                for key, value in {**data, "width": str(width), "height": str(height)}.items():
                    html = html.replace("{{" + key + "}}", value)
                assert "{{" not in html, f"unfilled placeholder in {template}"
                page_file = HERE / f".render-{template}"
                page_file.write_text(html, encoding="utf-8")
                page = browser.new_page(viewport={"width": width, "height": height})
                page.goto(page_file.as_uri())
                page.wait_for_load_state("networkidle")
                page.evaluate("document.fonts.ready")
                (OUT / name).parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(OUT / name))
                page.close()
                page_file.unlink()
                print(f"rendered {name} ({width}x{height})")
            browser.close()
    finally:
        shutil.rmtree(fonts, ignore_errors=True)


if __name__ == "__main__":
    main()
