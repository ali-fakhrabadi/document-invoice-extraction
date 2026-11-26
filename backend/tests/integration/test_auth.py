from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.integration.conftest import PASSWORD


def test_login_me_refresh_logout(api: TestClient, make_user: Callable[[str, str], str]) -> None:
    make_user("rita@ledgerline.example", "reviewer")
    tokens = api.post(
        "/api/v1/auth/login", json={"email": "Rita@Ledgerline.example", "password": PASSWORD}
    ).json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    me = api.get("/api/v1/me", headers=headers).json()
    assert me["email"] == "rita@ledgerline.example"
    assert me["role"] == "reviewer"

    rotated = api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert rotated.status_code == 200
    new = rotated.json()
    assert new["refresh_token"] != tokens["refresh_token"]

    # Reusing the rotated token revokes the whole family, including the new one.
    reuse = api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert reuse.status_code == 401
    again = api.post("/api/v1/auth/refresh", json={"refresh_token": new["refresh_token"]})
    assert again.status_code == 401


def test_bad_credentials_are_generic(api: TestClient, make_user: Callable[[str, str], str]) -> None:
    make_user("rita@ledgerline.example", "reviewer")
    wrong = api.post(
        "/api/v1/auth/login", json={"email": "rita@ledgerline.example", "password": "nope-nope"}
    )
    unknown = api.post(
        "/api/v1/auth/login", json={"email": "nobody@ledgerline.example", "password": "nope-nope"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_requests_without_a_valid_token(api: TestClient) -> None:
    assert api.get("/api/v1/documents").status_code == 401
    bad = api.get("/api/v1/documents", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401
    assert bad.headers["WWW-Authenticate"] == "Bearer"


def test_deactivated_user_is_refused_at_once(
    api: TestClient, reviewer: dict[str, str], clean_db: Engine
) -> None:
    assert api.get("/api/v1/me", headers=reviewer).status_code == 200
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false"))
    assert api.get("/api/v1/me", headers=reviewer).status_code == 401


def test_role_checks_are_audited(api: TestClient, viewer: dict[str, str], clean_db: Engine) -> None:
    from tests.helpers import make_pdf
    from tests.integration.conftest import upload

    status, body = upload(api, viewer, make_pdf(["x"]))
    assert status == 403
    assert body["error"]["code"] == "forbidden"
    with clean_db.connect() as conn:
        actions = conn.execute(text("SELECT action, outcome FROM audit_events")).all()
    assert ("authz.denied", "denied") in [tuple(a) for a in actions]
