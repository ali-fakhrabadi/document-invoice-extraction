"""Provider selection."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.extraction.providers.base import (
    ExtractionRequest,
    Provider,
    ProviderError,
    ProviderResult,
)

__all__ = ["ExtractionRequest", "Provider", "ProviderError", "ProviderResult", "make_provider"]


def make_provider(
    settings: Settings, name: str | None = None, transport: httpx.BaseTransport | None = None
) -> Provider:
    choice = name or settings.llm_provider
    if choice == "ollama":
        from app.extraction.providers.ollama import OllamaProvider

        return OllamaProvider(settings, transport)
    if choice == "anthropic":
        from app.extraction.providers.anthropic import AnthropicProvider

        return AnthropicProvider(settings, transport)
    if choice == "openai":
        from app.extraction.providers.openai import OpenAIProvider

        return OpenAIProvider(settings, transport)
    if choice == "fixture":
        from app.extraction.providers.fixture import FixtureProvider

        return FixtureProvider()
    raise ProviderError("unknown_provider", f"Unknown provider {choice!r}", transient=False)
