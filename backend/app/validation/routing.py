"""The review decision: accept automatically or send to a person.

A document is accepted automatically only when all of these hold:

- its type is supported (``other`` and unclear documents always go to review);
- every required field of the type has a value;
- no validation rule found anything;
- every critical field that has a value was found on the page with enough confidence
  (``threshold``; the confidence combines grounding and OCR confidence, see
  ``app/extraction/grounding.py``). The threshold is chosen on the dev split
  (``evals/calibrate.py``).

The reasons are stored with the extraction and shown in the review queue.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.extraction.schema import DocumentSchema
from app.validation.rules import Finding


@dataclass(frozen=True)
class Decision:
    route: str  # auto_accept | review
    reasons: list[str]


def decide(
    status: str,
    schema: DocumentSchema | None,
    data: dict[str, Any],
    evidence: dict[str, Any],
    findings: list[Finding],
    threshold: float,
) -> Decision:
    if status != "extracted" or schema is None:
        return Decision("review", ["unsupported_type"])
    reasons = [
        f"missing:{f.name}" for f in schema.fields if f.required and data.get(f.name) is None
    ]
    reasons += [f"rule:{finding.code}" for finding in findings]
    for spec in schema.fields:
        if not spec.critical or data.get(spec.name) is None:
            continue
        confidence = ((evidence.get("fields") or {}).get(spec.name) or {}).get("confidence")
        if confidence is not None and confidence < threshold:
            reasons.append(f"low_confidence:{spec.name}")
    return Decision("review" if reasons else "auto_accept", reasons)
