import io
import json
import tarfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from tests.streaming import FakeProvider

SHA = "a" * 40
REPO_FILES = {
    "README.md": "# Shop\n",
    "shop/__init__.py": "",
    "shop/cart.py": "def total(prices):\n    return sum(prices)\n",
    "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n",
}


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    """No test sees the developer's .env, credentials or run history."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SANDBOX", "bubblewrap")  # not a container image that happens to be here
    for name in ("GITHUB_API_URL", "CLICKUP_API_URL"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # never the real one
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


LOGIN = {"email": "ada@example.com", "password": "correct horse"}


@contextmanager
def signed_in(login=LOGIN):
    """A client for the app, signed in as `login`. The first account is the owner."""
    with TestClient(app) as c:
        if c.post("/api/v1/auth/login", json=login).status_code != 200:
            assert c.post("/api/v1/auth/signup", json=login).status_code == 201
        yield c


@pytest.fixture
def client():
    with signed_in() as c:
        yield c


class FakeServer:
    """Answers with `handler(method, path, headers, body) -> (status, headers, bytes)`."""

    def __init__(self, handler):
        self.requests, self.headers = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append((self.command, self.path, json.loads(body) if body else None))
                outer.headers.append(dict(self.headers))
                status, headers, data = handler(*outer.requests[-1][:2], self.headers, outer.requests[-1][2])
                self.send_response(status)
                for key, value in {**headers, "Content-Length": str(len(data))}.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = _serve

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()


def reply_json(value, status=200):
    return status, {"Content-Type": "application/json"}, json.dumps(value).encode()


class Calls(list):
    """A model reply that calls tools: a list of (name, arguments)."""


@pytest.fixture
def model_server(monkeypatch):
    """An OpenAI-compatible server. Put replies (dict, str or (status, error)) in `.replies`."""
    replies = []

    def handle(method, path, headers, body):
        if path.endswith("/models"):
            ids = {"test-model": 1, "text-embedding-9": 3, "newer-model": 2}
            return reply_json({"data": [{"id": i, "created": c} for i, c in ids.items()]})
        reply = replies.pop(0)
        if isinstance(reply, tuple):
            return reply_json({"error": {"message": reply[1], "type": "invalid_request_error"}}, reply[0])
        if isinstance(reply, Calls):
            message = {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                for i, (n, a) in enumerate(reply)
            ]}  # fmt: skip
        else:
            message = {"role": "assistant", "content": reply if isinstance(reply, str) else json.dumps(reply)}
        return reply_json(
            {
                "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
        )  # fmt: skip

    server = FakeServer(handle)
    server.replies = replies
    monkeypatch.setenv("OPENAI_BASE_URL", server.url + "/v1")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.stop()


def tarball(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, text in files.items():
            info = tarfile.TarInfo(f"acme-shop-{SHA[:7]}/{path}")
            info.size, info.mode = len(text.encode()), 0o644
            archive.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


@pytest.fixture
def github_server(monkeypatch):
    def handle(method, path, headers, body):
        if method == "POST":
            return reply_json({"sha": "b" * 40, "html_url": "https://github.com/acme/shop/pull/7"}, 201)
        return {
            "/user": lambda: reply_json({"login": "ada"}),
            "/repos/acme/shop": lambda: reply_json({"default_branch": "main"}),
            "/repos/acme/shop/commits/main": lambda: reply_json({"sha": SHA}),
            f"/repos/acme/shop/git/commits/{SHA}": lambda: reply_json({"tree": {"sha": "c" * 40}}),
            f"/repos/acme/shop/tarball/{SHA}": lambda: (
                200,
                {"Content-Type": "application/x-gzip"},
                tarball(REPO_FILES),
            ),
            "/repos/acme/shop/issues/12": lambda: reply_json(
                {"title": "Add discounts", "body": "Support a discount.", "state": "open"}
            ),
        }.get(path, lambda: reply_json({"message": "Not Found"}, 404))()

    server = FakeServer(handle)
    monkeypatch.setenv("GITHUB_API_URL", server.url)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.stop()


# ---- coding sessions ---------------------------------------------------------


@pytest.fixture
def provider():
    p = FakeProvider()
    yield p
    p.server.shutdown()


@pytest.fixture
def quick(request, monkeypatch):
    """Starting a language server takes about a second of CPU, so only tests marked `lsp` do it."""
    from app.coding import demo, lsp

    monkeypatch.setattr(demo, "PACE", 0)
    if "lsp" not in request.keywords:
        monkeypatch.setattr(lsp, "_find", lambda server: None)


@pytest.fixture
def coder(provider, tmp_path, monkeypatch, quick):
    """The owner, signed in, with a connected model and folders to work in."""
    monkeypatch.setenv("SANDBOX", "auto")
    monkeypatch.setenv("WORKSPACE_ALLOWED_ROOTS", str(tmp_path))
    get_settings.cache_clear()
    with signed_in() as c:
        body = {"base_url": provider.url + "/v1", "api_key": provider.key, "model": "fake-coder"}
        r = c.put("/api/v1/providers/custom", json=body)
        assert r.status_code == 200, r.text
        yield c


@pytest.fixture
def stranger(coder):
    """Someone else on the same server."""
    c = TestClient(app)
    c.portal = coder.portal  # sessions live on the event loop of the started app
    assert c.post("/api/v1/auth/signup", json={**LOGIN, "email": "bob@example.com"}).status_code == 201
    return c


@pytest.fixture
def project(tmp_path):
    """A small package with a bug and a failing test."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text(
        'def add(a: int, b: int) -> int:\n    """Add two numbers."""\n    return a - b\n\n\n'
        "def total(items: list[int]) -> int:\n    out = 0\n    for i in items:\n        out = add(out, i)\n    return out\n"
    )
    (root / "test_calc.py").write_text("from calc import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n")
    return str(root)
