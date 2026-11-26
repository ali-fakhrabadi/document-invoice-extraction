"""HTML for every document type. Chromium prints these to PDF (see ``render.py``).

Ten invoice layouts share small building blocks; values are formatted the way the document's
locale prints them (dates, amounts, rates), while the labels keep the normalised ground truth.
"""

from __future__ import annotations

import html
from datetime import date
from decimal import Decimal
from typing import Any

from datasetgen.locales import LOCALES, Locale

INCIDENT_LABELS = {
    "water_damage": "Water damage",
    "theft": "Theft / burglary",
    "accidental_damage": "Accidental damage",
    "storm": "Storm",
    "fire": "Fire / smoke",
}


def e(value: Any) -> str:
    return html.escape(str(value), quote=True)


class View:
    """Formatting helpers bound to one document."""

    def __init__(self, doc: dict[str, Any]):
        self.doc = doc
        self.loc: Locale = LOCALES[doc["locale"]]
        self.style = doc.get("style", {})
        self.f = doc["fields"]
        self.t = self.loc.labels

    def money(self, value: str | None, symbol: bool = True) -> str:
        return "" if value is None else self.loc.money(Decimal(value), symbol=symbol)

    def num(self, value: str) -> str:
        return self.loc.number(Decimal(value))

    def rate(self, value: str) -> str:
        return self.loc.percent(Decimal(value))

    def date(self, iso: str | None) -> str:
        if not iso:
            return ""
        return self.loc.date(date.fromisoformat(iso), self.style.get("date_style", "numeric"))

    def tax_id(self, value: str | None) -> str:
        if not value:
            return ""
        if (
            value.startswith("GB")
            and len(value) == 11
            and self.style.get("template")
            in (
                "classic",
                "corporate",
                "two_column",
            )
        ):
            return f"GB {value[2:5]} {value[5:9]} {value[9:]}"
        return value

    def iban(self, value: str | None) -> str:
        if not value:
            return ""
        return " ".join(value[i : i + 4] for i in range(0, len(value), 4))


def css(view: View, extra: str = "") -> str:
    font = view.style.get("font", "Liberation Sans")
    accent = view.style.get("accent", "#1f4e79")
    return f"""
    <style>
      * {{ box-sizing: border-box; }}
      html, body {{ margin: 0; padding: 0; }}
      body {{ font-family: '{font}', sans-serif; font-size: 10pt; color: #1b1b1b; line-height: 1.35; }}
      h1 {{ font-size: 20pt; margin: 0 0 4mm; letter-spacing: .5px; }}
      table {{ border-collapse: collapse; width: 100%; }}
      th {{ text-align: left; font-weight: bold; }}
      td.r, th.r {{ text-align: right; white-space: nowrap; }}
      .muted {{ color: #555; }}
      .small {{ font-size: 8.5pt; }}
      .accent {{ color: {accent}; }}
      .totals {{ width: 46%; margin-left: auto; margin-top: 4mm; }}
      .totals td {{ padding: 1.2mm 2mm; }}
      .totals tr.grand td {{ font-weight: bold; font-size: 11.5pt; border-top: 1.5px solid #222; }}
      .notes {{ margin-top: 6mm; font-size: 8.5pt; color: #444; max-width: 150mm; }}
      thead {{ display: table-header-group; }}
      tr {{ page-break-inside: avoid; }}
      {extra}
    </style>"""


def logo(view: View, name: str) -> str:
    accent = view.style.get("accent", "#1f4e79")
    initials = "".join(w[0] for w in name.split()[:2] if w[0].isalpha()).upper()
    return (
        f'<svg width="46" height="46" viewBox="0 0 46 46"><rect x="1" y="1" width="44" '
        f'height="44" rx="9" fill="{accent}"/><text x="23" y="30" font-size="18" '
        f'text-anchor="middle" fill="#fff" font-family="Liberation Sans" font-weight="bold">'
        f"{e(initials)}</text></svg>"
    )


def vendor_block(view: View, *, name_size: str = "13pt") -> str:
    v = view.doc["vendor"]
    f = view.f
    parts = [f'<div style="font-weight:bold;font-size:{name_size}">{e(f["vendor_name"])}</div>']
    parts += [f"<div>{e(line)}</div>" for line in v["address"]]
    if f.get("vendor_tax_id"):
        label = "EIN" if view.doc["locale"] == "en-US" else view.t["vat_id"]
        parts.append(f"<div>{e(label)}: {e(view.tax_id(f['vendor_tax_id']))}</div>")
    if v.get("email"):
        parts.append(f'<div class="muted">{e(v["email"])}</div>')
    if v.get("phone"):
        parts.append(f'<div class="muted">{e(v["phone"])}</div>')
    return "".join(parts)


