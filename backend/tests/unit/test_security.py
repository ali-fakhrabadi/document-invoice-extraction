from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.logging import redact
from app.core.passwords import hash_password, validate_password_strength, verify_password
from app.core.tokens import (
    TokenError,
    create_access_token,
    decode_access_token,
    hash_refresh_token,
    new_refresh_token,
)


def test_password_hash_roundtrip() -> None:
    digest = hash_password("correct horse battery")
    assert digest.startswith("$argon2id$")
    assert verify_password("correct horse battery", digest)
    assert not verify_password("wrong horse battery", digest)
    assert not verify_password("anything at all", None)


def test_password_strength() -> None:
    with pytest.raises(ValueError, match="at least"):
        validate_password_strength("short")
    with pytest.raises(ValueError, match="whitespace"):
        validate_password_strength(" leading-space-password")
    validate_password_strength("long-enough-password")


def test_access_token_roundtrip_and_expiry() -> None:
    settings = get_settings()
    user_id = uuid.uuid4()
    token, ttl = create_access_token(settings, user_id)
    assert ttl == settings.access_token_minutes * 60
    assert decode_access_token(settings, token).user_id == user_id
    old, _ = create_access_token(settings, user_id, now=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(TokenError):
        decode_access_token(settings, old)


def test_access_token_rejects_other_audience_and_secret() -> None:
    settings = get_settings()
    token, _ = create_access_token(settings, uuid.uuid4())
    other = settings.model_copy(update={"jwt_audience": "someone-else"})
    with pytest.raises(TokenError):
        decode_access_token(other, token)
    forged = settings.model_copy(update={"jwt_secret": settings.jwt_secret.__class__("z" * 40)})
    with pytest.raises(TokenError):
        decode_access_token(forged, token)


def test_refresh_tokens_are_stored_hashed() -> None:
    token, digest = new_refresh_token()
    assert digest == hash_refresh_token(token)
    assert token not in digest
    assert len(digest) == 64


def test_redaction() -> None:
    text = (
        "Authorization: Bearer abc.def.ghi password=hunter2 "
        "mail jane.doe@ledgerline.example iban DE89 3704 0044 0532 0130 00"
    )
    out = redact(text)
    assert "abc.def.ghi" not in out
    assert "hunter2" not in out
    assert "jane.doe" not in out and "j***@ledgerline.example" in out
    assert "3704 0044" not in out


def test_production_requires_a_long_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="EXTRACT_JWT_SECRET"):
        Settings(environment="production", jwt_secret="short")


def test_cloud_provider_needs_a_key() -> None:
    with pytest.raises(ValidationError, match="ANTHROPIC_API_KEY"):
        Settings(llm_provider="anthropic", anthropic_api_key="  ")
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(llm_provider="openai")


def test_empty_compose_values_mean_unset() -> None:
    settings = Settings(llm_num_thread="", openai_api_key="")
    assert settings.llm_num_thread is None
    assert settings.openai_api_key is None
