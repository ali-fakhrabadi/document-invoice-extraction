"""Claude through the Anthropic Messages API.

Structured output by tool use: one tool whose ``input_schema`` is the document schema, and
``tool_choice`` forcing that tool, so the answer is the tool input. Born-digital PDFs are sent
as a ``document`` block (Claude reads the PDF's text and its page images); scans and photos are
sent as page images. The OCR text is included in the prompt either way.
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
    post_json,
)

TOOL_NAME = "record_extraction"
API_VERSION = "2023-06-01"
MAX_IMAGES = 20


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        if settings.anthropic_api_key is None:
            raise ProviderError(
                "not_configured", "EXTRACT_ANTHROPIC_API_KEY is not set", transient=False
            )
        self.settings = settings
        self.model = settings.anthropic_model
        self.api_key = settings.anthropic_api_key.get_secret_value()
        self.client = httpx.Client(
            base_url=settings.anthropic_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
            transport=transport,
        )

    def _content(self, request: ExtractionRequest) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = []
        if request.pdf is not None:
            content.append(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": base64.b64encode(request.pdf).decode("ascii"),
                    },
                }
            )
        else:
            for image in request.page_images[:MAX_IMAGES]:
                content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(image).decode("ascii"),
                        },
                    }
                )
        content.append({"type": "text", "text": request.prompt})
        return content

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        payload = {
            "model": self.model,
            "max_tokens": self.settings.llm_max_output_tokens,
            "temperature": self.settings.llm_temperature,
            "system": request.system,
            "tools": [
                {
                    "name": TOOL_NAME,
                    "description": f"Record the fields extracted from the {request.schema_name}.",
                    "input_schema": request.json_schema,
                }
            ],
            "tool_choice": {"type": "tool", "name": TOOL_NAME},
            "messages": [{"role": "user", "content": self._content(request)}],
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": API_VERSION}
        body, elapsed = post_json(self.client, "/v1/messages", payload, headers)
        if body.get("stop_reason") == "max_tokens":
            raise ProviderError("truncated", "The answer hit the output limit", transient=False)
        tool = next(
            (
                b
                for b in body.get("content", [])
                if b.get("type") == "tool_use" and b.get("name") == TOOL_NAME
            ),
            None,
        )
        if tool is None or not isinstance(tool.get("input"), dict):
            raise ProviderError(
                "no_tool_call", "The answer did not use the extraction tool", transient=False
            )
        usage = body.get("usage") or {}
        return ProviderResult(
            data=tool["input"],
            provider=self.name,
            model=str(body.get("model") or self.model),
            latency_ms=elapsed,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            raw_text="",
        )