def customer_block(view: View) -> str:
    b = view.doc["buyer"]
    f = view.f
    parts = [f'<div class="muted small">{e(view.t["customer"])}</div>']
    parts.append(f'<div style="font-weight:bold">{e(f["customer_name"])}</div>')
    parts += [f"<div>{e(line)}</div>" for line in b["address"]]
    if f.get("customer_tax_id"):
        parts.append(f"<div>{e(view.t['vat_id'])}: {e(f['customer_tax_id'])}</div>")
    return "".join(parts)


def title(view: View) -> str:
    if view.doc["doc_type"] == "credit_note":
        return view.t["credit_note"]
    if view.doc["locale"] in ("en-GB", "en-IE") and view.style.get("template") == "corporate":
        return view.t["tax_invoice"]
    return view.t["invoice"]


def meta_rows(view: View) -> list[tuple[str, str]]:
    f = view.f
    t = view.t
    credit = view.doc["doc_type"] == "credit_note"
    rows = [
        (t["credit_no"] if credit else t["invoice_no"], f["invoice_number"]),
        (t["invoice_date"], view.date(f["invoice_date"])),
    ]
    if f.get("due_date"):
        rows.append((t["due_date"], view.date(f["due_date"])))
    if f.get("po_number"):
        rows.append((t["po"], f["po_number"]))
    if credit and f.get("original_invoice_number"):
        rows.append((t["refers_to"], f["original_invoice_number"]))
    return rows


def meta_table(view: View, cls: str = "") -> str:
    rows = "".join(
        f'<tr><td class="muted" style="padding:.6mm 4mm .6mm 0">{e(k)}</td>'
        f'<td style="padding:.6mm 0;font-weight:bold">{e(v)}</td></tr>'
        for k, v in meta_rows(view)
    )
    return f'<table class="{cls}" style="width:auto">{rows}</table>'


def lines_table(
    view: View,
    *,
    sku: bool = False,
    zebra: bool = False,
    borders: bool = True,
    head_bg: str | None = None,
    show_rate: bool | None = None,
) -> str:
    t = view.t
    us = view.doc["locale"] == "en-US"
    show_rate = (not us) if show_rate is None else show_rate
    cell = "border:1px solid #999;" if borders else "border-bottom:1px solid #ddd;"
    head_style = f"background:{head_bg};color:#fff;" if head_bg else "background:#eee;"
    head = "".join(
        [
            f'<th style="{cell}{head_style}padding:1.5mm">Code</th>' if sku else "",
            f'<th style="{cell}{head_style}padding:1.5mm">{e(t["description"])}</th>',
            f'<th class="r" style="{cell}{head_style}padding:1.5mm">{e(t["qty"])}</th>',
            f'<th style="{cell}{head_style}padding:1.5mm">Unit</th>' if sku else "",
            f'<th class="r" style="{cell}{head_style}padding:1.5mm">{e(t["unit_price"])}</th>',
            f'<th class="r" style="{cell}{head_style}padding:1.5mm">{e(view.loc.tax_label)}</th>'
            if show_rate
            else "",
            f'<th class="r" style="{cell}{head_style}padding:1.5mm">{e(t["amount"])}</th>',
        ]
    )
    body = []
    for i, li in enumerate(view.doc["line_items"]):
        bg = "background:#f4f6f8;" if zebra and i % 2 else ""
        rate_cell = (
            f'<td class="r" style="{cell}{bg}padding:1.3mm">{e(view.rate(li["tax_rate"]))}</td>'
            if show_rate
            else ""
        )
        body.append(
            "<tr>"
            + (f'<td style="{cell}{bg}padding:1.3mm">{e(li["sku"])}</td>' if sku else "")
            + f'<td style="{cell}{bg}padding:1.3mm">{e(li["description"])}</td>'
            + f'<td class="r" style="{cell}{bg}padding:1.3mm">{e(view.num(li["quantity"]))}</td>'
            + (f'<td style="{cell}{bg}padding:1.3mm">{e(li.get("unit", ""))}</td>' if sku else "")
            + f'<td class="r" style="{cell}{bg}padding:1.3mm">{e(view.money(li["unit_price"]))}</td>'
            + rate_cell
            + f'<td class="r" style="{cell}{bg}padding:1.3mm">{e(view.money(li["amount"]))}</td>'
            + "</tr>"
        )
    return f'<table style="margin-top:5mm"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def tax_label(view: View, rate: str, base: str | None = None) -> str:
    label = f"{view.loc.tax_label} {view.rate(rate)}"
    if base is not None and view.style.get("template") in (
        "classic",
        "din_window",
        "sku_table",
        "boxed_grid",
        "corporate",
    ):
        on = "auf" if view.doc["locale"] == "de-DE" else "on"
        label += f" {on} {view.money(base)}"
    return label


