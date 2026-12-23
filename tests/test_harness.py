"""The agent harness: tool use with both kinds of provider, tracing, stopping and recovery."""

import json
import time
from dataclasses import replace

import pytest

from app.llm.demo import DemoClient
from app.llm.providers import PROVIDERS
from tests.conftest import Calls, FakeServer, signed_in
from tests.test_real_provider import BODY, SPEC, TESTS

DISCOUNT = "def total(prices, discount=0):\n    return sum(prices) * (100 - discount) / 100"
EDITED = {
    "changes": [
        {"filepath": "shop/cart.py", "action": "edited", "purpose": "Discounts", "implements_requirements": ["REQ-001"]}
    ]
}
WRITTEN = {**TESTS, "files": [{"filepath": "tests/test_discount.py"}]}


@pytest.fixture
def host(monkeypatch):
    """Allow tests to run where there is no sandbox."""
    monkeypatch.setenv("RUN_GENERATED_TESTS", "true")


def test_agents_work_with_tools(model_server, github_server, host):
    model_server.replies += [
        SPEC,
        Calls([("explore", {"query": "total"}), ("impact", {"symbol": "total"}), ("nonsense", {})]),
        Calls([("replace_symbol", {"path": "shop/cart.py", "symbol": "total", "content": DISCOUNT})]),
        Calls([("check_code", {}), ("run_tests", {})]),
        EDITED,
        Calls([("write_file", {"path": "shop/cart.py", "content": "x"})]),
        Calls([("write_file", {"path": "tests/test_discount.py", "content": TESTS["files"][0]["content"]})]),
        WRITTEN,
    ]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
        assert (run["error"], run["verdict"]) == (None, "verified")
        checks = {c["name"]: c["summary"] for c in run["verification"]["checks"]}
        assert "existing test file(s) ran and pass" in checks["existing_tests"]
        assert run["verification"]["impact"]["changed"] == ["total (shop/cart.py:1)"]
        assert run["verification"]["impact"]["tests"] == ["tests/test_cart.py", "tests/test_discount.py"]
        assert [f["filepath"] for f in run["files"]] == ["shop/cart.py", "tests/test_discount.py"]
        assert run["context"]["graph"]["symbols"] == 2
        assert run["usage"]["tool_calls"] == 8 and run["usage"]["model_calls"] == 8

        url = f"/api/v1/runs/{run['request_id']}/trace"
        trace = client.get(url).json()
        tools = {s["name"]: client.get(f"{url}/{s['id']}").json() for s in trace if s["kind"] == "tool"}
    assert "[Called by: test_total (tests/test_cart.py:4)]" in tools["explore"]["output"]
    assert "Tests: tests/test_cart.py" in tools["impact"]["output"]
    assert "No new errors" in tools["check_code"]["output"]
    assert "All tests passed." in tools["run_tests"]["output"]
    assert tools["nonsense"]["failed"]
    refused = [m for m in model_server.requests[-2][2]["messages"] if m["role"] == "tool"]
    assert "not yours to change" in refused[0]["content"]


def test_a_broken_existing_test_is_caught_and_repaired(model_server, github_server, host):
    """The new test passes, but the change breaks one the repository already had."""
    wrong = DISCOUNT.replace("discount=0", "discount=10")
    edit = ("replace_symbol", {"path": "shop/cart.py", "symbol": "total"})
    repair = {"diagnosis": "The default must be no discount", "files": [{"filepath": "shop/cart.py"}]}
    model_server.replies += [
        SPEC,
        Calls([(edit[0], {**edit[1], "content": wrong})]),
        EDITED,
        TESTS,
        Calls([("edit_file", {"path": "tests/test_cart.py", "search": "== 3", "replace": "== 2.7"})]),
        Calls([(edit[0], {**edit[1], "content": DISCOUNT})]),
        repair,
    ]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert (run["error"], run["verdict"]) == (None, "verified")
    assert "test_total" in run["repairs"][0]["failures"][0]
    assert run["repairs"][0]["files_changed"] == ["shop/cart.py"]
    messages = model_server.requests[-1][2]["messages"]
    assert any("Fix the code instead" in m["content"] for m in messages if m["role"] == "tool")


def test_unreported_edits_are_rejected(model_server, github_server, host):
    create = ("write_file", {"path": "shop/extra.py", "content": "X = 1\n"})
    edit = ("replace_symbol", {"path": "shop/cart.py", "symbol": "total", "content": DISCOUNT})
    both = {"changes": [*EDITED["changes"], {**EDITED["changes"][0], "filepath": "shop/extra.py"}]}
    model_server.replies += [SPEC, Calls([edit, create]), EDITED, both, TESTS]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert run["verdict"] == "verified"
    assert "you also changed shop/extra.py" in model_server.requests[3][2]["messages"][-1]["content"]


def test_models_without_tools_still_work(model_server, github_server):
    model_server.replies += [(400, "this model does not support tools"), SPEC]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={**BODY, "action": "analyze_requirements"}).json()
    assert run["status"] == "completed"
    last = model_server.requests[-1][2]
    assert "tools" not in last and "--- shop/cart.py" in last["messages"][1]["content"]


def test_endless_tool_use_is_stopped(model_server, github_server, monkeypatch):
    monkeypatch.setenv("MAX_AGENT_TURNS", "3")
    model_server.replies += [Calls([("list_files", {})])] * 10
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert run["status"] == "failed" and "without a final answer" in run["error"]
    messages = [m["content"] for m in model_server.requests[-1][2]["messages"] if m["role"] == "tool"]
    assert "2 more turns" in messages[0] and "no turns are left" in messages[-1]


