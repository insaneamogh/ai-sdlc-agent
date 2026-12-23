"""Client for remote MCP servers (Model Context Protocol, Streamable HTTP).

Gives the agents extra tools the user connected, such as library documentation. Answers
are untrusted text like everything else a tool returns.
"""

import asyncio
import json
import re
import threading
from typing import Any, Dict, Iterator, List, Optional

import httpx

from app.errors import SDLCError, UpstreamError
from app.llm.redact import redact
from app.net import check_url
from app.utils.logger import logger

PROTOCOL = "2025-06-18"
MAX_BYTES = 5_000_000
MAX_TOOLS = 60

# Useful for coding, and usable with nothing or with just a key.
PRESETS = [
    {
        "id": "context7",
        "name": "Context7",
        "url": "https://mcp.context7.com/mcp",
        "about": "Current documentation and examples for thousands of libraries",
        "key_url": "https://context7.com/dashboard",
        "needs_key": False,
    },
    {
        "id": "deepwiki",
        "name": "DeepWiki",
        "url": "https://mcp.deepwiki.com/mcp",
        "about": "Explains how public GitHub repositories work",
        "key_url": None,
        "needs_key": False,
    },
    {
        "id": "github",
        "name": "GitHub",
        "url": "https://api.githubcopilot.com/mcp/",
        "about": "Search code, issues and history across your GitHub repositories",
        "key_url": "https://github.com/settings/personal-access-tokens/new",
        "needs_key": True,
    },
    {
        "id": "linear",
        "name": "Linear",
        "url": "https://mcp.linear.app/mcp/readonly",
        "about": "Read Linear issues and projects",
        "key_url": "https://linear.app/settings/account/security",
        "needs_key": True,
    },
]


class MCPClient:
    """One server. Used from worker threads, one call at a time."""

    def __init__(self, name: str, url: str, token: str = "", allow_private: bool = False, timeout: float = 60):
        self.name, self.url, self._allow_private = name, url, allow_private
        headers = {"Accept": "application/json, text/event-stream"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # Redirects are not followed: they could lead the token, or the server, somewhere else.
        self._http = httpx.Client(headers=headers, timeout=timeout)
        self._lock = threading.Lock()
        self._next_id = 0
        self._started = False

    def close(self) -> None:
        if self._http.headers.get("Mcp-Session-Id"):
            try:
                self._http.delete(self.url, timeout=5)
            except httpx.HTTPError:
                pass
        self._http.close()

    def _post(self, message: dict) -> Optional[dict]:
        """Send one message and return the answer to it, or None for a notification."""
        with self._http.stream("POST", self.url, json=message) as response:
            if response.status_code in (401, 403):
                raise UpstreamError(f"{self.name} refused the key, or it only works with a browser sign-in (OAuth).")
            if response.status_code == 404 and self._started:
                raise ConnectionResetError  # the session has ended
            if response.is_redirect or not response.is_success:
                detail = response.read()[:300].decode("utf-8", "replace") if not response.is_redirect else ""
                raise UpstreamError(f"{self.name} answered with status {response.status_code}. {detail}".strip())
            if "Mcp-Session-Id" in response.headers:
                self._http.headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
            if "id" not in message:
                return None
            for answer in self._messages(response):
                if answer.get("id") == message["id"] and ("result" in answer or "error" in answer):
                    return answer
        raise UpstreamError(f"{self.name} closed the connection without an answer.")

    def _messages(self, response: httpx.Response) -> Iterator[dict]:
        size, data = 0, []
        streaming = response.headers.get("Content-Type", "").startswith("text/event-stream")
        for line in response.iter_lines():
            size += len(line)
            if size > MAX_BYTES:
                raise UpstreamError(f"{self.name} sent too much data.")
            if not streaming:
                data.append(line)
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif not line and data:
                yield from self._parse("\n".join(data))
                data = []
        if data:
            yield from self._parse("\n".join(data))

    def _parse(self, text: str) -> List[dict]:
        if not text.strip():
            return []
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise UpstreamError(f"{self.name} did not answer like an MCP server. Check the address.") from exc
        return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, dict)]

    def _call(self, method: str, params: dict) -> dict:
        self._next_id += 1
        answer = self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params})
        if "error" in answer:
            raise UpstreamError(f"{self.name}: {str(answer['error'].get('message'))[:500]}")
        return answer["result"]

    def _start(self) -> None:
        asyncio.run(check_url(self.url, self._allow_private))
        self._started = False
        for header in ("Mcp-Session-Id", "MCP-Protocol-Version"):
            self._http.headers.pop(header, None)
        info = {"name": "ai-sdlc-agent", "version": "1"}
        result = self._call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": info})
        self._http.headers["MCP-Protocol-Version"] = str(result.get("protocolVersion") or PROTOCOL)
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._started = True

    def request(self, method: str, params: dict) -> dict:
        with self._lock:
            try:
                if not self._started:
                    self._start()
                try:
                    return self._call(method, params)
                except ConnectionResetError:
                    self._start()
                    return self._call(method, params)
            except ConnectionResetError as exc:
                raise UpstreamError(f"{self.name} keeps ending the session.") from exc
            except httpx.HTTPError as exc:
                raise UpstreamError(f"Could not reach {self.name}: {type(exc).__name__}") from exc

    def tools(self) -> List[dict]:
        found, cursor = [], None
        while len(found) < MAX_TOOLS:
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            found += page.get("tools", [])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return found[:MAX_TOOLS]

    def call(self, tool: str, arguments: dict) -> str:
        """The answer as text. Raises ValueError with something the model can act on."""
        try:
            result = self.request("tools/call", {"name": tool, "arguments": arguments})
        except SDLCError as exc:
            raise ValueError(str(exc)) from exc
        parts = []
        for item in result.get("content", []):
            resource = item.get("resource") or {}
            text = item.get("text") or resource.get("text") or item.get("uri") or resource.get("uri")
            parts.append(text or f"[{item.get('type')} left out]")
        if not parts and result.get("structuredContent") is not None:
            parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
        text = "\n".join(parts) or "(empty)"
        if result.get("isError"):
            raise ValueError(text[:4000])
        return text