def totals_table(view: View, boxed: bool = False) -> str:
    f = view.f
    t = view.t
    rows = [
        f'<tr><td>{e(t["subtotal"])}</td><td class="r">{e(view.money(f["subtotal"]))}</td></tr>'
    ]
    for tax in view.doc["tax_lines"]:
        rows.append(
            f"<tr><td>{e(tax_label(view, tax['rate'], tax['base']))}</td>"
            f'<td class="r">{e(view.money(tax["amount"]))}</td></tr>'
        )
    if not view.doc["tax_lines"]:
        rows.append(
            f'<tr><td>{e(view.loc.tax_label)}</td><td class="r">{e(view.money("0.00"))}</td></tr>'
        )
    if len(view.doc["tax_lines"]) > 1:
        label = "Summe MwSt." if view.doc["locale"] == "de-DE" else f"Total {view.loc.tax_label}"
        rows.append(
            f'<tr><td>{e(label)}</td><td class="r">{e(view.money(f["tax_total"]))}</td></tr>'
        )
    grand = t["total_due"] if view.doc["doc_type"] == "invoice" else t["total"]
    rows.append(
        f'<tr class="grand"><td>{e(grand)} ({e(f["currency"])})</td>'
        f'<td class="r">{e(view.money(f["total"]))}</td></tr>'
    )
    border = "border:1.5px solid #333;" if boxed else ""
    return f'<table class="totals" style="{border}">{"".join(rows)}</table>'


def bank_block(view: View) -> str:
    f = view.f
    v = view.doc["vendor"]
    parts = []
    if f.get("vendor_iban"):
        parts.append(f"{e(view.t['iban'])}: {e(view.iban(f['vendor_iban']))}")
    if view.doc["doc_type"] == "invoice":
        terms = view.t["net_days"].format(days=v["payment_terms_days"])
        parts.append(f"{e(view.t['terms'])}: {e(terms)}")
    if not parts:
        return ""
    return f'<div class="small" style="margin-top:5mm"><b>{e(view.t["bank"])}</b><br>{"<br>".join(parts)}</div>'


def notes(view: View) -> str:
    text = view.doc.get("notes") or ""
    return f'<div class="notes">{e(text)}</div>' if text else ""


def page(view: View, body: str, extra_css: str = "") -> str:
    return (
        f'<!doctype html><html lang="{e(view.doc["locale"])}"><head><meta charset="utf-8">'
        f"{css(view, extra_css)}</head><body>{body}</body></html>"
    )


# --- invoice layouts --------------------------------------------------------------------------
def inv_classic(view: View) -> str:
    body = f"""
    <table><tr>
      <td style="vertical-align:top;width:55%">{vendor_block(view)}</td>
      <td style="vertical-align:top;text-align:right">
        <h1 class="accent">{e(title(view))}</h1>{meta_table(view, "meta")}</td>
    </tr></table>
    <div style="margin-top:8mm;padding:3mm;border:1px solid #bbb;width:85mm">{customer_block(view)}</div>
    {lines_table(view)}
    {totals_table(view)}
    {bank_block(view)}{notes(view)}"""
    return page(view, body, ".meta { margin-left: auto; }")


def inv_modern_band(view: View) -> str:
    accent = view.style["accent"]
    v = view.doc["vendor"]
    body = f"""
    <div style="background:{accent};color:#fff;padding:6mm 7mm;margin:-2mm -2mm 6mm">
      <div style="font-size:16pt;font-weight:bold">{e(view.f["vendor_name"])}</div>
      <div style="font-size:9pt">{e(" · ".join(v["address"]))}</div>
      <div style="font-size:22pt;margin-top:3mm;letter-spacing:2px">{e(title(view).upper())}</div>
    </div>
    <table><tr>
      <td style="vertical-align:top;width:50%">{customer_block(view)}</td>
      <td style="vertical-align:top">{meta_table(view)}</td>
    </tr></table>
    {lines_table(view, zebra=True, borders=False, head_bg=accent)}
    {totals_table(view)}
    <div class="small" style="margin-top:4mm">
      {e(view.t["vat_id"] + ": " + view.tax_id(view.f["vendor_tax_id"])) if view.f.get("vendor_tax_id") else ""}
      {("<br>" + e(v["email"])) if v.get("email") else ""}</div>
    {bank_block(view)}{notes(view)}"""
    return page(view, body)


