"""Document type from the page text: phrases score, the best type wins.

Titles and form headings decide most documents; phrases in the first lines count double,
because a reminder letter or a delivery note mentions invoices in its body. The score margin
is kept as the classification confidence; an unclear result is ``other`` and goes to review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Phrase patterns per type (lower-case text). Weight 3: a title; 1: a supporting label.
_PATTERNS: dict[str, list[tuple[str, int]]] = {
    "credit_note": [(r"\bcredit note\b", 3), (r"\bgutschrift\b", 3), (r"\brefers to invoice\b", 1),
                    (r"\bbezieht sich auf rechnung\b", 1)],
    "invoice": [(r"\b(tax )?invoice\b", 3), (r"\brechnung\b", 3), (r"\binvoice (no|number|date)\b", 1),
                (r"\brechnungs(nr|datum)\b", 1), (r"\b(total|amount) due\b", 1), (r"\bzahlbetrag\b", 1),
                (r"\bdue date\b|\bfällig am\b", 1), (r"\bbill to\b|\brechnungsempfänger\b", 1)],
    "receipt": [(r"\breceipt\b", 3), (r"\bkassenbon\b|\bbon\b", 3), (r"\bcash\b|\bbar\b", 1),
                (r"\bcard\s*\*+|\bkarte\s*\*+", 2), (r"thank you for shopping|vielen dank für ihren einkauf", 2)],
    "purchase_order": [(r"\bpurchase order\b", 3), (r"\bbestellung\b", 3), (r"\border date\b|\bbestelldatum\b", 1),
                       (r"\bdeliver(y)? to\b|\blieferanschrift\b", 1)],
    "claim_form": [(r"\bclaim form\b", 3), (r"\bpolicy number\b", 1), (r"\bpolicyholder\b", 1),
                   (r"\btotal claimed\b", 2), (r"\bdeclaration\b", 1)],
    "other": [(r"\bdelivery note\b|\blieferschein\b", 4), (r"\bpayment reminder\b|\bzahlungserinnerung\b", 4),
              (r"\breceived by\b", 1), (r"\boverdue\b|\bnoch offen\b", 1)],
}  # fmt: skip


@dataclass(frozen=True)
class Classification:
    doc_type: str
    confidence: float
    scores: dict[str, int]


def classify(page_lines: list[list[str]]) -> Classification:
    """``page_lines``: the text lines of each page."""
    head = "\n".join(line for page in page_lines[:1] for line in page[:15]).lower()
    body = "\n".join(line for page in page_lines for line in page).lower()
    scores: dict[str, int] = {}
    for doc_type, patterns in _PATTERNS.items():
        score = 0
        for pattern, weight in patterns:
            if re.search(pattern, head):
                score += 2 * weight
            elif re.search(pattern, body):
                score += weight
        scores[doc_type] = score
    # A credit note's title also says what it refers to; it is not an invoice.
    if scores["credit_note"] >= 6:
        scores["invoice"] = min(scores["invoice"], scores["credit_note"] - 1)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, top), (_, second) = ranked[0], ranked[1]
    if top < 3:
        return Classification("other", 0.0, scores)
    confidence = round((top - second) / top, 2)
    return Classification(best, confidence, scores)
