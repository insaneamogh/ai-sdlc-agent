"""Tests never use real keys: the environment is replaced before the app is imported, and models are scripted."""

import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_tmp = tempfile.mkdtemp(prefix="sdlc-tests-")
os.environ.update({
    "DATA_DIR": os.path.join(_tmp, "data"), "WORKSPACE_ALLOWED_ROOTS": _tmp, "APP_ENV": "development", "APP_SECRET_KEY": "test-secret",
    "OPENAI_API_KEY": "", "GITHUB_TOKEN": "", "JIRA_URL": "", "JIRA_EMAIL": "", "JIRA_API_TOKEN": "", "DATABASE_URL": "",
    "ALLOW_SERVER_CREDENTIALS": "false", "OTEL_EXPORTER_OTLP_ENDPOINT": "", "SPANNERCG_ENABLED": "false", "LOG_LEVEL": "WARNING",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api import accounts  # noqa: E402
from app.main import app  # noqa: E402


class FakeProvider:
    """An OpenAI-compatible server that plays back a script. Each step is a reply dict or a function of the request."""

    def __init__(self):
        self.script, self.requests, self.key = [], [], "sk-test-good-key-1234567890"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, status, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {outer.key}":
                    return self._send(401, {"error": {"message": "bad key"}})
                self._send(200, {"object": "list", "data": [{"id": "fake-coder", "object": "model", "context_length": 60000},
                                                            {"id": "text-embed-1", "object": "model"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                step = outer.script.pop(0) if outer.script else {"text": "out of script"}
                step = step(body) if callable(step) else step
                if "status" in step:
                    return self._send(step["status"], {"error": {"message": step["error"]}})
                if self.path.endswith("/api/chat"):
                    lines = [{"message": {"role": "assistant", "content": step.get("text", "")}},
                             {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in step.get("calls", [])]}},
                             {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 70, "eval_count": 7}]
                    return self._send(200, "\n".join(map(json.dumps, lines)).encode(), "application/x-ndjson")
                if self.path.endswith("/messages"):
                    return self._send(200, _anthropic_stream(step), "text/event-stream")
                self._send(200, _openai_stream(step), "text/event-stream")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def call(name, **args):
    return {"calls": [(name, args)]}


def _openai_stream(step):
    chunks = []

    def add(delta, finish=None):
        chunks.append({"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "fake-coder",
                       "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
    text = step.get("text", "")
    for i in range(0, len(text), 7):
        add({"content": text[i:i + 7]})
    for i, (name, args) in enumerate(step.get("calls", [])):
        raw = args if isinstance(args, str) else json.dumps(args)
        add({"tool_calls": [{"index": i, "id": f"call_{len(chunks)}_{i}", "type": "function", "function": {"name": name, "arguments": raw[:5]}}]})
        add({"tool_calls": [{"index": i, "function": {"arguments": raw[5:]}}]})
    add({}, step.get("finish") or ("tool_calls" if step.get("calls") else "stop"))
    chunks.append({"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "fake-coder", "choices": [],
                   "usage": {"prompt_tokens": step.get("prompt_tokens", 1000), "completion_tokens": 50, "total_tokens": 1050,
                             "prompt_tokens_details": {"cached_tokens": 200}}})
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def _anthropic_stream(step):
    out = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-test", "content": [],
                                          "stop_reason": None, "stop_sequence": None,
                                          "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5}}})]
    blocks = [({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "thinking_delta", "thinking": "hmm"}, {"type": "signature_delta", "signature": "sig1"}])]
    if step.get("text"):
        blocks.append(({"type": "text", "text": ""}, [{"type": "text_delta", "text": step["text"]}]))
    for i, (name, args) in enumerate(step.get("calls", [])):
        blocks.append(({"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": {}}, [{"type": "input_json_delta", "partial_json": json.dumps(args)}]))
    for i, (start, deltas) in enumerate(blocks):
        out.append(("content_block_start", {"index": i, "content_block": start}))
        out += [("content_block_delta", {"index": i, "delta": d}) for d in deltas]
        out.append(("content_block_stop", {"index": i}))
    out.append(("message_delta", {"delta": {"stop_reason": step.get("finish") or ("tool_use" if step.get("calls") else "end_turn"), "stop_sequence": None}, "usage": {"output_tokens": 20}}))
    out.append(("message_stop", {}))
    return "".join(f"event: {t}\ndata: {json.dumps({'type': t, **d})}\n\n" for t, d in out).encode()


@pytest.fixture
def provider():
    p = FakeProvider()
    yield p
    p.server.shutdown()


@pytest.fixture(scope="session")
def server():
    with TestClient(app) as c:
        yield c


_count = iter(range(10_000))


@pytest.fixture
def new_client(server):
    """Signed-in clients that share the running app but not their cookies."""
    accounts._by_ip._hits.clear()

    def make():
        c = TestClient(app)
        c.portal = server.portal  # background runs live on the event loop of the started app
        r = c.post("/api/v1/auth/signup", json={"email": f"u{next(_count)}-{os.getpid()}@example.com", "password": "correct horse battery"})
        assert r.status_code == 201, r.text
        return c
    return make


@pytest.fixture
def client(new_client):
    return new_client()


@pytest.fixture
def keyed(client, provider):
    r = client.post("/api/v1/keys", json={"kind": "llm", "provider": "custom", "base_url": provider.url + "/v1", "secret": provider.key, "model": "fake-coder"})
    assert r.status_code == 201, r.text
    client.key = r.json()
    return client


@pytest.fixture
def project(tmp_path_factory):
    """A small package with a bug and a failing test."""
    root = tmp_path_factory.mktemp("proj", numbered=True)
    target = os.path.join(_tmp, root.name + root.parent.name)
    os.makedirs(target)
    files = {"calc.py": 'def add(a: int, b: int) -> int:\n    """Add two numbers."""\n    return a - b\n\n\ndef total(items: list[int]) -> int:\n'
                        "    out = 0\n    for i in items:\n        out = add(out, i)\n    return out\n",
             "test_calc.py": "from calc import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"}
    for name, text in files.items():
        with open(os.path.join(target, name), "w") as f:
            f.write(text)
    return target


@pytest.fixture(autouse=True)
def quick(request, monkeypatch):
    """Starting a language server takes about a second of CPU, so only tests marked `lsp` do it."""
    from app.llm import demo
    from app.lsp import manager
    monkeypatch.setattr(demo, "PACE", 0)
    if "lsp" not in request.keywords:
        monkeypatch.setattr(manager, "_find", lambda server: None)