def reads_only(tool: dict) -> bool:
    return bool((tool.get("annotations") or {}).get("readOnlyHint"))


def summarize(tools: List[dict]) -> List[dict]:
    """What the settings page shows: which tools there are, and which are safe to switch on."""
    return [
        {"name": t["name"], "description": (t.get("description") or "")[:300], "reads_only": reads_only(t)}
        for t in tools
    ]


class Connectors:
    """The tools of every connected server, for the length of one run."""

    def __init__(self, servers: List[dict]):
        self.status: Dict[str, Any] = {}  # server name -> number of tools, or why it has none
        self._clients: List[MCPClient] = []
        self._tools: Dict[str, tuple] = {}
        for server in servers:
            client = MCPClient(server["name"], server["url"], server["token"], server["allow_private"])
            self._clients.append(client)
            try:
                tools = [t for t in client.tools() if t["name"] in server["tools"]]
            except SDLCError as exc:  # a run does not depend on its extras
                logger.warning(f"Connector unavailable: {exc}")
                self.status[server["name"]] = str(exc)
                continue
            for tool in tools:
                self._tools[self._unique(server["name"], tool["name"])] = (client, tool)
            self.status[server["name"]] = len(tools)

    def _unique(self, server: str, tool: str) -> str:
        """A name every model provider accepts: 64 characters of [a-zA-Z0-9_-]."""
        base = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{server.lower()}__{tool}")[:60]
        name, number = base, 2
        while name in self._tools:
            name, number = f"{base}_{number}", number + 1
        return name

    def definitions(self) -> List[dict]:
        return [
            {
                "name": name,
                "description": f"[{client.name}] {(tool.get('description') or tool['name'])[:2000]}",
                "parameters": {"type": "object", "properties": {}, **(tool.get("inputSchema") or {})},
            }
            for name, (client, tool) in self._tools.items()
        ]

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def run(self, name: str, arguments: dict) -> str:
        client, tool = self._tools[name]
        return client.call(tool["name"], json.loads(redact(json.dumps(arguments))))

    def close(self) -> None:
        for client in self._clients:
            client.close()
