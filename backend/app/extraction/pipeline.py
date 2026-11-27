"""Page text in, validated structured data out.

1. Classify the document from its text (``other`` is not extracted; it goes to review).
2. Pick the schema, the date order (US documents write month first) and the request chunks.
3. Ask the model for each chunk; transient failures are retried, an answer that is not valid
   JSON is asked for once more with the error.
4. Normalise the answer to canonical values and find the evidence for every value.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.extraction import normalize as n
from app.extraction import prompt as p
from app.extraction import schema as schemas
from app.extraction.classify import classify
from app.extraction.grounding import ground
from app.extraction.providers import ExtractionRequest, Provider, ProviderError, ProviderResult

log = logging.getLogger("extract.pipeline")


@dataclass
class Outcome:
    doc_type: str
    classification: dict[str, Any]
    status: str  # extracted | unsupported
    data: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    raw: list[dict[str, Any]] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float | None = None


def page_lines(pages: list[dict[str, Any]]) -> dict[int, list[str]]:
    return {page["page_no"]: [line["text"] for line in page["lines"]] for page in pages}


def guess_order(text: str) -> n.DayOrder:
    has_dollar = "$" in text or "USD" in text
    has_other = any(s in text for s in ("€", "£", "EUR", "GBP"))
    return "mdy" if has_dollar and not has_other else "dmy"


@dataclass
class _Answer:
    result: ProviderResult
    attempts: int  # requests sent for this call, retries included
    repaired: bool  # an earlier answer did not fit the schema and the model was asked again


def _call(provider: Provider, request: ExtractionRequest, attempts: int) -> _Answer:
    last: ProviderError | None = None
    repaired = False
    for attempt in range(1, attempts + 1):
        try:
            return _Answer(provider.extract(request), attempt, repaired)
        except ProviderError as exc:
            last = exc
            log.warning("model call failed", extra={"code": exc.code, "attempt": attempt})
            if exc.code == "invalid_json" and not repaired:
                repaired = True
                request.prompt += (
                    f"\n\nYour previous answer could not be used ({exc.message}). "
                    "Answer again with one JSON object that follows the schema."
                )
                continue
            if not exc.transient:
                raise
            time.sleep(min(2.0 * attempt, 10.0))
    assert last is not None
    raise last


def _cost(settings: Settings, tokens_in: int, tokens_out: int) -> float | None:
    if settings.llm_price_input_per_mtok is None or settings.llm_price_output_per_mtok is None:
        return None
    return round(
        tokens_in / 1e6 * settings.llm_price_input_per_mtok
        + tokens_out / 1e6 * settings.llm_price_output_per_mtok,
        6,
    )


def extract(
    pages: list[dict[str, Any]],
    provider: Provider,
    settings: Settings,
    *,
    page_images: list[bytes] | None = None,
    pdf: bytes | None = None,
    doc_type: str | None = None,
) -> Outcome:
    lines = page_lines(pages)
    result = classify(list(lines.values()))
    chosen = doc_type or result.doc_type
    classification = {
        "doc_type": result.doc_type,
        "confidence": result.confidence,
        "scores": result.scores,
        "override": doc_type,
    }
    if chosen not in schemas.registry():
        return Outcome(
            chosen, classification, "unsupported", provider=provider.name, model=provider.model
        )
    schema = schemas.get(chosen)
    full_text = p.document_text(lines)
    order = guess_order(full_text)
    outcome = Outcome(
        chosen, classification, "extracted", provider=provider.name, model=provider.model
    )
    parts = []
    chunks = p.plan_chunks(schema, lines, settings.llm_max_input_tokens)
    for chunk in chunks:
        part_schema = p.subset(schema, chunk)
        text = p.document_text(lines, chunk.pages)
        request = ExtractionRequest(
            system=p.SYSTEM,
            prompt=p.build_prompt(part_schema, text, order, partial=not chunk.fields),
            json_schema=part_schema.json_schema(),
            schema_name=schema.name,
            document_text=text,
            page_images=[
                page_images[i - 1] for i in chunk.pages if page_images and i <= len(page_images)
            ],
            pdf=pdf if len(chunks) == 1 else None,
        )
        called = _call(provider, request, settings.llm_attempts)
        answer = called.result
        parts.append(answer.data)
        outcome.calls += 1
        outcome.model = answer.model
        outcome.latency_ms += answer.latency_ms
        outcome.input_tokens += answer.input_tokens or 0
        outcome.output_tokens += answer.output_tokens or 0
        outcome.raw.append(
            {
                "pages": chunk.pages,
                "attempts": called.attempts,
                "repaired": called.repaired,
                "answer": _jsonable(answer.data),
            }
        )
    merged = p.merge(parts, schema)
    outcome.data = schema.normalise(merged, order)
    outcome.evidence = ground(outcome.data, schema, pages, order)
    outcome.cost_usd = _cost(settings, outcome.input_tokens, outcome.output_tokens)
    return outcome


def _jsonable(value: Any) -> Any:
    from decimal import Decimal

    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value