def inv_din_window(view: View) -> str:
    v = view.doc["vendor"]
    b = view.doc["buyer"]
    f = view.f
    sender = f"{f['vendor_name']} · {' · '.join(v['address'][:2])}"
    info = "".join(
        f"<tr><td class='muted' style='padding-right:4mm'>{e(k)}</td><td>{e(val)}</td></tr>"
        for k, val in meta_rows(view)
    )
    customer_vat = (
        f"<div>{e(view.t['vat_id'])}: {e(f['customer_tax_id'])}</div>"
        if f.get("customer_tax_id")
        else ""
    )
    footer_cols = [
        "<br>".join(e(x) for x in [f["vendor_name"], *v["address"]]),
        (
            f"{e(view.t['bank'])}<br>{e(view.t['iban'])}: {e(view.iban(f['vendor_iban']))}"
            if f.get("vendor_iban")
            else ""
        ),
        (
            f"{e(view.t['vat_id'])}: {e(view.tax_id(f['vendor_tax_id']))}"
            if f.get("vendor_tax_id")
            else ""
        )
        + (f"<br>{e(v['email'])}" if v.get("email") else ""),
    ]
    terms = ""
    if view.doc["doc_type"] == "invoice":
        terms = f"<div style='margin-top:4mm'>{e(view.t['terms'])}: {e(view.t['net_days'].format(days=v['payment_terms_days']))}</div>"
    body = f"""
    <div style="text-align:right">{logo(view, f["vendor_name"])}</div>
    <div style="height:40mm;position:relative">
      <div style="position:absolute;top:2mm;left:0;width:85mm">
        <div style="font-size:7pt;border-bottom:1px solid #999;margin-bottom:2mm">{e(sender)}</div>
        <div style="font-weight:bold">{e(f["customer_name"])}</div>
        {"".join(f"<div>{e(x)}</div>" for x in b["address"])}{customer_vat}
      </div>
      <div style="position:absolute;top:2mm;right:0"><table style="width:auto">{info}</table></div>
    </div>
    <h1 style="font-size:15pt;margin-top:6mm">{e(title(view))} {e(f["invoice_number"])}</h1>
    {lines_table(view, borders=False)}
    {totals_table(view)}{terms}{notes(view)}
    <table class="small muted" style="margin-top:12mm;border-top:1px solid #999"><tr>
      {"".join(f'<td style="vertical-align:top;padding-top:2mm;width:33%">{c}</td>' for c in footer_cols)}
    </tr></table>"""
    return page(view, body)


def inv_minimal_mono(view: View) -> str:
    f = view.f
    t = view.t
    sep = "-" * 78
    lines = [f["vendor_name"], *view.doc["vendor"]["address"]]
    if f.get("vendor_tax_id"):
        lines.append(f"{t['vat_id']} {view.tax_id(f['vendor_tax_id'])}")
    lines += ["", f"{title(view).upper()}", sep]
    for k, v in meta_rows(view):
        lines.append(f"{k + ':':<22}{v}")
    lines += ["", f"{t['customer']}:", f["customer_name"], *view.doc["buyer"]["address"]]
    if f.get("customer_tax_id"):
        lines.append(f"{t['vat_id']} {f['customer_tax_id']}")
    lines += [
        "",
        sep,
        f"{t['description'][:34]:<34}{t['qty']:>8}{t['unit_price']:>14}{t['amount']:>14}",
        sep,
    ]
    for li in view.doc["line_items"]:
        # Long descriptions wrap; the figures go on the description's last line.
        parts = [li["description"][i : i + 34] for i in range(0, len(li["description"]), 34)]
        lines += parts[:-1]
        lines.append(
            f"{parts[-1]:<34}{view.num(li['quantity']):>8}"
            f"{view.money(li['unit_price'], False):>14}{view.money(li['amount'], False):>14}"
        )
    lines.append(sep)
    lines.append(f"{t['subtotal']:<56}{view.money(f['subtotal'], False):>14}")
    for tax in view.doc["tax_lines"]:
        lines.append(f"{tax_label(view, tax['rate']):<56}{view.money(tax['amount'], False):>14}")
    lines.append(f"{t['total'] + ' ' + f['currency']:<56}{view.money(f['total'], False):>14}")
    lines.append(sep)
    if f.get("vendor_iban"):
        lines.append(f"{t['iban']}: {view.iban(f['vendor_iban'])}")
    text = "\n".join(lines)
    body = f'<pre style="font-family:inherit;font-size:9.5pt;margin:0">{e(text)}</pre>{notes(view)}'
    return page(view, body)


def inv_two_column(view: View) -> str:
    body = f"""
    <h1 class="accent" style="text-align:center">{e(title(view))}</h1>
    <table style="margin-top:4mm"><tr>
      <td style="vertical-align:top;width:50%;border:1px solid #aaa;padding:3mm">{vendor_block(view, name_size="11pt")}</td>
      <td style="vertical-align:top;border:1px solid #aaa;padding:3mm">{customer_block(view)}</td>
    </tr></table>
    <div style="margin-top:4mm">{" &nbsp;|&nbsp; ".join(f"<span class='muted'>{e(k)}:</span> <b>{e(v)}</b>" for k, v in meta_rows(view))}</div>
    {lines_table(view)}
    {totals_table(view)}{bank_block(view)}{notes(view)}"""
    return page(view, body)


