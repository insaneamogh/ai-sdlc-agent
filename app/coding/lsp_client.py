"""A small Language Server Protocol client over stdio."""

import asyncio
import json
import os
import signal
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit


class LSPError(Exception):
    pass


def to_uri(path: Path) -> str:
    return "file://" + quote(str(path))


def from_uri(uri: str) -> str:
    return unquote(urlsplit(uri).path)


class LSPClient:
    def __init__(self, argv: List[str], root: Path, env: Dict[str, str], settings: Optional[dict] = None):
        self.argv, self.root, self.env, self.settings = argv, Path(os.path.realpath(root)), env, settings or {}
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader: Optional[asyncio.Task] = None
        self._pending: Dict[int, asyncio.Future] = {}
        self._next = 0
        self._versions: Dict[str, int] = {}
        self._texts: Dict[str, str] = {}
        self._diagnostics: Dict[str, List[dict]] = {}
        self._published: Dict[str, asyncio.Event] = {}
        self._pull = False

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self, timeout: float = 30) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=self.root, env=self.env, start_new_session=True, limit=64 * 1024 * 1024,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        self._reader = asyncio.create_task(self._read())
        uri = to_uri(self.root)
        result = await self.request("initialize", {
            "processId": None, "rootUri": uri, "workspaceFolders": [{"uri": uri, "name": self.root.name}],
            "initializationOptions": self.settings,
            "capabilities": {
                "general": {"positionEncodings": ["utf-16"]},
                "workspace": {"configuration": True, "workspaceFolders": True, "didChangeWatchedFiles": {"dynamicRegistration": True}},
                "textDocument": {
                    "synchronization": {"didSave": True}, "publishDiagnostics": {"versionSupport": True},
                    "definition": {"linkSupport": False}, "references": {}, "hover": {"contentFormat": ["plaintext", "markdown"]},
                    "diagnostic": {}, "documentSymbol": {"hierarchicalDocumentSymbolSupport": True}}}}, timeout)
        self._pull = bool(result.get("capabilities", {}).get("diagnosticProvider"))
        self.notify("initialized", {})
        self.notify("workspace/didChangeConfiguration", {"settings": self.settings})

    # ---- wire ----------------------------------------------------------------

    def _send(self, msg: dict) -> None:
        if not self.alive:
            raise LSPError("the language server stopped")
        body = json.dumps({"jsonrpc": "2.0", **msg}).encode()
        self._proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)

    def notify(self, method: str, params: Any) -> None:
        self._send({"method": method, "params": params})

    async def request(self, method: str, params: Any, timeout: float = 15) -> Any:
        self._next += 1
        rid, fut = self._next, asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            self._send({"id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise LSPError(f"{method} took longer than {timeout:.0f}s")
        finally:
            self._pending.pop(rid, None)

    async def _read(self) -> None:
        out = self._proc.stdout
        try:
            while True:
                length = 0
                while (line := await out.readline()) not in (b"\r\n", b"\n"):
                    if not line:
                        return
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                self._handle(json.loads(await out.readexactly(length)))
        except (asyncio.IncompleteReadError, ValueError, LSPError, ConnectionError):
            return
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(LSPError("the language server stopped"))

    def _handle(self, msg: dict) -> None:
        if "method" not in msg:
            fut = self._pending.get(msg.get("id"))
            if fut and not fut.done():
                if "error" in msg:
                    fut.set_exception(LSPError(msg["error"].get("message", "failed")))
                else:
                    fut.set_result(msg.get("result"))
            return
        params = msg.get("params") or {}
        if msg["method"] == "textDocument/publishDiagnostics":
            path = from_uri(params["uri"])
            if params.get("version") in (None, self._versions.get(path)):
                self._diagnostics[path] = params["diagnostics"]
                self._published.setdefault(path, asyncio.Event()).set()
        elif "id" in msg:  # the server is asking us something
            result: Any = None
            if msg["method"] == "workspace/configuration":
                result = [self._section(i.get("section", "")) for i in params.get("items", [])]
            elif msg["method"] == "workspace/workspaceFolders":
                result = [{"uri": to_uri(self.root), "name": self.root.name}]
            self._send({"id": msg["id"], "result": result})

    def _section(self, name: str) -> Any:
        node: Any = self.settings
        for part in filter(None, name.split(".")):
            node = node.get(part) if isinstance(node, dict) else None
        return node

    # ---- documents -----------------------------------------------------------

    def sync(self, path: Path, language: str) -> bool:
        """Tell the server the current text of a file. Returns False when nothing changed."""
        key = os.path.realpath(path)
        text = Path(key).read_text("utf-8", "replace")
        if self._texts.get(key) == text:
            return False
        self._published[key] = asyncio.Event()
        self._versions[key] = self._versions.get(key, 0) + 1
        doc = {"uri": to_uri(Path(key)), "version": self._versions[key]}
        if key in self._texts:
            self.notify("textDocument/didChange", {"textDocument": doc, "contentChanges": [{"text": text}]})
        else:
            self.notify("textDocument/didOpen", {"textDocument": {**doc, "languageId": language, "text": text}})
        self._texts[key] = text
        return True

    def forget(self, path: Path) -> None:
        key = os.path.realpath(path)
        if key in self._texts:
            self.notify("textDocument/didClose", {"textDocument": {"uri": to_uri(Path(key))}})
            self._texts.pop(key)

    async def diagnostics(self, path: Path, language: str, timeout: float = 12) -> Optional[List[dict]]:
        """None means the server did not answer in time, which is not the same as a clean file."""
        self.sync(path, language)
        key = os.path.realpath(path)
        if self._pull:
            result = await self.request("textDocument/diagnostic", {"textDocument": {"uri": to_uri(Path(key))}}, timeout)
            return (result or {}).get("items", [])
        try:
            await asyncio.wait_for(self._published.setdefault(key, asyncio.Event()).wait(), timeout)
        except asyncio.TimeoutError:
            return None
        return self._diagnostics.get(key, [])

    async def at(self, method: str, path: Path, language: str, line: int, character: int, **extra) -> Any:
        self.sync(path, language)
        return await self.request(f"textDocument/{method}", {
            "textDocument": {"uri": to_uri(Path(os.path.realpath(path)))}, "position": {"line": line, "character": character}, **extra})

    async def stop(self) -> None:
        if self.alive:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            await self._proc.wait()
        if self._reader:
            self._reader.cancel()
