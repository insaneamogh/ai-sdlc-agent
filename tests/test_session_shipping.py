"""Leaving the building: trace export and pull requests."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from app.coding import trace
from app.main import app
from app.coding.workspace import Workspace
from tests.streaming import call
from tests.test_sessions import DONE, FIX, TEST, pytestmark, start, wait  # noqa: F401


def test_otlp_export_has_structure_but_no_content(coder, provider, project, monkeypatch):
    got = []

    class Collector(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append((self.path, self.headers.get("x-team"), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
    srv = HTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(trace.get_settings(), "otel_exporter_otlp_endpoint", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setattr(trace.get_settings(), "otel_exporter_otlp_headers", "x-team=dev")
    provider.script = [call("read_file", path="calc.py"), call("finish", summary="it subtracts")]
    run = start(coder, project)
    wait(coder, run)
    for _ in range(100):
        if got:
            break
        threading.Event().wait(0.05)
    srv.shutdown()
    path, team, body = got[0]
    spans = body["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert path == "/v1/traces" and team == "dev" and {s["traceId"] for s in spans} == {run}
    root = next(s for s in spans if s["name"] == "agent run")
    assert len(run) == 32 and len(root["spanId"]) == 16 and all(s.get("parentSpanId") == root["spanId"] for s in spans if s is not root)
    assert "return a - b" not in json.dumps(body) and "Fix total" not in json.dumps(body)


@pytest.mark.asyncio
async def test_pull_request(coder, provider, project, tmp_path, monkeypatch):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(coder, project)
    wait(coder, run)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    # as if it had started from GitHub
    app.state.sessions.store.update(run, source={"type": "git", "url": "acme/pay", "ref": ""})
    assert "Connect GitHub" in coder.post(f"/api/v1/sessions/{run}/pull-request", json={}).json()["detail"]
    owner = app.state.accounts.owner_id()
    app.state.accounts.save_credential(owner, "github", "ghp_test", {"login": "ada"})
    real_push, real_client, sent = Workspace.push_branch, httpx.AsyncClient, []

    async def push(self, branch, title, repo, token):
        await real_push(self, branch, title, {**repo, "url": str(remote)}, token)

    def github(request):
        if request.method == "GET":
            return httpx.Response(200, json={"default_branch": "main"})
        sent.append(json.loads(request.content))
        return httpx.Response(201, json={"html_url": "https://github.com/acme/pay/pull/7"})
    monkeypatch.setattr(Workspace, "push_branch", push)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(**{**kw, "transport": httpx.MockTransport(github)}))
    r = coder.post(f"/api/v1/sessions/{run}/pull-request", json={"title": "Fix add"})
    assert r.status_code == 201, r.text
    branch = r.json()["branch"]
    shown = subprocess.run(["git", f"--git-dir={remote}", "show", branch], capture_output=True, text=True, check=True).stdout
    assert "+    return a + b" in shown and "Fix add" in shown
    assert sent[0]["base"] == "main" and "python -m pytest -q" in sent[0]["body"]
    assert coder.post(f"/api/v1/sessions/{run}/pull-request", json={}).status_code == 409
