"""Checksum-valid identifiers for fictional parties.

VAT IDs and IBANs are generated at random with correct check digits, so validation rules can be
tested on them. They are never looked up anywhere; a generated number may by chance match a real
registration, which is why nothing in this project treats them as anything but test data.
Bank codes are chosen so they cannot be real: UK bank codes start with ``Z`` here, German bank
codes (BLZ) start with ``0``, a range the German clearing system does not assign.
"""

from __future__ import annotations

import random
import string

_IE_LETTERS = "WABCDEFGHIJKLMNOPQRSTUV"


def gb_vat(rng: random.Random) -> str:
    """UK VAT number: 7 digits + 2 check digits (HMRC weighted mod 97)."""
    digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(6)]
    total = sum(d * w for d, w in zip(digits, range(8, 1, -1), strict=True))
    check = (-total) % 97
    return "GB" + "".join(map(str, digits)) + f"{check:02d}"


def gb_vat_valid(vat: str) -> bool:
    body = vat.removeprefix("GB").replace(" ", "")
    if len(body) != 9 or not body.isdigit():
        return False
    digits = [int(c) for c in body[:7]]
    total = sum(d * w for d, w in zip(digits, range(8, 1, -1), strict=True)) + int(body[7:])
    return total % 97 == 0 or (total + 55) % 97 == 0


def _mod_11_10(digits: list[int]) -> int:
    product = 10
    for d in digits:
        s = (d + product) % 10 or 10
        product = (2 * s) % 11
    check = 11 - product
    return 0 if check == 10 else check


def de_vat(rng: random.Random) -> str:
    """German USt-IdNr.: 8 digits + 1 check digit (ISO 7064 MOD 11,10)."""
    digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(7)]
    return "DE" + "".join(map(str, digits)) + str(_mod_11_10(digits))


def de_vat_valid(vat: str) -> bool:
    body = vat.removeprefix("DE").replace(" ", "")
    if len(body) != 9 or not body.isdigit() or body[0] == "0":
        return False
    return _mod_11_10([int(c) for c in body[:8]]) == int(body[8])


def ie_vat(rng: random.Random) -> str:
    """Irish VAT number: 7 digits + check letter (weighted mod 23)."""
    digits = [rng.randint(0, 9) for _ in range(7)]
    total = sum(d * w for d, w in zip(digits, range(8, 1, -1), strict=True))
    return "IE" + "".join(map(str, digits)) + _IE_LETTERS[total % 23]


def ie_vat_valid(vat: str) -> bool:
    body = vat.removeprefix("IE").replace(" ", "")
    if len(body) != 8 or not body[:7].isdigit() or body[7] not in _IE_LETTERS:
        return False
    total = sum(int(d) * w for d, w in zip(body[:7], range(8, 1, -1), strict=True))
    return _IE_LETTERS[total % 23] == body[7]


def us_ein(rng: random.Random) -> str:
    """US employer identification number (no checksum)."""
    return f"{rng.randint(10, 98)}-{rng.randint(1000000, 9999999)}"


def _iban_check(country: str, bban: str) -> str:
    rearranged = bban + country + "00"
    number = "".join(str(int(c, 36)) for c in rearranged)
    return f"{98 - int(number) % 97:02d}"


def iban_valid(iban: str) -> bool:
    compact = iban.replace(" ", "").upper()
    if len(compact) < 15 or not compact[:2].isalpha() or not compact[2:4].isdigit():
        return False
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


def gb_iban(rng: random.Random) -> str:
    bank = "Z" + "".join(rng.choice(string.ascii_uppercase) for _ in range(3))
    sort_code = "".join(str(rng.randint(0, 9)) for _ in range(6))
    account = "".join(str(rng.randint(0, 9)) for _ in range(8))
    bban = bank + sort_code + account
    return "GB" + _iban_check("GB", bban) + bban


def de_iban(rng: random.Random) -> str:
    blz = "0" + "".join(str(rng.randint(0, 9)) for _ in range(7))
    account = "".join(str(rng.randint(0, 9)) for _ in range(10))
    bban = blz + account
    return "DE" + _iban_check("DE", bban) + bban


def ie_iban(rng: random.Random) -> str:
    bank = "Z" + "".join(rng.choice(string.ascii_uppercase) for _ in range(3))
    sort_code = "".join(str(rng.randint(0, 9)) for _ in range(6))
    account = "".join(str(rng.randint(0, 9)) for _ in range(8))
    bban = bank + sort_code + account
    return "IE" + _iban_check("IE", bban) + bban


def group4(iban: str) -> str:
    """IBAN in the printed form: groups of four."""
    return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))


def corrupt_digit(value: str, rng: random.Random) -> str:
    """Change one digit (a typo), so a checksum no longer matches."""
    positions = [i for i, c in enumerate(value) if c.isdigit() and i >= 2]
    i = rng.choice(positions)
    new = str((int(value[i]) + rng.randint(1, 9)) % 10)
    return value[:i] + new + value[i + 1 :]