def inv_sku_table(view: View) -> str:
    body = f"""
    <table><tr>
      <td style="vertical-align:top;width:12mm">{logo(view, view.f["vendor_name"])}</td>
      <td style="vertical-align:top;padding-left:3mm">{vendor_block(view, name_size="12pt")}</td>
      <td style="vertical-align:top;text-align:right"><h1>{e(title(view))}</h1>{meta_table(view, "meta")}</td>
    </tr></table>
    <div style="margin-top:6mm">{customer_block(view)}</div>
    {lines_table(view, sku=True, show_rate=view.doc["locale"] != "en-US")}
    {totals_table(view)}{bank_block(view)}{notes(view)}"""
    return page(view, body, ".meta { margin-left: auto; }")


def inv_freeform(view: View) -> str:
    f = view.f
    t = view.t
    items = []
    for li in view.doc["line_items"]:
        rate = (
            ""
            if view.doc["locale"] == "en-US"
            else f" ({e(view.loc.tax_label)} {e(view.rate(li['tax_rate']))})"
        )
        items.append(
            f"<p style='margin:1.5mm 0'>{e(view.num(li['quantity']))} × {e(li['description'])} "
            f"@ {e(view.money(li['unit_price']))} = <b>{e(view.money(li['amount']))}</b>{rate}</p>"
        )
    taxes = "".join(
        f"<p style='margin:1mm 0'>{e(tax_label(view, x['rate'], x['base']))}: {e(view.money(x['amount']))}</p>"
        for x in view.doc["tax_lines"]
    )
    body = f"""
    {vendor_block(view)}
    <h1 style="margin-top:8mm">{e(title(view))} {e(f["invoice_number"])}</h1>
    <div>{" · ".join(f"{e(k)}: {e(v)}" for k, v in meta_rows(view)[1:])}</div>
    <div style="margin-top:5mm">{customer_block(view)}</div>
    <div style="margin-top:6mm">{"".join(items)}</div>
    <div style="margin-top:5mm;border-top:1px solid #999;padding-top:2mm">
      <p style="margin:1mm 0">{e(t["subtotal"])}: {e(view.money(f["subtotal"]))}</p>{taxes}
      <p style="margin:2mm 0;font-size:12pt"><b>{e(t["total"])}: {e(view.money(f["total"]))} {e(f["currency"])}</b></p>
    </div>{bank_block(view)}{notes(view)}"""
    return page(view, body)


def inv_boxed_grid(view: View) -> str:
    boxes = "".join(
        f'<div style="border:1px solid #777;padding:1.5mm 2.5mm"><div class="small muted">{e(k)}</div>'
        f"<div><b>{e(v)}</b></div></div>"
        for k, v in meta_rows(view)
    )
    body = f"""
    <table><tr><td style="vertical-align:top">{vendor_block(view)}</td>
      <td style="vertical-align:top;text-align:right"><h1 class="accent">{e(title(view))}</h1></td></tr></table>
    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:2mm;margin-top:5mm">{boxes}</div>
    <div style="margin-top:5mm;border:1px solid #777;padding:2.5mm;width:90mm">{customer_block(view)}</div>
    {lines_table(view)}
    {totals_table(view, boxed=True)}{bank_block(view)}{notes(view)}"""
    return page(view, body)


def inv_corporate(view: View) -> str:
    accent = view.style["accent"]
    f = view.f
    v = view.doc["vendor"]
    body = f"""
    <table><tr>
      <td style="vertical-align:middle;width:16mm">{logo(view, f["vendor_name"])}</td>
      <td style="vertical-align:middle;padding-left:3mm;font-size:14pt;font-weight:bold">{e(f["vendor_name"])}</td>
      <td style="text-align:right;vertical-align:middle;font-size:24pt;color:{accent}">{e(title(view))}</td>
    </tr></table>
    <div style="border-top:3px solid {accent};margin:3mm 0 5mm"></div>
    <table><tr>
      <td style="vertical-align:top;width:50%">{customer_block(view)}</td>
      <td style="vertical-align:top">{meta_table(view)}</td>
    </tr></table>
    {lines_table(view, borders=False, head_bg=accent)}
    {totals_table(view)}{notes(view)}
    <div class="small muted" style="margin-top:10mm;border-top:1px solid #ccc;padding-top:2mm">
      {e(" · ".join(v["address"]))}
      {("<br>" + e(view.t["vat_id"]) + ": " + e(view.tax_id(f["vendor_tax_id"]))) if f.get("vendor_tax_id") else ""}
      {("<br>" + e(view.t["iban"]) + ": " + e(view.iban(f["vendor_iban"]))) if f.get("vendor_iban") else ""}
    </div>"""
    return page(view, body)


