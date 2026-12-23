from sqlalchemy import select

from app.api import accounts
from app.config import get_settings
from app.db import credentials, engine
from app.llm.catalog import check_endpoint
from app.security import RateLimiter, redact
import pytest
from fastapi import HTTPException


def test_everything_but_health_needs_a_login(server):
    server.cookies.clear()
    assert server.get("/api/v1/health").status_code == 200
    for path in ("/keys", "/runs", "/capabilities", "/config/check", "/tickets/A-1"):
        assert server.get(f"/api/v1{path}").status_code == 401, path
    assert server.post("/api/v1/analyze", json={"ticket_id": "A-1"}).status_code == 401
    assert server.post("/api/v1/github/file", json={"repo": "a/b", "path": "c"}).status_code == 401


def test_sign_up_sign_in_sign_out(client):
    email = client.get("/api/v1/auth/me").json()["email"]
    assert client.post("/api/v1/auth/signup", json={"email": email.upper(), "password": "correct horse battery"}).status_code == 409
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong password!"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "correct horse battery"})
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()


def test_short_password_is_refused(client):
    assert client.post("/api/v1/auth/signup", json={"email": "x@example.com", "password": "short"}).status_code == 422


def test_key_is_checked_encrypted_and_never_returned(keyed, provider):
    listed = keyed.get("/api/v1/keys")
    assert provider.key not in listed.text and listed.json()["keys"][0]["hint"] == "...7890"
    with engine().connect() as c:
        row = c.execute(select(credentials).where(credentials.c.id == keyed.key["id"])).first()
    assert provider.key not in row.secret_enc and len(row.secret_enc) > 60
    assert [m["id"] for m in keyed.key["models"]] == ["fake-coder"]  # embedding models are filtered out


def test_rejected_key_is_not_saved(client, provider):
    r = client.post("/api/v1/keys", json={"provider": "custom", "base_url": provider.url + "/v1", "secret": "sk-wrong-wrong-wrong"})
    assert r.status_code == 422 and "rejected" in r.json()["detail"]
    assert client.get("/api/v1/keys").json()["keys"] == []


def test_keys_belong_to_one_user(keyed, new_client):
    other, key = new_client(), keyed.key["id"]
    assert other.get("/api/v1/keys").json()["keys"] == []
    assert other.delete(f"/api/v1/keys/{key}").status_code == 404
    assert other.get(f"/api/v1/keys/{key}/models").status_code == 409
    assert other.post("/api/v1/runs", json={"task": "x", "source": {"type": "empty"}, "credential_id": key, "model": "m"}).status_code == 409


def test_private_addresses_are_blocked_in_production(monkeypatch):
    assert check_endpoint("http://localhost:11434/v1/") == "http://localhost:11434/v1"
    monkeypatch.setattr(get_settings(), "app_env", "production")
    for url in ("http://localhost:11434", "https://127.0.0.1/v1", "https://169.254.169.254/latest", "https://[::1]/v1", "https://10.0.0.5/v1"):
        with pytest.raises(ValueError):
            check_endpoint(url)


def test_guessing_is_rate_limited():
    limit = RateLimiter(2, 60)
    limit.check("a"), limit.check("a"), limit.check("b")
    with pytest.raises(HTTPException):
        limit.check("a")
    assert accounts._by_email.limit < 20


def test_redaction():
    text = redact("key sk-abcdefghijklmnopqrstuvwx and mysecretvalue and ghp_abcdefghijklmnopqrstuvwxyz", ["mysecretvalue"])
    assert text == "key [redacted] and [redacted] and [redacted]"
