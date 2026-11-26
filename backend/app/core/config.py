"""Application settings.

Every value comes from an environment variable with the ``EXTRACT_`` prefix. Secrets can also
be read from a file: ``EXTRACT_JWT_SECRET_FILE=/run/secrets/jwt_secret`` sets
``EXTRACT_JWT_SECRET``.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SECRET_FIELDS = (
    "jwt_secret",
    "db_password",
    "openai_api_key",
    "anthropic_api_key",
    "erp_token",
    "webhook_secret",
)


def _read_secret_files(values: dict[str, Any]) -> dict[str, Any]:
    for name in _SECRET_FIELDS:
        path = os.environ.get(f"EXTRACT_{name.upper()}_FILE")
        if path and not values.get(name):
            values[name] = Path(path).read_text(encoding="utf-8").strip()
    return values


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EXTRACT_", extra="ignore")

    environment: Literal["development", "test", "production"] = "production"
    log_level: str = "INFO"
    enable_docs: bool = True

    # Database: the application connects as a non-owner role.
    db_host: str = "postgres"
    db_port: int = 5432
    db_name: str = "extraction"
    db_user: str = "extraction_app"
    db_password: SecretStr = SecretStr("")
    db_pool_size: int = 5

    # Authentication
    jwt_secret: SecretStr = SecretStr("")
    jwt_issuer: str = "document-extraction"
    jwt_audience: str = "extraction-api"
    access_token_minutes: int = Field(15, ge=1, le=120)
    refresh_token_days: int = Field(7, ge=1, le=90)
    trust_proxy_headers: bool = False
    cors_origins: list[str] = []

    # Document intake. Uploads are checked by content (magic bytes), never by the file name
    # or the client's Content-Type. Parsing happens in the worker, not in the API.
    storage_dir: str = "/data/documents"
    max_upload_bytes: int = Field(20 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    max_pages: int = Field(50, ge=1, le=1000)
    max_image_pixels: int = Field(40_000_000, ge=1_000_000, le=200_000_000)
    max_body_bytes: int = Field(64 * 1024, ge=1024, le=1024 * 1024)

    # Worker: a PostgreSQL job queue (FOR UPDATE SKIP LOCKED). Each document is parsed in a
    # child process with a memory and CPU-time limit and a wall-clock timeout.
    worker_poll_s: float = Field(1.0, ge=0.1, le=60)
    worker_lease_s: int = Field(1200, ge=30, le=7200)
    worker_max_attempts: int = Field(3, ge=1, le=20)
    worker_backoff_base_s: float = Field(5.0, ge=0.1, le=600)
    worker_backoff_cap_s: float = Field(300.0, ge=1, le=3600)
    worker_task_timeout_s: float = Field(120.0, ge=1, le=3600)
    worker_task_memory_mb: int = Field(1024, ge=128, le=16384)
    worker_heartbeat_file: str = "/tmp/worker-heartbeat"  # noqa: S108 - tmpfs in the container
    # Text reading (text layer, OCR) runs in the same kind of child process, with more time
    # and memory: Tesseract at 300 dpi.
    ocr_timeout_s: float = Field(300.0, ge=10, le=3600)
    ocr_memory_mb: int = Field(1280, ge=256, le=16384)
    ocr_languages: str = "eng+deu"
    # Page images (previews for review, input for image-reading models) live here; the worker
    # writes them, the API only reads them.
    derived_dir: str = "/data/derived"

    # Rate limits
    rate_limit_login_per_minute: int = 10
    rate_limit_upload_per_minute: int = 60

    # Model providers (used from phase 3 on). Requests to a shared Ollama must use the same
    # num_ctx / num_thread as its other clients, or Ollama reloads the model on every switch.
    llm_provider: Literal["ollama", "openai", "anthropic", "fixture"] = "ollama"
    llm_model: str = "llama3.1:8b"
    llm_timeout_s: float = 300.0
    llm_num_ctx: int = 8192
    llm_num_thread: int | None = None
    llm_temperature: float = 0.0
    llm_seed: int = 7
    llm_keep_alive: str = "30m"
    llm_max_output_tokens: int = Field(2800, ge=256, le=32768)
    # Document text the model may read in one request (estimated tokens). Longer documents are
    # read in page chunks: header and totals first, then the line items of each chunk.
    llm_max_input_tokens: int = Field(4200, ge=500, le=200_000)
    llm_attempts: int = Field(2, ge=1, le=5)
    # Optional prices (USD per million tokens) to report the cost of cloud models.
    llm_price_input_per_mtok: float | None = None
    llm_price_output_per_mtok: float | None = None
    ollama_base_url: str = "http://ollama:11434"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: SecretStr | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-sonnet-5-5"
    openai_model: str = "gpt-4.1-mini"
    anthropic_api_key: SecretStr | None = None

    # Review decision: critical values found on the page with a lower confidence than this go
    # to a person (chosen on the dev split with evals/calibrate.py).
    review_threshold: float = Field(0.9, ge=0.0, le=1.0)

    # Delivery of accepted documents. The ERP adapter speaks the NetSuite REST record API; the
    # bundled demo ERP implements the subset it uses. An empty webhook URL turns webhooks off.
    erp_provider: Literal["none", "netsuite"] = "none"
    erp_base_url: str = "http://demo-erp:8200"
    erp_token: SecretStr = SecretStr("")
    erp_timeout_s: float = Field(20.0, ge=1, le=300)
    # How often the worker refreshes the master data from the ERP (0: never).
    erp_sync_interval_s: int = Field(900, ge=0, le=86_400)
    webhook_url: str = ""
    webhook_secret: SecretStr = SecretStr("")

    # Data retention (CLI purge): documents older than this many days.
    retention_days: int = Field(365, ge=1, le=3650)

    @model_validator(mode="before")
    @classmethod
    def _load_secret_files(cls, data: Any) -> Any:
        return _read_secret_files(dict(data)) if isinstance(data, dict) else data

    @field_validator(
        "llm_num_thread",
        "openai_api_key",
        "anthropic_api_key",
        "llm_price_input_per_mtok",
        "llm_price_output_per_mtok",
        mode="before",
    )
    @classmethod
    def _empty_means_unset(cls, value: Any) -> Any:
        # Compose passes "${VAR:-}" through as an empty string when unset; an empty secret
        # file means "not configured".
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if self.environment == "production" and len(self.jwt_secret.get_secret_value()) < 32:
            raise ValueError("EXTRACT_JWT_SECRET must be at least 32 characters")
        if self.llm_provider == "openai" and not self.openai_api_key:
            raise ValueError("EXTRACT_OPENAI_API_KEY is required with the OpenAI provider")
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError("EXTRACT_ANTHROPIC_API_KEY is required with the Anthropic provider")
        return self

    @property
    def database_url(self) -> str:
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        ).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