def inv_compact_us(view: View) -> str:
    f = view.f
    b = view.doc["buyer"]
    v = view.doc["vendor"]
    terms = f"Net {v['payment_terms_days']}"
    meta = meta_rows(view) + ([("Terms", terms)] if view.doc["doc_type"] == "invoice" else [])
    body = f"""
    <table><tr>
      <td style="vertical-align:top">{vendor_block(view, name_size="14pt")}</td>
      <td style="vertical-align:top;text-align:right"><h1 style="font-size:26pt;color:#777">{e(title(view).upper())}</h1>
        <table style="width:auto;margin-left:auto">{"".join(f"<tr><td class='muted' style='padding-right:3mm'>{e(k)}</td><td><b>{e(val)}</b></td></tr>" for k, val in meta)}</table></td>
    </tr></table>
    <table style="margin-top:7mm"><tr>
      <td style="vertical-align:top;width:50%"><b>BILL TO</b><br>{e(f["customer_name"])}<br>{"<br>".join(e(x) for x in b["address"])}{("<br>Tax ID: " + e(f["customer_tax_id"])) if f.get("customer_tax_id") else ""}</td>
      <td style="vertical-align:top"><b>SHIP TO</b><br>{e(f["customer_name"])}<br>{"<br>".join(e(x) for x in b["address"][:2])}</td>
    </tr></table>
    {lines_table(view, show_rate=False)}
    {totals_table(view)}{notes(view)}
    <div class="small" style="margin-top:6mm">Make all checks payable to {e(f["vendor_name"])}.</div>"""
    return page(view, body)


INVOICE_LAYOUTS = {
    "classic": inv_classic,
    "modern_band": inv_modern_band,
    "din_window": inv_din_window,
    "minimal_mono": inv_minimal_mono,
    "two_column": inv_two_column,
    "sku_table": inv_sku_table,
    "freeform": inv_freeform,
    "boxed_grid": inv_boxed_grid,
    "corporate": inv_corporate,
    "compact_us": inv_compact_us,
}


# --- other document types ---------------------------------------------------------------------
def receipt(view: View) -> str:
    f = view.f
    de = view.doc["locale"] == "de-DE"
    rows = []
    for li in view.doc["line_items"]:
        qty = Decimal(li["quantity"])
        left = (
            e(li["description"])
            if qty == 1
            else (
                f"{e(view.num(li['quantity']))} x {e(view.money(li['unit_price'], False))}<br>{e(li['description'])}"
            )
        )
        rows.append(
            f'<tr><td>{left}</td><td class="r" style="vertical-align:bottom">{e(view.money(li["amount"], False))}</td></tr>'
        )
    taxes = ""
    if view.doc.get("prices_include_tax"):
        head = ("MwSt", "Netto", "Steuer", "Brutto") if de else ("VAT", "Net", "VAT", "Gross")
        trs = "".join(
            f"<tr><td>{e(view.rate(t['rate']))}</td><td class='r'>{e(view.money(t['base'], False))}</td>"
            f"<td class='r'>{e(view.money(t['amount'], False))}</td>"
            f"<td class='r'>{e(view.money(str(Decimal(t['base']) + Decimal(t['amount'])), False))}</td></tr>"
            for t in view.doc["tax_lines"]
        )
        taxes = f"<table class='small' style='margin-top:2mm'><tr>{''.join(f'<th class=r>{h}</th>' for h in head)}</tr>{trs}</table>"
        sums = (
            f"<tr class='big'><td>{'SUMME' if de else 'TOTAL'} {e(f['currency'])}</td>"
            f"<td class='r'>{e(view.money(f['total'], False))}</td></tr>"
        )
    else:
        sums = (
            f"<tr><td>Subtotal</td><td class='r'>{e(view.money(f['subtotal'], False))}</td></tr>"
            + "".join(
                f"<tr><td>Sales tax {e(view.rate(t['rate']))}</td><td class='r'>{e(view.money(t['amount'], False))}</td></tr>"
                for t in view.doc["tax_lines"]
            )
            + f"<tr class='big'><td>TOTAL</td><td class='r'>{e(view.money(f['total']))}</td></tr>"
        )
    pay = (
        f"{'Karte' if de else 'CARD'} ************{e(f['card_last4'])}"
        if f["payment_method"] == "card"
        else ("BAR" if de else "CASH")
    )
    vat = ""
    if f.get("merchant_tax_id"):
        vat = f"<div>{'USt-IdNr.' if de else 'VAT No.'} {e(f['merchant_tax_id'])}</div>"
    date_text = view.date(f["receipt_date"])
    body = f"""
    <div style="text-align:center">
      <div style="font-size:12pt;font-weight:bold">{e(f["merchant_name"])}</div>
      <div>{e(f["merchant_address"])}</div>{vat}
    </div>
    <div style="margin:2mm 0;border-top:1px dashed #333"></div>
    <div>{e(date_text)} {e(f["receipt_time"])} &nbsp; {"Bon" if de else "Receipt"} {e(f["receipt_number"])}</div>
    <div style="margin:2mm 0;border-top:1px dashed #333"></div>
    <table>{"".join(rows)}</table>
    <div style="margin:2mm 0;border-top:1px dashed #333"></div>
    <table>{sums}</table>{taxes}
    <div style="margin-top:2mm">{pay}</div>
    <div style="text-align:center;margin-top:3mm">{"Vielen Dank für Ihren Einkauf!" if de else "Thank you for shopping with us!"}</div>"""
    return page(
        view, body, "body { font-size: 8.6pt; } .big td { font-size: 11pt; font-weight: bold; }"
    )


