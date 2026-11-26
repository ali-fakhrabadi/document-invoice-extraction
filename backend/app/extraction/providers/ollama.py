"""Ollama (local models). Structured output: the JSON Schema is passed as ``format``, which
makes Ollama constrain decoding to that schema.

On a model host shared with other applications, ``num_ctx`` and ``num_thread`` must match what
the other clients send, or Ollama reloads the model every time the clients alternate.
"""

from __future__ import annotations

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


class OllamaProvider:
    name = "ollama"

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.model = settings.llm_model
        self.client = httpx.Client(
            base_url=settings.ollama_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
            transport=transport,
        )

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        options: dict[str, Any] = {
            "temperature": self.settings.llm_temperature,
            "seed": self.settings.llm_seed,
            "num_ctx": self.settings.llm_num_ctx,
            "num_predict": self.settings.llm_max_output_tokens,
        }
        if self.settings.llm_num_thread:
            options["num_thread"] = self.settings.llm_num_thread
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            "format": request.json_schema,
            "stream": False,
            "keep_alive": self.settings.llm_keep_alive,
            "options": options,
        }
        body, elapsed = post_json(self.client, "/api/chat", payload, {})
        if body.get("error"):
            raise ProviderError("model_error", str(body["error"])[:200], transient=True)
        content = (body.get("message") or {}).get("content", "")
        if body.get("done_reason") == "length":
            raise ProviderError("truncated", "The answer hit the output limit", transient=False)
        return ProviderResult(
            data=parse_json(content),
            provider=self.name,
            model=str(body.get("model") or self.model),
            latency_ms=elapsed,
            input_tokens=body.get("prompt_eval_count"),
            output_tokens=body.get("eval_count"),
            raw_text=content,
        )
