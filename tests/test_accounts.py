"""Accounts, isolation between users, and bring-your-own-key connections."""

import json
import os
import sqlite3
from dataclasses import replace
from unittest.mock import AsyncMock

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
    assert client.get("/api/v1/auth/options").json() == {"signup": True, "first_account": False, "github": False, "local": False, "claude": False, "google": False}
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


def test_the_link_of_the_terminal_signs_in_once(monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import app

    monkeypatch.setenv("LOCAL_TOKEN", "a-long-secret")
    get_settings.cache_clear()
    with TestClient(app, follow_redirects=False) as c:
        assert "problem" in c.get("/api/v1/auth/open?token=wrong").headers["location"] and c.get("/api/v1/me").status_code == 401
        assert c.get("/api/v1/auth/open?token=a-long-secret").headers["location"] == "/" and c.get("/api/v1/me").json()["is_owner"]
        c.cookies.clear()
        assert c.post("/api/v1/auth/signup", json=LOGIN).status_code == 400  # nobody else becomes the owner
        assert c.get("/api/v1/auth/options", headers={"host": "evil.example"}).status_code == 403
        assert "problem" in c.get("/api/v1/auth/open?token=a-long-secret").headers["location"] and c.get("/api/v1/me").status_code == 401


def test_signing_in_with_github(monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import account
    from app.config import get_settings
    from app.main import app

    who = {"id": 7, "email": "new@example.com"}

    async def identity(settings, code):
        return who["id"], who["email"]

    monkeypatch.setattr(account, "github_identity", identity)
    with TestClient(app, follow_redirects=False) as c:
        assert c.get("/api/v1/auth/github").status_code == 404 and c.get("/api/v1/auth/options").json()["github"] is False
    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    with TestClient(app, follow_redirects=False) as c:

        def come_back(state=None):
            sent = c.get("/api/v1/auth/github").headers["location"]
            return c.get(f"/api/v1/auth/github/callback?code=x&state={state or sent.split('state=')[1]}").headers["location"]

        assert "problem" in come_back("forged") and c.get("/api/v1/me").status_code == 401
        assert come_back() == "/" and c.get("/api/v1/me").json()["email"] == "new@example.com"
        c.cookies.clear()
        who["email"] = "renamed@example.com"  # the same person, whatever the address is now
        assert come_back() == "/" and c.get("/api/v1/me").json()["email"] == "new@example.com"
        c.cookies.clear()
        who.update(id=8, email="new@example.com")  # an address alone does not open someone's account
        assert "already" in come_back() and c.get("/api/v1/me").status_code == 401


def test_a_claude_key_of_the_server(monkeypatch, tmp_path):
    from app.accounts import Accounts
    from app.config import Settings

    make = lambda **more: Accounts(Settings(_env_file=None, data_dir=str(tmp_path / str(len(more)) / more.get("anthropic_api_key", "x")[:12]), **more))  # noqa: E731
    for more in ({"anthropic_api_key": "sk-ant-abc"}, {"anthropic_api_key": "add-your-key-here", "use_anthropic_key": True}):
        store = make(**more)
        assert store.connections(store.sign_up("a@example.com", "long enough password")) == {}
    store = make(anthropic_api_key="sk-ant-abc", use_anthropic_key=True)
    owner, other = store.sign_up("a@example.com", "long enough password"), store.sign_up("b@example.com", "long enough password")
    found = store.connection(owner)
    assert (found.kind, found.model, found.api_key) == ("anthropic", "claude-opus-5-6", "sk-ant-abc") and store.connections(other) == {}


def test_signing_in_with_claude_and_google(monkeypatch):
    """The whole way, with a key of our own in place of theirs."""
    import time
    from urllib.parse import parse_qs, urlsplit

    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from fastapi.testclient import TestClient

    from app.api import signin
    from app.config import get_settings
    from app.main import app

    keys = {"claude": ec.generate_private_key(ec.SECP256R1()), "google": rsa.generate_private_key(65537, 2048)}
    say, seen = {}, {}
    monkeypatch.setattr(signin, "signing_key", lambda there, token: keys["claude" if there.name == "Claude" else "google"].public_key())

    async def exchange(there, body):
        who = "claude" if there.name == "Claude" else "google"
        seen.update(body)
        claims = {"iss": there.issuer, "aud": body["client_id"], "sub": f"{who}-1", "iat": time.time(), "exp": time.time() + 600, "nonce": seen["nonce"], "email": f"{who}@example.com", "email_verified": True, **say}
        return jwt.encode({k: v for k, v in claims.items() if v is not None}, say.get("key") or keys[who], algorithm=there.algorithm)

    monkeypatch.setattr(signin, "_exchange", exchange)
    with TestClient(app, follow_redirects=False) as c:
        assert c.get("/api/v1/auth/with/claude").status_code == 404 and c.get("/api/v1/auth/with/evil").status_code == 404
    for name in ("CLAUDE", "GOOGLE"):
        monkeypatch.setenv(f"{name}_CLIENT_ID", f"id-{name.lower()}")
        monkeypatch.setenv(f"{name}_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    with TestClient(app, follow_redirects=False) as c:

        def come_back(who="claude", iss="https://identity.anthropic.com/users", **change):
            sent = {k: v[0] for k, v in parse_qs(urlsplit(c.get(f"/api/v1/auth/with/{who}").headers["location"]).query).items()}
            seen.clear()
            seen["nonce"] = sent["nonce"]
            assert sent["code_challenge_method"] == "S256" and sent["redirect_uri"].endswith(f"/api/v1/auth/with/{who}/callback")
            query = {"code": "x", "state": sent["state"], **({"iss": iss} if iss else {}), **change}
            return c.get(f"/api/v1/auth/with/{who}/callback", params=query).headers["location"]

        inside = lambda: c.get("/api/v1/me").status_code == 200  # noqa: E731
        for wrong in ({"state": "forged"}, {"iss": "https://evil.example"}, {"iss": ""}, {"error": "access_denied"}, {"code": ""}):
            assert "problem" in come_back(**wrong) and not inside(), wrong
        for lie in ({"nonce": "other"}, {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": time.time() - 900}, {"sub": None}):
            say.clear()
            say.update(lie)
            assert "problem" in come_back() and not inside(), lie
        say.clear()
        say["email_verified"] = None  # an address nobody checked opens nothing
        assert "confirm" in come_back() and not inside()
        say.clear()
        assert come_back() == "/" and c.get("/api/v1/me").json()["email"] == "claude@example.com"
        assert seen["code_verifier"] and seen["client_secret"] == "secret"
        c.cookies.clear()
        assert come_back("google", iss="") == "/" and c.get("/api/v1/me").json()["email"] == "google@example.com"
        c.cookies.clear()
        say["email"] = "claude@example.com"  # the same address at another company is not the same person here
        say["sub"] = "google-2"
        assert "already" in come_back("google", iss="") and not inside()
        c.cookies.clear()
        say.clear()
        # An answer without the cookie of the browser that began it
        location = c.get("/api/v1/auth/with/claude").headers["location"]
        c.cookies.clear()
        assert "problem" in c.get("/api/v1/auth/with/claude/callback", params={"code": "x", "state": parse_qs(urlsplit(location).query)["state"][0], "iss": "https://identity.anthropic.com/users"}).headers["location"]
        for broken in ("W10=", "bnVsbA==", "%%%", "eyJ3aG8iOiJjbGF1ZGUiLCJzdGF0ZSI6InMifQ=="):  # a list, null, rubbish, half of it
            c.cookies.set("sdlc_signin", broken)
            assert "problem" in c.get("/api/v1/auth/with/claude/callback", params={"code": "x", "state": "s", "iss": "https://identity.anthropic.com/users"}).headers["location"]
            c.cookies.clear()
    monkeypatch.setenv("COOKIE_SECURE", "true")
    get_settings.cache_clear()
    with TestClient(app, follow_redirects=False, base_url="https://lab.example") as c:
        sent = c.get("/api/v1/auth/with/claude")
        assert sent.headers["set-cookie"].startswith("__Host-sdlc_signin=") and "Path=/;" in sent.headers["set-cookie"] and "Secure" in sent.headers["set-cookie"]
        assert "redirect_uri=https%3A%2F%2Flab.example" in sent.headers["location"]


@pytest.mark.parametrize("restore", [False, True])
def test_session_rechecks_provider_key(client, monkeypatch, restore):
    from app.coding.model import LLMClient, Reply
    from tests.test_sessions import wait

    used = []

    async def chat(self, *args):
        used.append(self.connection.api_key)
        return Reply(text="Done")

    monkeypatch.setattr(LLMClient, "list_models", AsyncMock(return_value=[]))
    monkeypatch.setattr(LLMClient, "_openai_chat", chat)
    manager = app.state.sessions
    store = manager.accounts
    store.save_credential(store.owner_id(), "groq", "first-key", {"model": "m"})
    url = "/api/v1/sessions"
    run = client.post(url, json={"task": "Say hi", "source": {"type": "empty"}, "provider": "groq", "mode": "plan"}).json()["id"]
    assert wait(client, run)["status"] == "completed" and used == ["first-key"]
    store.save_credential(store.owner_id(), "groq", "second-key", {"model": "m"})
    for disconnect in (False, True):
        if restore:
            client.portal.call(manager._live.pop(run).close)
        if disconnect:
            assert client.delete("/api/v1/connections/groq").status_code == 200
        client.post(f"{url}/{run}/messages", json={"text": "Again"})
        row = wait(client, run)
        assert used == ["first-key", "second-key"]
        if disconnect:
            assert row["status"] == "failed" and "Settings" in row["error"]


def test_project_instructions_and_trace_hide_keys(client, monkeypatch, tmp_path):
    from app.coding.model import LLMClient, Reply
    from tests.test_sessions import wait

    prompt, title, model = ["ghp_" + c * 36 for c in "abc"]
    seen = []

    async def chat(self, system, history, *args):
        seen.append(history[0]["content"])
        return Reply(text="Done")

    monkeypatch.setattr(LLMClient, "list_models", AsyncMock(return_value=[]))
    monkeypatch.setattr(LLMClient, "_openai_chat", chat)
    manager = app.state.sessions
    owner = manager.accounts.local_user()
    manager.accounts.save_credential(owner["id"], "groq", "test-key", {"model": model})
    monkeypatch.setattr(get_settings(), "workspace_allowed_roots", str(tmp_path))
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "AGENTS.md").write_text("Use this " + prompt)
    run = client.portal.call(manager.start, owner, title, {"type": "local", "path": str(folder)}, {"mode": "plan"}, "groq")
    assert wait(client, run)["status"] == "completed"
    assert "Use this [REDACTED SECRET]" in seen[0] and prompt not in seen[0]
    spans = json.dumps(manager.store.spans(run))
    assert title not in spans and model not in spans