def purchase_order(view: View) -> str:
    f = view.f
    c = view.doc["customer"]
    sup = view.doc["supplier"]
    t = view.t
    meta = [
        (t["po"], f["po_number"]),
        (t["order_date"], view.date(f["order_date"])),
        (t["delivery_date"], view.date(f["delivery_date"])),
    ]
    body = f"""
    <table><tr>
      <td style="vertical-align:top"><div style="font-size:14pt;font-weight:bold">{e(f["buyer_name"])}</div>
        {"".join(f"<div>{e(x)}</div>" for x in c["address"])}</td>
      <td style="text-align:right;vertical-align:top"><h1 class="accent">{e(t["purchase_order"])}</h1>
        <table style="width:auto;margin-left:auto">{"".join(f"<tr><td class='muted' style='padding-right:3mm'>{e(k)}</td><td><b>{e(v)}</b></td></tr>" for k, v in meta)}</table></td>
    </tr></table>
    <table style="margin-top:7mm"><tr>
      <td style="vertical-align:top;width:50%"><div class="muted small">{e(t["supplier"])}</div><b>{e(f["supplier_name"])}</b><br>{"<br>".join(e(x) for x in sup["address"])}</td>
      <td style="vertical-align:top"><div class="muted small">{e(t["ship_to"])}</div><b>{e(f["buyer_name"])}</b><br>{"<br>".join(e(x) for x in c["address"])}</td>
    </tr></table>
    {lines_table(view)}
    {totals_table(view)}
    <div class="small" style="margin-top:8mm">Please confirm this order and quote the PO number on all invoices.</div>"""
    return page(view, body)


def claim_form(view: View) -> str:
    f = view.f
    fill = view.style.get("fill_font", "Courier 10 Pitch")

    def box(label: str, value: str, width: str = "100%") -> str:
        return (
            f'<div style="display:inline-block;vertical-align:top;width:{width};padding:1mm 1.5mm">'
            f'<div class="small">{e(label)}</div><div class="fill">{e(value) or "&nbsp;"}</div></div>'
        )

    checks = " &nbsp; ".join(
        f"<span>[{'X' if code == f['incident_type'] else '&nbsp;'}] {e(label)}</span>"
        for code, label in INCIDENT_LABELS.items()
    )
    items = "".join(
        f"<tr><td style='border:1px solid #777;padding:1.5mm' class='fill'>{e(i['description'])}</td>"
        f"<td class='r fill' style='border:1px solid #777;padding:1.5mm'>{e(view.money(i['amount']))}</td></tr>"
        for i in view.doc["line_items"]
    )
    signature = (
        f"<span style=\"font-family:'Bitstream Charter';font-style:italic;font-size:15pt\">{e(f['contact_name'])}</span>"
        if f["signed"]
        else "&nbsp;"
    )
    body = f"""
    <table><tr><td><div style="font-size:15pt;font-weight:bold">{e(view.doc["insurer"])}</div>
      <div>Commercial Property and Contents Claim Form</div></td>
      <td style="text-align:right" class="small muted">Form CPC-7 (rev. 2026)</td></tr></table>
    <div class="section">1. Policy details</div>
    {box("Policy number", f["policy_number"], "45%")}{box("Contact name", f["contact_name"], "50%")}
    {box("Policyholder (business name)", f["policyholder_name"])}
    {box("Address", f["policyholder_address"])}
    <div class="section">2. The incident</div>
    {box("Date of incident", view.date(f["incident_date"]), "45%")}
    <div style="padding:1mm 1.5mm"><div class="small">Type of incident</div>{checks}</div>
    {box("What happened?", f["incident_description"])}
    <div class="section">3. Items claimed</div>
    <table><tr><th style="border:1px solid #777;padding:1.5mm">Item / service</th><th class="r" style="border:1px solid #777;padding:1.5mm">Amount claimed</th></tr>
      {items}
      <tr><td style="padding:1.5mm;text-align:right"><b>Total claimed ({e(f["currency"])})</b></td>
      <td class="r fill" style="border:2px solid #333;padding:1.5mm"><b>{e(view.money(f["total_claimed"]))}</b></td></tr></table>
    <div class="section">4. Payment of the claim</div>
    {box("Account holder", f["policyholder_name"], "45%")}{box("IBAN", view.iban(f["payout_iban"]), "50%")}
    <div class="section">5. Declaration</div>
    <div class="small">I declare that the information given on this form is true and complete to the best of my knowledge.</div>
    <table style="margin-top:4mm"><tr>
      <td style="width:60%"><div class="small">Signature</div><div style="border-bottom:1px solid #333;height:10mm">{signature}</div></td>
      <td style="padding-left:6mm"><div class="small">Date</div><div class="fill" style="border-bottom:1px solid #333;height:10mm">{e(view.date(f["declaration_date"]))}</div></td>
    </tr></table>"""
    extra = (
        f".fill {{ font-family: '{fill}', monospace; font-size: 10.5pt; border-bottom: 1px solid #999; min-height: 5mm; }}"
        ".section { background:#e8e8e8; font-weight:bold; padding:1.2mm 2mm; margin-top:4mm; }"
    )
    return page(view, body, extra)


