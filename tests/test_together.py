"""Where coding sessions meet the rest of the app: one owner, one set of keys, connectors and the macOS sandbox."""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.accounts import Accounts
from app.config import Settings, get_settings
from app.main import app
from app.services import sandbox
from app.services.sandbox import execution_mode, run_command, seatbelt_available
from tests.conftest import LOGIN, signed_in
from tests.streaming import call
from tests.test_mcp import TOOLS, mcp  # noqa: F401
from tests.test_sessions import CAN_RUN, DONE, FIX, TEST, start, wait

needs_sandbox = pytest.mark.skipif(not CAN_RUN, reason="no sandbox on this machine")
mac_only = pytest.mark.skipif(not seatbelt_available(), reason="macOS only")


def test_the_first_account_takes_over_from_the_terminal():
    accounts = Accounts(get_settings())
    owner = accounts.local_user()
    accounts.save_credential(owner["id"], "groq", "gsk_secret", {"model": "m", "hint": ""})
    assert accounts.is_empty and accounts.local_user()["id"] == owner["id"]
    with pytest.raises(Exception, match="wrong"):
        accounts.sign_in("terminal@localhost", "")
    accounts.close()
    with signed_in() as c:  # signing up in the browser: the same person, with the key from the terminal
        assert c.get("/api/v1/me").json()["is_owner"] and "groq" in c.get("/api/v1/me").json()["providers"]
        assert app.state.accounts.local_user()["email"] == LOGIN["email"]
        other = TestClient(app).post("/api/v1/auth/signup", json={**LOGIN, "email": "bob@example.com"}).json()
        assert not other["is_owner"] and not other["providers"]


@needs_sandbox
def test_others_get_no_folders_and_no_network(coder, stranger, provider, project):
    mine, theirs = (c.get("/api/v1/sessions/capabilities").json() for c in (coder, stranger))
    assert mine["local_folders"] and mine["network"] == "ask"
    assert theirs["local_folders"] == [] and theirs["network"] == "off"
    r = stranger.post("/api/v1/sessions", json={"task": "x", "source": {"type": "local", "path": project}})
    assert r.status_code == 400 and "turned off" in r.json()["detail"]


@needs_sandbox
def test_sessions_can_use_connectors(coder, provider, project, mcp):  # noqa: F811
    tool = TOOLS[0]["name"]
    r = coder.put("/api/v1/mcp", json={"name": "Docs", "url": mcp.url + "/mcp", "token": "secret-key", "tools": [tool]})
    assert r.status_code == 200, r.text
    provider.script = [lambda body: call(next(t["function"]["name"] for t in body["tools"] if t["function"]["name"].startswith("docs__")), q="sum"),
                       call("finish", summary="ok")]
    session = start(coder, project)
    wait(coder, session)
    results = [m for m in provider.requests[-1]["messages"] if m["role"] == "tool"]
    assert results[0]["content"] == "Use sum()"

    provider.script = [lambda body: call(next(t["function"]["name"] for t in body["tools"] if t["function"]["name"].startswith("docs__")), q="sum"),
                       call("finish", summary="ok")]
    session = start(coder, project, permission="edits")
    wait(coder, session, ("waiting",))
    asked = [e for e in app.state.sessions.store.events(session) if e["type"] == "approval"][-1]["data"]
    assert asked["kind"] == "connector" and asked["text"].startswith("docs__")
    coder.post(f"/api/v1/sessions/{session}/approvals/{asked['id']}", json={"allowed": False})
    wait(coder, session)
    assert len(mcp.calls) == 1


@needs_sandbox
def test_the_shared_graph_is_only_offered_when_set_up(coder, provider, project, tmp_path):
    stub = tmp_path / "spannercg"
    stub.write_text('#!/bin/sh\necho "args: $*"\n')
    stub.chmod(0o755)
    provider.script = [call("finish", summary="x")]
    wait(coder, start(coder, project))
    assert "team_graph" not in json.dumps(provider.requests[-1]["tools"])
    app.state.accounts.settings.spannercg_command = str(stub)
    provider.script = [call("team_graph", query="--path / x", repo="acme/pay"), call("team_graph", query="x", repo="--evil"), call("finish", summary="x")]
    wait(coder, start(coder, project))
    sent = json.dumps(provider.requests[-1]["messages"])
    assert "args: explore --repo acme/pay -- --path / x" in sent and "must look like owner/name" in sent


@needs_sandbox
def test_sessions_and_runs_do_not_mix(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    session = start(coder, project)
    wait(coder, session)
    assert coder.get("/api/v1/runs").json() == [] and len(coder.get("/api/v1/sessions").json()) == 1
    assert coder.get(f"/api/v1/runs/{session}").status_code == 404


@mac_only
def test_ticket_runs_have_a_sandbox_on_a_mac(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, sandbox="auto")
    assert execution_mode(settings) == "sandbox"
    private = Path(settings.data_dir)
    outside = tmp_path / "outside"
    work = tmp_path / "work"
    work.mkdir()
    (work / "test_it.py").write_text(
        "import os, pathlib, socket, pytest\n\n\n"
        "def test_inside(tmp_path):\n    (tmp_path / 'a').write_text('x')\n    pathlib.Path('here').write_text('x')\n\n\n"
        f"def test_outside():\n    with pytest.raises(PermissionError):\n        pathlib.Path({str(outside)!r}).write_text('x')\n"
        f"    with pytest.raises(PermissionError):\n        os.listdir({str(Path.home())!r})\n\n\n"
        "def test_network():\n    with pytest.raises(OSError):\n        socket.create_connection(('1.1.1.1', 443), 3)\n"
    )
    code, output = run_command(["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_it.py"], work, 60, "sandbox")
    assert code == 0, output
    assert not outside.exists() and not private.joinpath("x").exists()
    assert sys.platform == "darwin" and sandbox.available() is False
