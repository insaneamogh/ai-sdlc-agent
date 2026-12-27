"""Code that is not public: GitHub with a token, uploads, and sending work back."""

import base64
import io
import json
import subprocess
import zipfile

import httpx
import pytest

from app.coding import uploads
from app.coding.workspace import Workspace, WorkspaceError, _explain
from app.main import app
from app.services.github_service import GitHubService
from tests.conftest import FakeServer, reply_json
from tests.streaming import call
from tests.test_sessions import DONE, FIX, TEST, pytestmark, start, wait  # noqa: F401


def zipped(files, **attrs):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = attrs.get(name, 0o644) << 16
            z.writestr(info, text)
    return buffer.getvalue()


PROJECT = {
    "shop/calc.py": "def add(a, b):\n    return a - b\n",
    "shop/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    "shop/.env": "TOKEN=very-private-value\n",
    "shop/node_modules/x/index.js": "x",
    "shop/.git/config": "[core]\nfsmonitor = touch /tmp/owned\n",
    "__MACOSX/shop/._calc.py": "x",
}


def test_upload_fix_and_download(coder, provider, stranger):
    sent = coder.post("/api/v1/sessions/uploads", content=zipped(PROJECT))
    assert sent.status_code == 201 and sent.json()["files"] == 2 and sent.json()["left_out"] == ["shop/.env"]
    source = {"type": "upload", "id": sent.json()["id"], "name": "shop"}
    assert stranger.post("/api/v1/sessions", json={"task": "x", "source": source}).status_code == 400  # not theirs
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = coder.post("/api/v1/sessions", json={"task": "Fix add", "source": source}).json()["id"]
    r = wait(coder, run)
    assert r["result"]["outcome"] == "verified", r
    assert uploads.find(app.state.accounts.owner_id(), source["id"]) is None  # one copy is enough
    got = coder.get(f"/api/v1/sessions/{run}/code.zip")
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        assert sorted(z.namelist()) == ["calc.py", "test_calc.py"] and b"a + b" in z.read("calc.py")
    assert not list(app.state.sessions.workspace(run).dir.glob("download-*"))
    assert stranger.get(f"/api/v1/sessions/{run}/code.zip").status_code == 404


@pytest.mark.parametrize("files, why", [
    ({"../evil.py": "x"}, "unsafe"), ({"/etc/x": "x"}, "unsafe"), ({"a/..\\..\\x": "x"}, "unsafe"), ({"C:/x.py": "x"}, "unsafe"),
    ({"a/.env": "x"}, "no files"), ({}, "no files"),
])
def test_bad_uploads(coder, files, why):
    r = coder.post("/api/v1/sessions/uploads", content=zipped(files))
    assert r.status_code == 400 and why in r.json()["detail"]


def test_uploads_have_limits(coder, monkeypatch, tmp_path):
    assert "not a ZIP" in coder.post("/api/v1/sessions/uploads", content=b"hello").json()["detail"]
    monkeypatch.setattr(uploads, "MAX_UPLOAD", 100)
    assert "over" in coder.post("/api/v1/sessions/uploads", content=b"x" * 200).json()["detail"]
    monkeypatch.setattr(uploads, "MAX_UPLOAD", 10_000)
    monkeypatch.setattr(uploads, "MAX_TOTAL", 1000)
    assert "too much" in coder.post("/api/v1/sessions/uploads", content=zipped({"a.txt": "a" * 5000})).json()["detail"]
    for _ in range(uploads.KEEP + 2):
        assert coder.post("/api/v1/sessions/uploads", content=zipped({"a.txt": "a"})).status_code == 201
    assert len(list(uploads._folder(app.state.accounts.owner_id()).iterdir())) == uploads.KEEP
    # links could point anywhere on the server
    path = tmp_path / "links.zip"
    path.write_bytes(zipped({"p/link": "/etc/passwd", "p/run.sh": "echo"}, **{"p/link": 0o120777, "p/run.sh": 0o755}))
    uploads.unpack(path, tmp_path / "out")
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["run.sh"] and (tmp_path / "out/run.sh").stat().st_mode & 0o100


