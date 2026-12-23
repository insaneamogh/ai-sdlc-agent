"""Tools of MCP servers that the user connected."""

import json

import pytest

from app.llm.mcp import MCPClient
from tests.conftest import Calls, FakeServer, reply_json, signed_in
from tests.test_harness import EDITED, host  # noqa: F401
from tests.test_real_provider import BODY, SPEC, TESTS

TOOLS = [
    {"name": "find docs", "description": "Library documentation", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}},
    {"name": "delete_all", "description": "Deletes everything"},
]  # fmt: skip


@pytest.fixture
def mcp(monkeypatch):
    """A server that answers like the real ones: a session, and replies as an event stream."""

    def handle(method, path, headers, body):
        if headers.get("Authorization") != "Bearer secret-key":
            return reply_json({}, 401)
        if method == "DELETE" or "id" not in body:
            return 202, {}, b""
        if body["method"] == "initialize":
            server.session += 1
            answer = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "x", "version": "1"}}
            status, extra, data = reply_json({"jsonrpc": "2.0", "id": body["id"], "result": answer})
            return status, {**extra, "Mcp-Session-Id": f"s{server.session}"}, data
        if server.forgetful or headers.get("Mcp-Session-Id") != f"s{server.session}":
            return reply_json({}, 404)
        if body["method"] == "tools/list":
            result = {"tools": TOOLS}
        else:
            server.calls.append(body["params"])
            result = {"content": [{"type": "text", "text": "Use sum()"}], "isError": "fail" in str(body["params"])}
        ping = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}
        stream = "".join(
            f"event: message\ndata: {json.dumps(m)}\n\n"
            for m in (ping, {"jsonrpc": "2.0", "id": body["id"], "result": result})
        )
        return 200, {"Content-Type": "text/event-stream"}, stream.encode()

    server = FakeServer(handle)
    server.session, server.calls, server.forgetful = 0, [], False
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.stop()


def test_client(mcp):
    client = MCPClient("Docs", mcp.url, "secret-key", allow_private=True)
    assert [t["name"] for t in client.tools()] == ["find docs", "delete_all"]
    mcp.session += 1  # the server forgot the session
    assert client.call("find docs", {"q": "x"}) == "Use sum()"
    with pytest.raises(ValueError, match="Use sum"):
        client.call("find docs", {"q": "fail"})
    mcp.forgetful = True
    with pytest.raises(ValueError, match="keeps ending"):
        client.call("find docs", {"q": "x"})
    client.close()
    assert mcp.requests[-1][0] == "DELETE"


def test_agents_use_only_the_chosen_tools(mcp, model_server, github_server, host):  # noqa: F811
    body = {"name": "Docs", "url": mcp.url, "token": "secret-key", "tools": ["find docs"]}
    with signed_in() as client:
        assert client.post("/api/v1/mcp/tools", json={**body, "token": "wrong"}).status_code == 502
        tools = client.post("/api/v1/mcp/tools", json=body).json()
        assert [(t["name"], t["reads_only"]) for t in tools] == [("find docs", True), ("delete_all", False)]
        assert client.put("/api/v1/mcp", json={**body, "tools": ["nope"]}).status_code == 400
        me = client.put("/api/v1/mcp", json=body).json()
        assert "docs" in me["mcp"] and "secret-key" not in str(me)
        # The stored key is not sent to another address.
        moved = {**body, "url": mcp.url + "/other"}
        del moved["token"]
        assert client.post("/api/v1/mcp/tools", json=moved).status_code == 502
        moved["url"] = mcp.url
        assert client.post("/api/v1/mcp/tools", json=moved).status_code == 200

        fixed = "def total(prices, discount=0):\n    return sum(prices) * (100 - discount) // 100"
        model_server.replies += [
            SPEC,
            Calls([("docs__find_docs", {"q": "sum"}), ("docs__delete_all", {})]),
            Calls([("replace_symbol", {"path": "shop/cart.py", "symbol": "total", "content": fixed})]),
            EDITED,
            TESTS,
        ]
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert (run["verdict"], run["context"]["connectors"]) == ("verified", {"Docs": 1})
    assert [c["name"] for c in mcp.calls] == ["find docs"]
    offered = [t["function"]["name"] for t in model_server.requests[1][2]["tools"]]
    assert "docs__find_docs" in offered and "docs__delete_all" not in offered
    answers = [m["content"] for m in model_server.requests[2][2]["messages"] if m["role"] == "tool"]
    assert "Use sum()" in answers[0] and "there is no tool" in answers[1]


def test_a_broken_server_does_not_stop_a_run(mcp, model_server, github_server, host):  # noqa: F811
    with signed_in() as client:
        client.put("/api/v1/mcp", json={"name": "Docs", "url": mcp.url, "token": "secret-key", "tools": ["find docs"]})
        mcp.stop()
        model_server.replies += [SPEC]
        run = client.post("/api/v1/analyze", json={**BODY, "action": "analyze_requirements"}).json()
    assert run["status"] == "completed" and "Docs" in run["context"]["connectors"]["Docs"]


def test_private_addresses_are_for_the_owner(client):
    with signed_in({"email": "bob@example.com", "password": "correct horse"}) as other:
        for url in ("http://127.0.0.1:1/mcp", "https://10.0.0.1/mcp", "file:///etc/passwd"):
            assert other.post("/api/v1/mcp/tools", json={"name": "x", "url": url}).status_code == 400
