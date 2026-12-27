"""Accounts, isolation between users, and bring-your-own-key connections."""

import json
import os
import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.llm.providers import PROVIDERS
from app.main import app
from tests.conftest import LOGIN, signed_in

BOB = {"email": "bob@example.com", "password": "another long one"}


def test_everything_needs_a_session(client):
    with TestClient(app) as anonymous:
        for path in ("me", "runs", "tickets", "runs/x", "runs/x/trace", "workflow/diagram"):
            assert anonymous.get(f"/api/v1/{path}").status_code == 401
        assert anonymous.post("/api/v1/analyze", json={"ticket_id": "PROJ-125"}).status_code == 401
        assert anonymous.put("/api/v1/providers/openai", json={"api_key": "x"}).status_code == 401


def test_sign_up_sign_in_and_out(client):
    cookie = client.cookies["sdlc_session"]
    assert client.get("/api/v1/auth/options").json() == {"signup": True, "first_account": False}
    assert client.post("/api/v1/auth/signup", json=LOGIN).status_code == 409
    assert client.post("/api/v1/auth/signup", json={**BOB, "password": "short"}).status_code == 400
    assert client.post("/api/v1/auth/logout").status_code == 204
    client.cookies.set("sdlc_session", cookie)
    assert client.get("/api/v1/me").status_code == 401  # ended on the server too
    response = client.post("/api/v1/auth/login", json=LOGIN)
    assert "HttpOnly" in response.headers["set-cookie"] and "SameSite=lax" in response.headers["set-cookie"]


def test_passwords_are_throttled_and_changeable(client):
    wrong = {**LOGIN, "password": "not the password"}
    assert client.post("/api/v1/me/password", json={"current": "nope", "new": "a new password"}).status_code == 401
    change = {"current": LOGIN["password"], "new": "a new password"}
    old = client.cookies["sdlc_session"]
    assert client.post("/api/v1/me/password", json=change).status_code == 200
    assert client.cookies["sdlc_session"] != old and client.get("/api/v1/me").status_code == 200
    codes = [client.post("/api/v1/auth/login", json=wrong).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_sign_up_can_be_closed(monkeypatch):
    monkeypatch.setenv("ALLOW_SIGNUP", "false")
    with signed_in() as client:  # the first account is always possible
        assert client.post("/api/v1/auth/signup", json=BOB).status_code == 400


def test_users_cannot_see_each_others_runs(client):
    run_id = client.post("/api/v1/analyze", json={"ticket_id": "PROJ-125"}).json()["request_id"]
    client.post("/api/v1/auth/logout")
    me = client.post("/api/v1/auth/signup", json=BOB).json()
    assert me["is_owner"] is False
    assert client.get("/api/v1/runs").json() == []
    for path in ("", "/events", "/trace", "/trace/1", "/patch"):
        assert client.get(f"/api/v1/runs/{run_id}{path}").status_code == 404
    for path in ("cancel", "pull-request"):
        assert client.post(f"/api/v1/runs/{run_id}/{path}").status_code == 404
    assert client.post("/api/v1/workflow/resume", json={"thread_id": run_id}).status_code == 404


def test_server_credentials_are_for_the_owner(monkeypatch, model_server):
    monkeypatch.setenv("GITHUB_TOKEN", "server-token")
    monkeypatch.setenv("ENABLE_PR_CREATION", "true")
    with signed_in() as client:
        me = client.get("/api/v1/me").json()
        assert me["default_provider"] == "server" and me["can_create_pull_requests"]
        me = client.post("/api/v1/auth/signup", json=BOB).json()
        assert (me["default_provider"], me["github"], me["can_create_pull_requests"]) == ("demo", None, False)
        body = {"ticket_id": "PROJ-125", "provider": "server"}
        assert client.post("/api/v1/runs", json=body).status_code == 409


def test_connecting_a_provider(client, model_server, monkeypatch, tmp_path):
    monkeypatch.setitem(PROVIDERS, "groq", replace(PROVIDERS["groq"], base_url=model_server.url + "/v1"))
    key = "gsk_very_secret_value"
    found = client.post("/api/v1/providers/groq/models", json={"api_key": key}).json()
    assert found == {"models": ["newer-model", "test-model"], "suggested": "newer-model"}  # no embeddings
    model_server.replies += [(401, "bad key")]
    body = {"api_key": key, "model": "test-model"}
    assert client.put("/api/v1/providers/groq", json=body).status_code == 502
    assert "groq" not in client.get("/api/v1/me").json()["providers"]  # a bad key is not stored
    model_server.replies += ["OK"]
    response = client.put("/api/v1/providers/groq", json=body)
    assert response.json()["providers"]["groq"] == {"name": "Groq", "model": "test-model", "hint": "…alue"}
    assert key not in response.text

    model_server.replies += ["OK"]  # another model, with the stored key
    assert client.put("/api/v1/providers/groq", json={"model": "newer-model"}).status_code == 200
    stored = b"".join(p.read_bytes() for p in (tmp_path / "data").iterdir())
    assert key.encode() not in stored
    assert client.delete("/api/v1/connections/groq").json()["providers"].get("groq") is None
    assert client.delete("/api/v1/connections/groq").status_code == 404


def test_stored_keys_do_not_follow_a_changed_address(client, model_server):
    model_server.replies += ["OK"]
    body = {"base_url": model_server.url + "/v1", "api_key": "secret-key-1234", "model": "m"}
    assert client.put("/api/v1/providers/custom", json=body).status_code == 200
    model_server.replies += ["OK"]
    client.put("/api/v1/providers/custom", json={"base_url": model_server.url + "/other/v1", "model": "m"})
    keys = [h.get("Authorization") for h in model_server.headers]
    assert keys == ["Bearer secret-key-1234", "Bearer not-needed"]


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:1/v1", "https://127.0.0.1/v1", "https://169.254.169.254/x", "https://localhost/v1", "file:///etc/passwd"]
)  # fmt: skip
def test_only_the_owner_reaches_private_addresses(client, url):
    client.post("/api/v1/auth/signup", json=BOB)
    for method, path, body in (
        ("POST", "providers/custom/models", {"base_url": url}),
        ("PUT", "connections/jira", {"url": url, "token": "t"}),
    ):
        response = client.request(method, f"/api/v1/{path}", json=body)
        assert response.status_code == 400, response.text