def delivery_note(view: View) -> str:
    f = view.f
    v = view.doc["vendor"]
    b = view.doc["buyer"]
    t = view.t
    rows = "".join(
        f"<tr><td style='border-bottom:1px solid #ccc;padding:1.5mm'>{e(li['description'])}</td>"
        f"<td class='r' style='border-bottom:1px solid #ccc;padding:1.5mm'>{e(view.num(li['quantity']))} {e(li.get('unit', ''))}</td></tr>"
        for li in view.doc["line_items"]
    )
    body = f"""
    {vendor_block(view)}
    <h1 style="margin-top:8mm">{e(t["delivery_note"])} {e(f["delivery_number"])}</h1>
    <div>{e(t["invoice_date"].replace("Rechnungsdatum", "Datum").replace("Invoice date", "Date"))}: {e(view.date(f["document_date"]))}</div>
    <div style="margin-top:5mm"><b>{e(t["ship_to"])}</b><br>{e(b["name"])}<br>{"<br>".join(e(x) for x in b["address"])}</div>
    <table style="margin-top:6mm"><tr><th style="padding:1.5mm">{e(t["description"])}</th><th class="r" style="padding:1.5mm">{e(t["qty"])}</th></tr>{rows}</table>
    <div style="margin-top:14mm">Received by: ______________________ &nbsp; Date: ____________</div>
    <div class="small muted" style="margin-top:4mm">{e(v.get("email") or "")}</div>"""
    return page(view, body)


def reminder(view: View) -> str:
    f = view.f
    b = view.doc["buyer"]
    de = view.doc["locale"] == "de-DE"
    amount = view.money(f["amount_outstanding"])
    text = (
        f"Sehr geehrte Damen und Herren,<br><br>unsere Rechnung {e(f['refers_to_invoice'])} über "
        f"{e(amount)} ist leider noch offen. Bitte überweisen Sie den Betrag innerhalb von 7 Tagen. "
        "Sollten Sie die Zahlung bereits veranlasst haben, betrachten Sie dieses Schreiben bitte als "
        "gegenstandslos.<br><br>Mit freundlichen Grüßen"
        if de
        else f"Dear Accounts Team,<br><br>According to our records, invoice {e(f['refers_to_invoice'])} for "
        f"{e(amount)} is now overdue. Please arrange payment within 7 days. If you have already paid, "
        "please disregard this letter.<br><br>Kind regards"
    )
    body = f"""
    {vendor_block(view)}
    <div style="margin-top:10mm">{e(b["name"])}<br>{"<br>".join(e(x) for x in b["address"])}</div>
    <div style="margin-top:8mm;text-align:right">{e(view.date(f["document_date"]))}</div>
    <h1 style="font-size:14pt;margin-top:6mm">{e(view.t["reminder"])}</h1>
    <div style="max-width:160mm">{text}<br><br>{e(f["vendor_name"])}</div>"""
    return page(view, body)


def render_html(doc: dict[str, Any]) -> str:
    view = View(doc)
    kind = doc["doc_type"]
    if kind in ("invoice", "credit_note"):
        return INVOICE_LAYOUTS[doc["style"]["template"]](view)
    if kind == "receipt":
        return receipt(view)
    if kind == "purchase_order":
        return purchase_order(view)
    if kind == "claim_form":
        return claim_form(view)
    if doc["style"]["template"] == "delivery_note":
        return delivery_note(view)
    return reminder(view)
