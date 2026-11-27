"""Provider contract tests (recorded request/response shapes, no network) and pipeline tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.extraction import pipeline
from app.extraction.providers import ExtractionRequest, ProviderError, ProviderResult, make_provider
from app.extraction.providers.base import parse_json

REQUEST = ExtractionRequest(
    system="sys",
    prompt="Extract.",
    json_schema={
        "type": "object",
        "properties": {"total": {"type": ["number", "null"]}},
        "required": ["total"],
        "additionalProperties": False,
    },
    schema_name="invoice",
    document_text="Total 10.00",
    page_images=[b"\x89PNG fake"],
)


def _transport(
    handler: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request]
) -> httpx.MockTransport:
    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped)


def _settings(**overrides: Any) -> Any:
    keys = {"anthropic_api_key": SecretStr("sk-ant-test"), "openai_api_key": SecretStr("sk-test")}
    return get_settings().model_copy(update=keys | {"llm_num_thread": 8} | overrides)


def test_ollama_contract() -> None:
    seen: list[httpx.Request] = []
    body = {
        "model": "llama3.1:latest",
        "message": {"content": '{"total": 10.00}'},
        "done_reason": "stop",
        "prompt_eval_count": 120,
        "eval_count": 9,
    }
    provider = make_provider(
        _settings(), "ollama", _transport(lambda r: httpx.Response(200, json=body), seen)
    )
    result = provider.extract(REQUEST)
    sent = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/chat"
    assert sent["format"] == REQUEST.json_schema
    assert sent["stream"] is False
    assert sent["options"]["num_ctx"] == 8192 and sent["options"]["num_thread"] == 8
    assert sent["options"]["temperature"] == 0.0
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert result.data == {"total": Decimal("10.00")}
    assert (result.input_tokens, result.output_tokens) == (120, 9)


def test_anthropic_contract() -> None:
    seen: list[httpx.Request] = []
    body = {
        "model": "claude-sonnet-5-5",
        "stop_reason": "tool_use",
        "content": [{"type": "tool_use", "name": "record_extraction", "input": {"total": 10.0}}],
        "usage": {"input_tokens": 1500, "output_tokens": 40},
    }
    provider = make_provider(
        _settings(), "anthropic", _transport(lambda r: httpx.Response(200, json=body), seen)
    )
    result = provider.extract(REQUEST)
    sent = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/messages"
    assert seen[0].headers["x-api-key"] == "sk-ant-test"
    assert seen[0].headers["anthropic-version"] == "2023-06-01"
    assert sent["tool_choice"] == {"type": "tool", "name": "record_extraction"}
    assert sent["tools"][0]["input_schema"] == REQUEST.json_schema
    content = sent["messages"][0]["content"]
    assert [c["type"] for c in content] == ["image", "text"]
    assert result.data == {"total": 10.0}
    assert result.input_tokens == 1500

    with_pdf = ExtractionRequest(**{**REQUEST.__dict__, "pdf": b"%PDF-1.4"})
    provider.extract(with_pdf)
    content = json.loads(seen[1].content)["messages"][0]["content"]
    assert content[0]["type"] == "document"
    assert content[0]["source"]["media_type"] == "application/pdf"


def test_openai_contract() -> None:
    seen: list[httpx.Request] = []
    body = {
        "model": "gpt-4.1-mini",
        "choices": [{"finish_reason": "stop", "message": {"content": '{"total": 10}'}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 12},
    }
    provider = make_provider(
        _settings(), "openai", _transport(lambda r: httpx.Response(200, json=body), seen)
    )
    result = provider.extract(REQUEST)
    sent = json.loads(seen[0].content)
    assert seen[0].headers["authorization"] == "Bearer sk-test"
    assert sent["response_format"]["json_schema"]["strict"] is True
    assert sent["response_format"]["json_schema"]["schema"] == REQUEST.json_schema
    assert sent["messages"][1]["content"][1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    assert result.data == {"total": Decimal("10")}


@pytest.mark.parametrize(
    ("status", "transient"), [(429, True), (500, True), (503, True), (400, False), (401, False)]
)
def test_http_errors_are_classified(status: int, transient: bool) -> None:
    provider = make_provider(
        _settings(), "openai", httpx.MockTransport(lambda r: httpx.Response(status, json={}))
    )
    with pytest.raises(ProviderError) as info:
        provider.extract(REQUEST)
    assert info.value.transient is transient


def test_timeouts_and_bad_answers() -> None:
    def timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    provider = make_provider(_settings(), "ollama", httpx.MockTransport(timeout))
    with pytest.raises(ProviderError) as info:
        provider.extract(REQUEST)
    assert info.value.code == "timeout" and info.value.transient

    truncated = {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}
    provider = make_provider(
        _settings(), "openai", httpx.MockTransport(lambda r: httpx.Response(200, json=truncated))
    )
    with pytest.raises(ProviderError) as info:
        provider.extract(REQUEST)
    assert info.value.code == "truncated" and not info.value.transient

    no_tool = {"content": [{"type": "text", "text": "I cannot"}], "stop_reason": "end_turn"}
    provider = make_provider(
        _settings(), "anthropic", httpx.MockTransport(lambda r: httpx.Response(200, json=no_tool))
    )
    with pytest.raises(ProviderError) as info:
        provider.extract(REQUEST)
    assert info.value.code == "no_tool_call"


def test_cloud_providers_need_keys() -> None:
    settings = get_settings().model_copy(update={"anthropic_api_key": None})
    with pytest.raises(ProviderError) as info:
        make_provider(settings, "anthropic")
    assert info.value.code == "not_configured"


def test_parse_json() -> None:
    assert parse_json('```json\n{"a": 1.50}\n```') == {"a": Decimal("1.50")}
    with pytest.raises(ProviderError):
        parse_json("no json here")
    with pytest.raises(ProviderError):
        parse_json("[1, 2]")


def test_fixture_baseline() -> None:
    provider = make_provider(get_settings(), "fixture")
    from app.extraction import schema as schemas

    request = ExtractionRequest(
        system="",
        prompt="",
        json_schema=schemas.get("invoice").json_schema(),
        schema_name="invoice",
        document_text="Northwind Ltd\nInvoice No. INV-2026-0042\n02/11/2026\nSubtotal £245.00\n"
        "Total due £294.00\nIBAN GB82 WEST 1234 5698 7654 32",
    )
    data = provider.extract(request).data
    assert data["invoice_number"] == "INV-2026-0042"
    assert data["total"] == "294.00"
    assert data["vendor_name"] == "Northwind Ltd"
    assert data["line_items"] == []


# --- pipeline ---------------------------------------------------------------------------------
PAGES = [
    {
        "page_no": 1,
        "lines": [
            {"text": "Northwind Paper Supplies Ltd", "bbox": [0, 0, 1, 0.1], "conf": 100},
            {"text": "Invoice  INV-2026-0042", "bbox": [0, 0.1, 1, 0.2], "conf": 100},
            {"text": "Invoice date: 02/11/2026", "bbox": [0, 0.2, 1, 0.3], "conf": 100},
            {"text": "A4 paper  10  £24.50  £245.00", "bbox": [0, 0.3, 1, 0.4], "conf": 100},
            {"text": "Total due  £294.00", "bbox": [0, 0.4, 1, 0.5], "conf": 100},
        ],
    }
]


class FakeProvider:
    name = "fake"
    model = "fake-1"

    def __init__(self, answers: list[Any]):
        self.answers = answers
        self.requests: list[ExtractionRequest] = []

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ProviderResult(answer, self.name, self.model, 5, 100, 20)


ANSWER = {
    "invoice_number": "INV-2026-0042",
    "invoice_date": "2026-11-02",
    "vendor_name": "Northwind Paper Supplies Ltd",
    "total": Decimal("294.00"),
    "currency": "GBP",
    "line_items": [
        {
            "description": "A4 paper",
            "quantity": 10,
            "unit_price": Decimal("24.50"),
            "tax_rate": None,
            "amount": Decimal("245.00"),
        }
    ],
    "tax_lines": [],
}


def test_pipeline_extracts_normalises_and_grounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    provider = FakeProvider([ProviderError("timeout", "slow", transient=True), ANSWER])
    outcome = pipeline.extract(PAGES, provider, get_settings())
    assert outcome.doc_type == "invoice"
    assert outcome.status == "extracted"
    assert outcome.calls == 1 and len(provider.requests) == 2  # one retry
    assert outcome.data["total"] == "294.00"
    assert outcome.data["vendor_tax_id"] is None
    assert outcome.evidence["fields"]["total"]["grounded"] is True
    assert outcome.evidence["tables"]["line_items"][0]["amount"]["grounded"] is True
    assert outcome.raw[0]["answer"]["total"] == "294.00"
    assert outcome.raw[0]["attempts"] == 2 and outcome.raw[0]["repaired"] is False
    assert "<<<DOCUMENT" in provider.requests[0].prompt


def test_pipeline_repairs_invalid_json_once() -> None:
    provider = FakeProvider([ProviderError("invalid_json", "bad", transient=False), ANSWER])
    outcome = pipeline.extract(PAGES, provider, get_settings())
    assert outcome.data["invoice_number"] == "INV-2026-0042"
    assert "could not be used" in provider.requests[1].prompt
    assert outcome.raw[0]["attempts"] == 2 and outcome.raw[0]["repaired"] is True


def test_first_answers_are_recorded_as_first_try() -> None:
    outcome = pipeline.extract(PAGES, FakeProvider([ANSWER]), get_settings())
    assert outcome.raw[0]["attempts"] == 1 and outcome.raw[0]["repaired"] is False


def test_permanent_errors_are_not_retried() -> None:
    provider = FakeProvider([ProviderError("http_400", "refused", transient=False)])
    with pytest.raises(ProviderError):
        pipeline.extract(PAGES, provider, get_settings())
    assert len(provider.requests) == 1


def test_documents_that_are_not_supported_are_not_sent_to_the_model() -> None:
    pages = [
        {"page_no": 1, "lines": [{"text": "Payment reminder", "bbox": [0, 0, 1, 1], "conf": 100}]}
    ]
    provider = FakeProvider([])
    outcome = pipeline.extract(pages, provider, get_settings())
    assert outcome.status == "unsupported"
    assert outcome.doc_type == "other"
    assert provider.requests == []


def test_us_documents_read_dates_month_first() -> None:
    assert pipeline.guess_order("Total $39.00") == "mdy"
    assert pipeline.guess_order("Total €39.00 and $ sign") == "dmy"
