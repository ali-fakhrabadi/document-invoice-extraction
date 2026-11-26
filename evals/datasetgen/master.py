"""Fictional master data: the buyer's companies, the vendor master and product catalogues.

Every name and address is invented. Domains use the reserved ``.example`` TLD; UK and US phone
numbers come from the ranges reserved for fiction (01632 960xxx, 555-01xx).
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

from datasetgen import ids


@dataclass
class Party:
    id: str
    name: str
    address: list[str]
    country: str
    locale: str
    tax_id: str | None
    iban: str | None = None
    email: str | None = None
    phone: str | None = None
    payment_terms_days: int = 30
    category: str = ""
    in_master: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Item:
    description: str
    low: Decimal
    high: Decimal
    unit: str = ""
    # standard | reduced | zero (US: taxable | exempt)
    tax: str = "standard"
    hours: bool = False


@dataclass
class Catalogue:
    category: str
    items: list[Item] = field(default_factory=list)


BUYERS = {
    "en-GB": Party(
        "B-GB", "Ledgerline Trading Ltd",
        ["14 Carrow Street", "Norwich NR1 3BQ", "United Kingdom"], "GB", "en-GB", None,
    ),
    "en-IE": Party(
        "B-IE", "Ledgerline Ireland Ltd",
        ["Unit 6, Fernhill Business Park", "Cork T12 X2Y4", "Ireland"], "IE", "en-IE", None,
    ),
    "de-DE": Party(
        "B-DE", "Ledgerline GmbH",
        ["Hafenstraße 21", "28217 Bremen", "Deutschland"], "DE", "de-DE", None,
    ),
    "en-US": Party(
        "B-US", "Ledgerline Inc.",
        ["410 Larkin Avenue, Suite 200", "Columbus, OH 43215", "USA"], "US", "en-US", None,
    ),
}  # fmt: skip

# name, street, city line, category
_VENDORS: dict[str, list[tuple[str, str, str, str]]] = {
    "en-GB": [
        ("Northwind Paper Supplies Ltd", "Unit 4, Mill Lane", "Leeds LS9 8AB", "office"),
        ("Harrow & Pike Logistics Ltd", "22 Dockside Road", "Felixstowe IP11 3TN", "logistics"),
        ("Bramble IT Services Ltd", "3 Granary Wharf", "Bristol BS1 6QA", "it"),
        ("Copperleaf Catering Ltd", "71 Station Parade", "York YO24 1AB", "catering"),
        ("Fenwick Cleaning Co. Ltd", "9 Orchard Close", "Reading RG1 7JX", "cleaning"),
        ("Ashdown Consulting LLP", "40 Bedford Row", "London WC1R 4LE", "consulting"),
        ("Kestrel Packaging Ltd", "Plot 12, Riverside Estate", "Hull HU2 0LN", "packaging"),
    ],
    "en-IE": [
        ("Liffey Office Direct Ltd", "18 Quay Street", "Galway H91 F2X6", "office"),
        ("Shannon Freight Services Ltd", "Harbour Road", "Limerick V94 K8D2", "logistics"),
        ("Corrib Software Ltd", "5 Eyre Square", "Galway H91 E7P3", "it"),
        ("Glenview Catering Ltd", "Main Street", "Killarney V93 A1B2", "catering"),
        ("Burren Facility Services Ltd", "Unit 2, Ennis Road", "Ennis V95 C3D4", "cleaning"),
    ],
    "de-DE": [
        ("Brightfeld Bürobedarf GmbH", "Lindenallee 8", "50668 Köln", "office"),
        ("Kessler Metallbau GmbH", "Industriestraße 44", "70565 Stuttgart", "metal"),
        ("Nordlicht Spedition GmbH", "Am Containerhafen 3", "20457 Hamburg", "logistics"),
        ("Hoffmann IT-Systeme GmbH", "Prinzregentenstraße 17", "81675 München", "it"),
        ("Gastro Weber GmbH", "Marktplatz 5", "69117 Heidelberg", "catering"),
        ("Sauber & Sohn Gebäudereinigung GmbH", "Weserstraße 90", "28199 Bremen", "cleaning"),
        ("Verpackungswerk Lorenz GmbH", "Gewerbering 12", "33602 Bielefeld", "packaging"),
    ],
    "en-US": [
        ("Prairie Office Supply Co.", "1200 Commerce Drive", "Des Moines, IA 50309", "office"),
        ("Bluewater Freight LLC", "88 Harbor Boulevard", "Long Beach, CA 90802", "logistics"),
        ("Summit Tech Solutions Inc.", "500 Innovation Way", "Austin, TX 78701", "it"),
        ("Maple Street Catering LLC", "27 Maple Street", "Columbus, OH 43215", "catering"),
        ("Redwood Consulting Group LLC", "350 Market Street", "Denver, CO 80202", "consulting"),
        ("Ironbridge Fabrication Inc.", "6 Foundry Road", "Pittsburgh, PA 15222", "metal"),
    ],
}

# Vendors that send documents but are not in the vendor master (rule: unknown_vendor).
_UNKNOWN: dict[str, list[tuple[str, str, str, str]]] = {
    "en-GB": [("Oakridge Print Studio Ltd", "5 Chapel Walk", "Sheffield S1 2PD", "office")],
    "de-DE": [("Rheinblick Werkzeuge GmbH", "Uferweg 2", "55116 Mainz", "metal")],
    "en-US": [("Silverline Courier Inc.", "19 Depot Street", "Omaha, NE 68102", "logistics")],
    "en-IE": [("Atlantic Signs Ltd", "Pier Road", "Dingle V92 Z9Y8", "office")],
}

_COUNTRY_LINE = {
    "en-GB": "United Kingdom",
    "en-IE": "Ireland",
    "de-DE": "Deutschland",
    "en-US": "USA",
}


def _d(text: str) -> Decimal:
    return Decimal(text)


CATALOGUES_EN: dict[str, list[Item]] = {
    "office": [
        Item("A4 copy paper 80 gsm, box of 5 reams", _d("18.50"), _d("27.90"), "box"),
        Item("Toner cartridge, black, high yield", _d("64.00"), _d("119.00")),
        Item("Ballpoint pens, blue, pack of 50", _d("7.80"), _d("14.20"), "pack"),
        Item("Lever arch files, A4, pack of 10", _d("16.40"), _d("29.00"), "pack"),
        Item("Desk organiser, mesh", _d("9.90"), _d("21.50")),
        Item("Sticky notes 76 x 76 mm, 12 pads", _d("6.20"), _d("11.80"), "pack"),
        Item("Ergonomic office chair", _d("189.00"), _d("349.00")),
        Item("Printed books: office safety handbook", _d("12.00"), _d("24.00"), tax="reduced"),
    ],
    "logistics": [
        Item("Pallet freight, standard pallet", _d("48.00"), _d("96.00"), "pallet"),
        Item("Express courier, next day", _d("14.50"), _d("38.00")),
        Item("Warehouse storage per pallet per week", _d("4.20"), _d("9.80"), "pallet-week"),
        Item("Customs documentation fee", _d("25.00"), _d("65.00")),
        Item("Fuel surcharge", _d("8.00"), _d("42.00")),
        Item("Tail-lift delivery", _d("18.00"), _d("45.00")),
    ],
    "it": [
        Item('Laptop 14", 16 GB RAM, 512 GB SSD', _d("749.00"), _d("1249.00")),
        Item('27" monitor, USB-C', _d("219.00"), _d("389.00")),
        Item("Software licence, annual, per user", _d("96.00"), _d("240.00"), "user"),
        Item("On-site support", _d("65.00"), _d("120.00"), "hour", hours=True),
        Item("Network switch, 24 ports", _d("189.00"), _d("420.00")),
        Item("Cloud backup, monthly", _d("39.00"), _d("149.00"), "month"),
    ],
    "catering": [
        Item("Sandwich platter, 10 people", _d("38.00"), _d("62.00"), tax="zero"),
        Item("Hot buffet per person", _d("14.50"), _d("26.00"), "person"),
        Item("Coffee and tea service per person", _d("3.20"), _d("6.50"), "person"),
        Item("Soft drinks, crate", _d("12.00"), _d("21.00"), "crate"),
        Item("Fresh fruit bowl", _d("15.00"), _d("28.00"), tax="zero"),
        Item("Staff service", _d("18.00"), _d("29.00"), "hour", hours=True),
    ],
    "cleaning": [
        Item("Office cleaning, weekly contract", _d("180.00"), _d("420.00"), "week"),
        Item("Window cleaning, external", _d("95.00"), _d("260.00")),
        Item("Carpet deep clean", _d("2.10"), _d("4.80"), "m²"),
        Item("Washroom supplies", _d("35.00"), _d("88.00")),
        Item("Additional cleaning hours", _d("19.00"), _d("32.00"), "hour", hours=True),
    ],
    "consulting": [
        Item("Senior consultant", _d("95.00"), _d("185.00"), "hour", hours=True),
        Item("Workshop facilitation, half day", _d("650.00"), _d("1200.00")),
        Item("Process review report", _d("1500.00"), _d("3800.00")),
        Item("Travel expenses (at cost)", _d("40.00"), _d("380.00")),
    ],
    "packaging": [
        Item("Corrugated boxes 400 x 300 x 300 mm", _d("0.82"), _d("1.65"), "box"),
        Item("Stretch film, 500 mm x 300 m", _d("11.50"), _d("19.80"), "roll"),
        Item("Packing tape, 48 mm, pack of 36", _d("38.00"), _d("62.00"), "pack"),
        Item("Pallet labels, roll of 1000", _d("14.00"), _d("26.00"), "roll"),
        Item("Void fill paper", _d("22.00"), _d("41.00"), "roll"),
    ],
    "metal": [
        Item("Steel bracket, galvanised", _d("2.40"), _d("6.90")),
        Item("Laser cutting, per sheet", _d("18.00"), _d("54.00"), "sheet"),
        Item("Stainless steel tube 40 x 2 mm, 6 m", _d("38.00"), _d("79.00"), "length"),
        Item("Welding work", _d("48.00"), _d("82.00"), "hour", hours=True),
        Item("Powder coating, per part", _d("3.50"), _d("9.20")),
    ],
}

CATALOGUES_DE: dict[str, list[Item]] = {
    "office": [
        Item("Kopierpapier A4 80 g/m², Karton à 5 Pakete", _d("17.90"), _d("26.50"), "Karton"),
        Item("Tonerkartusche schwarz, hohe Reichweite", _d("59.00"), _d("115.00")),
        Item("Kugelschreiber blau, 50er Pack", _d("7.40"), _d("13.90"), "Pack"),
        Item("Ordner A4, 10 Stück", _d("15.80"), _d("27.40"), "Pack"),
        Item("Haftnotizen 76 x 76 mm, 12 Blöcke", _d("5.90"), _d("11.20"), "Pack"),
        Item("Fachbuch Arbeitssicherheit", _d("19.90"), _d("39.90"), tax="reduced"),
    ],
    "metal": [
        Item("Winkelhalter verzinkt", _d("2.20"), _d("6.40")),
        Item("Laserzuschnitt je Blech", _d("16.00"), _d("52.00"), "Blech"),
        Item("Edelstahlrohr 40 x 2 mm, 6 m", _d("36.00"), _d("77.00"), "Stange"),
        Item("Schweißarbeiten", _d("52.00"), _d("86.00"), "Std.", hours=True),
        Item("Pulverbeschichtung je Teil", _d("3.20"), _d("8.90")),
    ],
    "logistics": [
        Item("Palettentransport Europalette", _d("45.00"), _d("92.00"), "Palette"),
        Item("Expresszustellung", _d("13.90"), _d("36.00")),
        Item("Lagerung je Palette und Woche", _d("3.90"), _d("9.20")),
        Item("Zollabwicklung", _d("28.00"), _d("70.00")),
        Item("Dieselzuschlag", _d("7.50"), _d("39.00")),
    ],
    "it": [
        Item("Notebook 14 Zoll, 16 GB RAM, 512 GB SSD", _d("729.00"), _d("1199.00")),
        Item("Monitor 27 Zoll, USB-C", _d("209.00"), _d("379.00")),
        Item("Softwarelizenz, jährlich je Nutzer", _d("89.00"), _d("229.00"), "Nutzer"),
        Item("Vor-Ort-Service", _d("69.00"), _d("125.00"), "Std.", hours=True),
        Item("Netzwerk-Switch 24 Port", _d("179.00"), _d("410.00")),
    ],
    "catering": [
        Item("Belegte Brötchen, Platte für 10 Personen", _d("36.00"), _d("58.00"), tax="reduced"),
        Item("Warmes Buffet je Person", _d("15.50"), _d("27.00"), "Person"),
        Item("Kaffee- und Teeservice je Person", _d("3.40"), _d("6.80"), "Person"),
        Item("Getränkekiste Wasser", _d("8.90"), _d("14.50"), "Kiste"),
        Item("Servicepersonal", _d("24.00"), _d("34.00"), "Std.", hours=True),
    ],
    "cleaning": [
        Item("Unterhaltsreinigung Büro, wöchentlich", _d("190.00"), _d("430.00"), "Woche"),
        Item("Glasreinigung außen", _d("98.00"), _d("270.00")),
        Item("Teppichgrundreinigung", _d("2.20"), _d("4.90"), "m²"),
        Item("Sanitärverbrauchsmaterial", _d("32.00"), _d("85.00")),
    ],
    "packaging": [
        Item("Wellpappkartons 400 x 300 x 300 mm", _d("0.79"), _d("1.59"), "Stück"),
        Item("Stretchfolie 500 mm x 300 m", _d("10.90"), _d("18.90"), "Rolle"),
        Item("Packband 48 mm, 36 Rollen", _d("36.00"), _d("59.00"), "Pack"),
        Item("Palettenetiketten, Rolle à 1000", _d("13.50"), _d("24.90"), "Rolle"),
    ],
}


def catalogue(locale: str, category: str) -> list[Item]:
    source = CATALOGUES_DE if locale == "de-DE" else CATALOGUES_EN
    return source.get(category) or source["office"]


def _tax_id(locale: str, rng: random.Random) -> str:
    return {
        "en-GB": ids.gb_vat,
        "en-IE": ids.ie_vat,
        "de-DE": ids.de_vat,
        "en-US": ids.us_ein,
    }[locale](rng)


def _iban(locale: str, rng: random.Random) -> str | None:
    return {"en-GB": ids.gb_iban, "en-IE": ids.ie_iban, "de-DE": ids.de_iban}.get(
        locale, lambda _r: None
    )(rng)


def _slug(name: str) -> str:
    keep = "".join(c.lower() if c.isalnum() else "-" for c in name.split(" ")[0])
    return keep.strip("-") or "vendor"


def _phone(locale: str, rng: random.Random) -> str | None:
    if locale == "en-GB":
        return f"01632 960{rng.randint(0, 999):03d}"
    if locale == "en-US":
        return f"(555) 01{rng.randint(0, 99):02d}"
    return None


def build_parties(rng: random.Random) -> tuple[dict[str, Party], list[Party], list[Party]]:
    """Return (buyer companies by locale, vendor master, vendors missing from the master)."""
    buyers = {locale: Party(**asdict(b)) for locale, b in BUYERS.items()}
    for locale, buyer in buyers.items():
        buyer.tax_id = _tax_id(locale, rng)
    master: list[Party] = []
    unknown: list[Party] = []
    number = 1
    for source, target, in_master in ((_VENDORS, master, True), (_UNKNOWN, unknown, False)):
        for locale, rows in source.items():
            for name, street, city, category in rows:
                target.append(
                    Party(
                        id=f"V{number:03d}",
                        name=name,
                        address=[street, city, _COUNTRY_LINE[locale]],
                        country=LOCALE_COUNTRY[locale],
                        locale=locale,
                        tax_id=_tax_id(locale, rng),
                        iban=_iban(locale, rng),
                        email=f"accounts@{_slug(name)}-{number:03d}.example",
                        phone=_phone(locale, rng),
                        payment_terms_days=rng.choice([14, 30, 30, 30, 45, 60]),
                        category=category,
                        in_master=in_master,
                    )
                )
                number += 1
    return buyers, master, unknown


LOCALE_COUNTRY = {"en-GB": "GB", "en-IE": "IE", "de-DE": "DE", "en-US": "US"}
