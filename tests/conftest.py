import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app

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
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class FakeServer:
    """Answers with `handler(method, path, headers, body) -> (status, headers, bytes)`."""

    def __init__(self, handler):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append((self.command, self.path, json.loads(body) if body else None))
                status, headers, data = handler(*outer.requests[-1][:2], self.headers, outer.requests[-1][2])
                self.send_response(status)
                for key, value in {**headers, "Content-Length": str(len(data))}.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _serve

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


@pytest.fixture
def model_server(monkeypatch):
    """An OpenAI-compatible server. Put replies (dict, str or (status, error)) in `.replies`."""
    replies = []

    def handle(method, path, headers, body):
        reply = replies.pop(0)
        if isinstance(reply, tuple):
            return reply_json({"error": {"message": reply[1], "type": "invalid_request_error"}}, reply[0])
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return reply_json(
            {
                "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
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
            "/repos/acme/shop": lambda: reply_json({"default_branch": "main"}),
            "/repos/acme/shop/commits/main": lambda: reply_json({"sha": SHA}),
            f"/repos/acme/shop/git/commits/{SHA}": lambda: reply_json({"tree": {"sha": "c" * 40}}),
            f"/repos/acme/shop/tarball/{SHA}": lambda: (200, {"Content-Type": "application/x-gzip"}, tarball(REPO_FILES)),
            "/repos/acme/shop/issues/12": lambda: reply_json({"title": "Add discounts", "body": "Support a discount.", "state": "open"}),
        }.get(path, lambda: reply_json({"message": "Not Found"}, 404))()

    server = FakeServer(handle)
    monkeypatch.setenv("GITHUB_API_URL", server.url)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.stop()
