"""Checksums of VAT IDs and IBANs.

Written for the service independently of the dataset generator, so the benchmark compares two
implementations of the same published algorithms:

- UK VAT: weights 8..2 on the first seven digits plus the last two digits; the sum is
  divisible by 97, or by 97 after adding 55 (the scheme for numbers issued since 2010).
- German USt-IdNr.: ISO 7064 MOD 11,10 over the first eight digits gives the ninth.
- Irish VAT: weights 8..2 on seven digits (plus 9 x a second letter, if any) modulo 23 gives
  the check letter.
- IBAN: ISO 13616, the rearranged number modulo 97 is 1.
"""

from __future__ import annotations

import re

_IE_LETTERS = "WABCDEFGHIJKLMNOPQRSTUV"


def gb_vat(number: str) -> bool:
    if not re.fullmatch(r"\d{9}", number):
        return False
    weighted = sum(int(d) * w for d, w in zip(number[:7], range(8, 1, -1), strict=True))
    total = weighted + int(number[7:])
    return total % 97 == 0 or (total + 55) % 97 == 0


def de_vat(number: str) -> bool:
    if not re.fullmatch(r"[1-9]\d{8}", number):
        return False
    product = 10
    for digit in number[:8]:
        total = (int(digit) + product) % 10 or 10
        product = (2 * total) % 11
    check = 11 - product
    return (0 if check == 10 else check) == int(number[8])


def ie_vat(number: str) -> bool:
    m = re.fullmatch(r"(\d{7})([A-W])([A-IW]?)", number)
    if not m:
        return False
    total = sum(int(d) * w for d, w in zip(m[1], range(8, 1, -1), strict=True))
    if m[3]:
        total += 9 * _IE_LETTERS.index(m[3])
    return _IE_LETTERS[total % 23] == m[2]


VAT_CHECKS = {"GB": gb_vat, "DE": de_vat, "IE": ie_vat}


def vat_id_valid(vat_id: str) -> bool | None:
    """True or False for countries with a known checksum, None for others (not checked)."""
    check = VAT_CHECKS.get(vat_id[:2])
    return None if check is None else check(vat_id[2:])


def iban_valid(iban: str) -> bool:
    compact = re.sub(r"\s", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1
