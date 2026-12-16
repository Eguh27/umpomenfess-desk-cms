"""Tests untuk autentikasi admin Desk CMS, keamanan deploy, dan entrypoint main.py."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth import MAX_LOGIN_FAILURES, hash_password
from backend.app import create_app
from backend.config import Settings
from tests.test_api import FakeGraph, FakePrivate, FakeRepo


def _client_with_settings(settings: Settings, base_url: str = "http://127.0.0.1:8789") -> TestClient:
    app = create_app(
        settings,
        repo=FakeRepo(),
        graph=FakeGraph(),
        private=FakePrivate(),
        prewarm=False,
    )
    return TestClient(app, base_url=base_url)


def _default_settings(**overrides) -> Settings:
    data = dict(
        database_url="",
        ig_user_id="178414",
        ig_access_token="tok",
        ig_graph_base="https://graph.instagram.com/v21.0",
        ig_sessionid="",
        gh_pat="",
        gh_repo="Eguh27/workers",
        session_file=Path("/tmp/s.json"),
        port=8789,
        admin_username="admin",
        admin_password="secret-pass",
        session_secret="signing-secret-32-chars-minimum",
    )
    data.update(overrides)
    return Settings(**data)


def test_unauthenticated_api_blocked_while_health_and_session_public():
    client = _client_with_settings(_default_settings())

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"ok": True}

    session = client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json() == {
        "authenticated": False,
        "username": None,
        "authConfigured": True,
        "user": None,
    }

    for endpoint in ("/api/overview", "/api/status", "/api/moderation", "/api/waiting", "/api/ig/media"):
        res = client.get(endpoint)
        assert res.status_code == 401
        assert res.json().get("authRequired") is True


def test_login_logout_flow_http_and_https_cookies():
    client = _client_with_settings(_default_settings())

    bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    ok = client.post("/api/auth/login", json={"username": "admin", "password": "secret-pass"})
    assert ok.status_code == 200
    ok_body = ok.json()
    assert ok_body["ok"] is True
    assert ok_body["username"] == "admin"
    assert ok_body["user"]["role"] == "super_admin"
    assert ok_body["user"]["source"] == "env"
    assert "desk_session=" in ok.headers.get("set-cookie", "")

    status = client.get("/api/status")
    assert status.status_code == 200
    assert status.json()["db"] is True

    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    assert out.headers.get("clear-site-data") == '"cookies", "storage", "cache"'

    after_logout = client.get("/api/status")
    assert after_logout.status_code == 401

    # Deployed HTTPS host uses __Host- prefix + Secure + HSTS
    https_client = _client_with_settings(_default_settings(), base_url="https://desk.example.com")
    ok_https = https_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "secret-pass"},
        headers={"X-Forwarded-Proto": "https", "Origin": "https://desk.example.com"},
    )
    assert ok_https.status_code == 200
    set_cookie = ok_https.headers.get("set-cookie", "")
    assert "__Host-desk_session=" in set_cookie
    assert "Secure" in set_cookie
    assert "strict-transport-security" in {k.lower() for k in ok_https.headers.keys()}

    assert https_client.get("/api/status", headers={"X-Forwarded-Proto": "https"}).status_code == 200


def test_login_with_scrypt_password_hash():
    hashed = hash_password("sandi-kuat-123")
    client = _client_with_settings(_default_settings(admin_password="", admin_password_hash=hashed))

    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    res = client.post("/api/auth/login", json={"username": "admin", "password": "sandi-kuat-123"})
    assert res.status_code == 200


def test_login_rate_limit():
    client = _client_with_settings(_default_settings())
    for _ in range(MAX_LOGIN_FAILURES):
        res = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert res.status_code == 401

    blocked = client.post("/api/auth/login", json={"username": "admin", "password": "secret-pass"})
    assert blocked.status_code == 429
    assert int(blocked.headers.get("retry-after", "0")) >= 1


def test_fail_closed_when_unconfigured_on_public_host():
    client = _client_with_settings(
        _default_settings(admin_password="", admin_password_hash=""),
        base_url="https://desk.example.com",
    )
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 503
    assert client.get("/api/auth/session").status_code == 503
    assert client.post("/api/auth/login", json={"username": "admin", "password": "x"}).status_code == 503


def test_main_entrypoint_exists_and_run_sh_removed():
    import main as app_main

    root = Path(__file__).resolve().parent.parent
    assert hasattr(app_main, "app")
    assert hasattr(app_main, "main")
    assert not (root / "run.sh").exists()