def test_the_token_reaches_git_but_not_its_arguments(tmp_path):
    seen = []

    def handle(method, path, headers, body):
        seen.append(headers.get("Authorization"))
        return reply_json({}, 401)
    server = FakeServer(handle)
    ws = Workspace(tmp_path)
    argv, options = ws._command(("ls-remote", f"{server.url}/acme/pay.git"), "ghp_secret", "github.com")
    assert "ghp_secret" not in " ".join(argv) and options["env"]["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    options["env"] |= {"GIT_ALLOW_PROTOCOL": "http", "GIT_CONFIG_KEY_0": f"http.{server.url}/.extraheader", "NO_PROXY": "*"}
    done = subprocess.run(argv, capture_output=True, text=True, **options)
    server.stop()
    assert base64.b64decode(seen[0].removeprefix("Basic ")).decode() == "x-access-token:ghp_secret"
    assert done.returncode and "no access" in _explain(done.stderr, "github.com", True)
    assert "connect GitHub" in _explain(done.stderr, "github.com") and "upload the folder" in _explain(done.stderr, "gitlab.com")


def github(monkeypatch, handler):
    real = GitHubService.__init__
    monkeypatch.setattr(GitHubService, "__init__", lambda self, settings: real(self, settings, httpx.MockTransport(handler)))


def test_access_is_checked_before_a_session_starts(coder, monkeypatch):
    answer = {}
    github(monkeypatch, lambda request: httpx.Response(**answer))
    body = {"task": "x", "source": {"type": "git", "url": "acme/pay"}}
    answer.update(status_code=404, json={})
    assert "If it is private, connect GitHub" in coder.post("/api/v1/sessions", json=body).json()["detail"]
    app.state.accounts.save_credential(app.state.accounts.owner_id(), "github", "ghp_test", {"login": "ada", "hint": "x"})
    assert "add the repository to the token" in coder.post("/api/v1/sessions", json=body).json()["detail"]
    answer.update(status_code=401)
    assert "expired" in coder.post("/api/v1/sessions", json=body).json()["detail"]
    answer.update(status_code=403, json={"message": "Resource protected by organization SAML enforcement."})
    assert "authorize it for acme" in coder.post("/api/v1/sessions", json=body).json()["detail"]
    assert coder.get("/api/v1/sessions").json() == []


def test_a_rate_limit_does_not_stop_a_session(coder, monkeypatch):
    github(monkeypatch, lambda request: httpx.Response(403, json={"message": "rate limit"}))
    monkeypatch.setattr(Workspace, "create", lambda *a: (_ for _ in ()).throw(WorkspaceError("reached the clone")))
    r = coder.post("/api/v1/sessions", json={"task": "x", "source": {"type": "git", "url": "acme/pay"}})
    assert r.status_code == 201 and wait(coder, r.json()["id"])["error"] == "reached the clone"


def test_connecting_lists_private_repositories(coder, monkeypatch):
    def handler(request):
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "ada"}, headers={"x-oauth-scopes": "public_repo, read:org"})
        if request.url.path == "/repos/acme/pay/branches":
            return httpx.Response(200, json=[{"name": "main"}, {"name": "next"}])
        page = int(request.url.params["page"])
        rows = [{"full_name": f"acme/r{page}-{i}", "private": i == 0, "default_branch": "main"} for i in range(100 if page == 1 else 3)]
        return httpx.Response(200, json=rows)
    assert coder.get("/api/v1/repositories").json() == []
    github(monkeypatch, handler)
    me = coder.put("/api/v1/connections/github", json={"token": "ghp_0123456789abcdef"}).json()
    assert me["github"]["private"] is False and "0123456789" not in json.dumps(me)
    found = coder.get("/api/v1/repositories").json()
    assert len(found) == 103 and found[0] == {"name": "acme/r1-0", "private": True, "branch": "main"}
    assert coder.get("/api/v1/repositories/branches?repo=acme/pay").json() == ["main", "next"]


def test_later_changes_go_to_the_same_pull_request(coder, provider, project, tmp_path, monkeypatch):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(coder, project)
    wait(coder, run)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    app.state.sessions.store.update(run, source={"type": "git", "url": "acme/pay", "ref": "main"})
    app.state.accounts.save_credential(app.state.accounts.owner_id(), "github", "ghp_test", {"login": "ada"})
    real_push, opened = Workspace.push_branch, []
    monkeypatch.setattr(Workspace, "push_branch", lambda self, b, t, repo, token: real_push(self, b, t, {**repo, "url": str(remote)}, token))

    async def open_pull(self, *a):
        opened.append(a)
        if len(opened) == 1:
            raise WorkspaceError("GitHub returned 403")
        return "https://github.com/acme/pay/pull/7"
    monkeypatch.setattr(GitHubService, "open_pull", open_pull)
    path = f"/api/v1/sessions/{run}/pull-request"
    assert coder.post(path, json={}).status_code == 400  # pushed, but the pull request was refused
    first = coder.post(path, json={}).json()  # so trying again must not fail on "nothing to commit"
    assert coder.post(path, json={}).status_code == 409
    provider.script = [call("write_file", path="NOTES.md", content="hello\n"), TEST, DONE]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Add notes"})
    r = wait(coder, run)
    assert r["result"]["unpushed"] and r["result"]["pull_request"] == first["url"]
    again = coder.post(path, json={"title": "Add notes"}).json()
    assert again == first and len(opened) == 2
    log = subprocess.run(["git", f"--git-dir={remote}", "log", "--format=%s", first["branch"]], capture_output=True, text=True).stdout
    assert log.startswith("Add notes\n") and coder.get(f"/api/v1/sessions/{run}").json()["result"]["unpushed"] is False
