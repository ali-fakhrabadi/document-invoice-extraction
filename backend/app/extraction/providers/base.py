"""The provider interface: one request in, one JSON object out.

Providers never see the database or the file system. They get the prompt, the JSON Schema the
answer must follow and, for providers that read images, the page images (and the PDF itself for
born-digital documents). They return the parsed answer with token counts and timing, or raise
``ProviderError`` saying whether a retry could help.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

import httpx


@dataclass
class ExtractionRequest:
    system: str
    prompt: str
    json_schema: dict[str, Any]
    schema_name: str
    # The document text alone (the prompt also contains it); used by the fixture provider.
    document_text: str = ""
    page_images: list[bytes] = field(default_factory=list)
    pdf: bytes | None = None


@dataclass
class ProviderResult:
    data: dict[str, Any]
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    raw_text: str = ""


class ProviderError(Exception):
    def __init__(self, code: str, message: str, *, transient: bool):
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


class Provider(Protocol):
    name: str
    model: str

    def extract(self, request: ExtractionRequest) -> ProviderResult: ...


def parse_json(text: str) -> dict[str, Any]:
    """The model's answer as a dict. Numbers are read as Decimal, never float."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end < start:
        raise ProviderError("invalid_json", "The answer contains no JSON object", transient=False)
    try:
        data = json.loads(cleaned[start : end + 1], parse_float=Decimal)
    except json.JSONDecodeError as exc:
        raise ProviderError("invalid_json", f"Invalid JSON: {exc.msg}", transient=False) from exc
    if not isinstance(data, dict):
        raise ProviderError("invalid_json", "The answer is not a JSON object", transient=False)
    return data


def post_json(
    client: httpx.Client, url: str, payload: dict[str, Any], headers: dict[str, str]
) -> tuple[dict[str, Any], int]:
    """POST and return (JSON body, elapsed ms), mapping failures to ProviderError."""
    started = time.perf_counter()
    try:
        response = client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError("timeout", "The model did not answer in time", transient=True) from exc
    except httpx.TransportError as exc:
        raise ProviderError(
            "unreachable", f"Model endpoint unreachable: {type(exc).__name__}", transient=True
        ) from exc
    elapsed = int((time.perf_counter() - started) * 1000)
    if response.status_code == 429 or response.status_code >= 500:
        raise ProviderError(
            f"http_{response.status_code}", "The model service is busy or failing", transient=True
        )
    if response.status_code >= 400:
        raise ProviderError(
            f"http_{response.status_code}",
            f"The model service refused the request: {response.text[:200]}",
            transient=False,
        )
    try:
        body: dict[str, Any] = response.json()
    except ValueError as exc:
        raise ProviderError(
            "bad_response", "The model service sent no JSON", transient=True
        ) from exc
    return body, elapsed