def test_github_connection_enables_pull_requests(github_server, client):
    assert client.get("/api/v1/me").json()["can_create_pull_requests"] is False
    me = client.put("/api/v1/connections/github", json={"token": "ghp_0123456789abcdef"}).json()
    assert (me["github"], me["can_create_pull_requests"]) == ({"login": "ada", "private": None, "hint": "…cdef"}, True)


def test_runs_from_before_accounts_go_to_the_owner(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    state = {"ticket": {"ticket_id": "OLD-1"}, "action": "full_pipeline", "files": [], "repairs": []}
    record = {
        "id": "old", "status": "failed", "provider": "openai", "model": "gpt-4o", "started_at": "2025-01-01T00:00:00+00:00",
        "completed_at": None, "error": "x", "steps": [], "model_calls": [], "pull_request_url": None, "state": state,
    }  # fmt: skip
    with sqlite3.connect(folder / "runs.db") as db:
        db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT, status TEXT, record TEXT)")
        db.execute("INSERT INTO runs VALUES ('old', '2025', 'failed', ?)", (json.dumps(record),))
    db.close()
    with signed_in() as client:
        assert client.get("/api/v1/runs").json()[0]["ticket_id"] == "OLD-1"
        assert client.post("/api/v1/workflow/resume", json={"thread_id": "old"}).status_code == 409


def test_files_with_secrets_are_private(client):
    folder = get_settings().data_dir
    for name in ("secret.key", "accounts.db"):
        assert os.stat(f"{folder}/{name}").st_mode & 0o077 == 0
