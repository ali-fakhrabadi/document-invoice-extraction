"""OpenAI Chat Completions with Structured Outputs (``response_format`` = strict JSON Schema).

Page images go in as data URLs next to the OCR text. The schema generator already produces
the strict form OpenAI needs (all properties required, nullable types, no extra properties).
"""

from __future__ import annotations

import base64
from typing import Any

import httpx

from app.core.config import Settings
from app.extraction.providers.base import (
    ExtractionRequest,
    ProviderError,
    ProviderResult,
    parse_json,
    post_json,
)

MAX_IMAGES = 10


class OpenAIProvider:
    name = "openai"

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        if settings.openai_api_key is None:
            raise ProviderError(
                "not_configured", "EXTRACT_OPENAI_API_KEY is not set", transient=False
            )
        self.settings = settings
        self.model = settings.openai_model
        self.api_key = settings.openai_api_key.get_secret_value()
        self.client = httpx.Client(
            base_url=settings.openai_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
            transport=transport,
        )

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        user: list[dict[str, Any]] = [{"type": "text", "text": request.prompt}]
        for image in request.page_images[:MAX_IMAGES]:
            url = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
            user.append({"type": "image_url", "image_url": {"url": url, "detail": "high"}})
        payload = {
            "model": self.model,
            "temperature": self.settings.llm_temperature,
            "seed": self.settings.llm_seed,
            "max_completion_tokens": self.settings.llm_max_output_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "strict": True,
                    "schema": request.json_schema,
                },
            },
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        body, elapsed = post_json(self.client, "/chat/completions", payload, headers)
        choices = body.get("choices") or []
        if not choices:
            raise ProviderError("bad_response", "The answer has no choices", transient=True)
        choice = choices[0]
        message = choice.get("message") or {}
        if message.get("refusal"):
            raise ProviderError("refused", str(message["refusal"])[:200], transient=False)
        if choice.get("finish_reason") == "length":
            raise ProviderError("truncated", "The answer hit the output limit", transient=False)
        content = message.get("content") or ""
        usage = body.get("usage") or {}
        return ProviderResult(
            data=parse_json(content),
            provider=self.name,
            model=str(body.get("model") or self.model),
            latency_ms=elapsed,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            raw_text=content,
        )
