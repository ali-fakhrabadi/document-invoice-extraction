"""Integration fixtures: a real PostgreSQL test database, migrated by Alembic as its owner.

The application connects as the non-owner role (EXTRACT_DB_USER, normally ``extraction_app``),
so missing grants fail here as they would in production.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL

BACKEND = Path(__file__).resolve().parents[2]
APP_TABLES = (
    "audit_events, corrections, master_records, jobs, extractions, page_texts, document_pages, "
    "documents, refresh_tokens, users, rate_limit_buckets"
)
PASSWORD = "integration-password-1"


def _secret(name: str) -> str:
    path = os.environ.get(f"{name}_FILE")
    return Path(path).read_text().strip() if path else os.environ.get(name, "")


def admin_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        username=os.environ.get("EXTRACT_DB_ADMIN_USER", "extraction_owner"),
        password=_secret("EXTRACT_DB_ADMIN_PASSWORD"),
        host=os.environ.get("EXTRACT_DB_HOST", "postgres"),
        port=int(os.environ.get("EXTRACT_DB_PORT", "5432")),
        database=os.environ.get("EXTRACT_DB_NAME", "extraction_test"),
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.path).replace("\\", "/"):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def admin_engine() -> Iterator[Engine]:
    from alembic.config import Config

    from alembic import command

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")
    engine = create_engine(admin_url())
    yield engine
    engine.dispose()


def _reset_caches() -> None:
    from app.core.config import get_settings
    from app.db.session import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_sessionmaker.cache_clear()
    get_engine.cache_clear()


@pytest.fixture
def clean_db(admin_engine: Engine) -> Iterator[Engine]:
    _reset_caches()
    storage_dir = Path(os.environ["EXTRACT_STORAGE_DIR"])
    shutil.rmtree(storage_dir, ignore_errors=True)
    storage_dir.mkdir(parents=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {APP_TABLES} RESTART IDENTITY CASCADE"))
        conn.execute(text("ALTER SEQUENCE document_reference_seq RESTART WITH 1001"))
    yield admin_engine
    from app.db.session import get_engine

    get_engine().dispose()
    _reset_caches()


@pytest.fixture
def api(clean_db: Engine) -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as client:
        yield client


@pytest.fixture
def make_user(clean_db: Engine) -> Callable[[str, str], str]:
    from app.db.models import Role
    from app.db.session import session_scope
    from app.services import auth

    def _make(email: str, role: str) -> str:
        with session_scope() as db:
            auth.create_user(db, email, PASSWORD, Role(role))
        return email

    return _make


def login(api: TestClient, email: str) -> dict[str, str]:
    response = api.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def reviewer(api: TestClient, make_user: Callable[[str, str], str]) -> dict[str, str]:
    return login(api, make_user("rita@ledgerline.example", "reviewer"))


@pytest.fixture
def viewer(api: TestClient, make_user: Callable[[str, str], str]) -> dict[str, str]:
    return login(api, make_user("victor@ledgerline.example", "viewer"))


@pytest.fixture
def admin(api: TestClient, make_user: Callable[[str, str], str]) -> dict[str, str]:
    return login(api, make_user("ada@ledgerline.example", "admin"))


def upload(
    api: TestClient,
    headers: dict[str, str],
    data: bytes,
    filename: str = "invoice.pdf",
    content_type: str = "application/pdf",
) -> tuple[int, dict[str, object]]:
    response = api.post(
        "/api/v1/documents", headers=headers, files={"file": (filename, data, content_type)}
    )
    return response.status_code, response.json()