def test_token_budget_stops_a_run(model_server, monkeypatch):
    monkeypatch.setenv("MAX_RUN_TOKENS", "20")
    model_server.replies += ["no", "no", "no"]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={"ticket_id": "PROJ-124"}).json()
    assert "more than its limit" in run["error"] and len(model_server.requests) == 2


# -- Anthropic ------------------------------------------------------------


def anthropic_stream(blocks, stop_reason):
    """A Messages API reply as server-sent events."""
    usage = {"input_tokens": 3, "cache_read_input_tokens": 7, "cache_creation_input_tokens": 0, "output_tokens": 1}
    message = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-test", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": usage,
    }  # fmt: skip
    events = [{"type": "message_start", "message": message}]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start, deltas = {**block, "text": ""}, [{"type": "text_delta", "text": block["text"]}]
        elif block["type"] == "thinking":
            start = {**block, "thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        else:
            start = {**block, "input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    delta = {"stop_reason": stop_reason, "stop_sequence": None}
    events += [{"type": "message_delta", "delta": delta, "usage": {"output_tokens": 9}}, {"type": "message_stop"}]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return 200, {"Content-Type": "text/event-stream"}, body.encode()


@pytest.fixture
def claude_server(monkeypatch):
    replies = []

    def handle(method, path, headers, body):
        if path.startswith("/v1/models"):
            models = [
                {"type": "model", "id": i, "display_name": i, "created_at": "2026-01-01T00:00:00Z"}
                for i in ("claude-test", "claude-opus-5-6")
            ]
            page = {"data": models, "has_more": False, "first_id": None, "last_id": None}
            return 200, {"Content-Type": "application/json"}, json.dumps(page).encode()
        reply = replies.pop(0)
        if isinstance(reply, tuple):
            error = {"type": "error", "error": {"type": "invalid_request_error", "message": reply[1]}}
            return reply[0], {"Content-Type": "application/json"}, json.dumps(error).encode()
        if isinstance(reply, Calls):
            blocks = [{"type": "thinking", "thinking": "hm", "signature": "sig"}]
            blocks += [{"type": "tool_use", "id": f"tu_{i}", "name": n, "input": a} for i, (n, a) in enumerate(reply)]
            return anthropic_stream(blocks, "tool_use")
        return anthropic_stream(
            [{"type": "text", "text": reply if isinstance(reply, str) else json.dumps(reply)}], "end_turn"
        )

    server = FakeServer(handle)
    server.replies = replies
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setitem(PROVIDERS, "anthropic", replace(PROVIDERS["anthropic"], base_url=server.url))
    yield server
    server.stop()


def test_claude_with_its_native_api(claude_server, github_server, host):
    key = {"api_key": "sk-ant-test-000000"}
    edit = ("replace_symbol", {"path": "shop/cart.py", "symbol": "total", "content": DISCOUNT})
    claude_server.replies += [
        (400, "adaptive thinking is not supported on this model"), "OK",
        SPEC, Calls([("explore", {"query": "total"}), ("read_file", {"path": "nope.py"})]), Calls([edit]), EDITED, TESTS,
    ]  # fmt: skip
    with signed_in() as client:
        assert client.post("/api/v1/providers/anthropic/models", json=key).json()["suggested"] == "claude-opus-5-6"
        assert client.put("/api/v1/providers/anthropic", json={**key, "model": "claude-test"}).status_code == 200
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert (run["error"], run["verdict"], run["provider"]) == (None, "verified", "anthropic")
    assert (run["usage"]["input_tokens"], run["usage"]["cached_tokens"]) == (50, 35)
    posts = [body for method, _, body in claude_server.requests if method == "POST"]
    probe, code = posts[1], posts[5]
    assert "thinking" not in probe and probe["output_config"] == {"effort": "medium"}
    assert code["cache_control"] == {"type": "ephemeral"} and code["max_tokens"] >= 32_000
    # The conversation only grows, and reasoning goes back unchanged.
    assert code["messages"][: len(posts[4]["messages"])] == posts[4]["messages"]
    assert code["messages"][1]["content"][0] == {"type": "thinking", "thinking": "hm", "signature": "sig"}
    results = code["messages"][2]["content"]
    assert [(r["tool_use_id"], r["is_error"]) for r in results] == [("tu_0", False), ("tu_1", True)]


# -- stopping --------------------------------------------------------------


def wait_for(condition):
    for _ in range(200):
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def test_a_run_can_be_stopped_and_resumed(client, monkeypatch):
    import asyncio

    original = DemoClient.ask

    async def slow(self, agent, *args, **kwargs):
        if agent == "CodeGenerator":
            await asyncio.sleep(60)
        return await original(self, agent, *args, **kwargs)

    monkeypatch.setattr(DemoClient, "ask", slow)
    ids = [client.post("/api/v1/runs", json={"ticket_id": "PROJ-125"}).json()["request_id"] for _ in range(3)]
    assert client.post("/api/v1/runs", json={"ticket_id": "PROJ-125"}).status_code == 429
    wait_for(lambda: len(client.get(f"/api/v1/runs/{ids[0]}").json()["agents"]) == 3)
    run = client.post(f"/api/v1/runs/{ids[0]}/cancel").json()
    assert (run["status"], run["agents"][-1]["status"]) == ("cancelled", "failed")
    assert client.post(f"/api/v1/runs/{ids[0]}/cancel").status_code == 409
    client.post(f"/api/v1/runs/{ids[1]}/cancel")

    monkeypatch.setattr(DemoClient, "ask", original)
    client.post("/api/v1/workflow/resume", json={"thread_id": ids[0]})
    client.get(f"/api/v1/runs/{ids[0]}/events")
    assert client.get(f"/api/v1/runs/{ids[0]}").json()["verdict"] == "verified"
