"""Starts the right language server for a file and turns its answers into short text for the model."""

import asyncio
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.coding.sandbox import clean_env, wrap
from app.coding.lsp_client import LSPClient, LSPError, from_uri, to_uri

_PYRIGHT = {"python": {"pythonPath": sys.executable},
            "basedpyright": {"analysis": {"typeCheckingMode": "standard", "diagnosticMode": "openFilesOnly", "autoSearchPaths": True}}}


@dataclass(frozen=True)
class Server:
    name: str
    argv: Tuple[str, ...]
    languages: Dict[str, str]  # file suffix -> LSP language id
    settings: dict = field(default_factory=dict, hash=False, compare=False)
    install: str = ""
    runs_repo_code: bool = True  # loads plugins or build scripts from the repository, so it must be sandboxed


SERVERS = [
    Server("basedpyright", ("basedpyright-langserver", "--stdio"), {".py": "python", ".pyi": "python"}, _PYRIGHT,
           "pip install basedpyright", runs_repo_code=False),
    Server("typescript-language-server", ("typescript-language-server", "--stdio"),
           {".ts": "typescript", ".tsx": "typescriptreact", ".js": "javascript", ".jsx": "javascriptreact", ".mjs": "javascript",
            ".cjs": "javascript", ".mts": "typescript"}, {}, "npm i -g typescript typescript-language-server"),
    Server("gopls", ("gopls",), {".go": "go"}, {}, "go install golang.org/x/tools/gopls@latest"),
    Server("rust-analyzer", ("rust-analyzer",), {".rs": "rust"}, {}, "rustup component add rust-analyzer"),
    Server("clangd", ("clangd",), {".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp"}, {}, "install clangd"),
]


def server_for(path: str) -> Optional[Server]:
    return next((s for s in SERVERS if Path(path).suffix in s.languages), None)


def _find(server: Server) -> Optional[str]:
    return shutil.which(server.argv[0], path=clean_env(Path("/"))["PATH"])


def installed() -> List[dict]:
    return [{"name": s.name, "available": _find(s) is not None, "suffixes": sorted(s.languages), "install": s.install} for s in SERVERS]


class LSPManager:
    def __init__(self, repo: Path, home: Path, mode: str):
        self.repo, self.home, self.mode = repo, home, mode
        self._clients: Dict[str, Optional[LSPClient]] = {}
        self._starting = asyncio.Lock()

    async def _client(self, path: str) -> Tuple[Server, LSPClient]:
        server = server_for(path)
        if server is None:
            raise LSPError(f"no language server covers {Path(path).suffix or path}")
        async with self._starting:
            client = self._clients.get(server.name)
            if client is not None and client.alive:
                return server, client
            if server.name in self._clients and client is None:
                raise LSPError(f"{server.name} is not available")
            self._clients[server.name] = None  # stays None if the start fails, so it is tried once
            binary, mode = _find(server), self.mode
            if not binary:
                raise LSPError(f"{server.name} is not installed on this server")
            argv = [binary, *server.argv[1:]]
            if mode in ("bwrap", "seatbelt"):
                argv = wrap(argv, self.repo, self.home, mode)
            elif server.runs_repo_code and mode != "none":
                raise LSPError(f"{server.name} runs code from the repository and cannot be sandboxed here")
            client = LSPClient(argv, self.repo, clean_env(self.home), server.settings)
            try:
                await client.start()
            except (LSPError, OSError) as e:
                await client.stop()
                raise LSPError(f"{server.name} did not start: {e}")
            self._clients[server.name] = client
            return server, client

    async def errors(self, rel: str) -> Optional[List[Tuple[int, str]]]:
        """Type and name errors in one file as (line, message). None when no server could check it."""
        try:
            server, client = await self._client(rel)
            items = await client.diagnostics(self.repo / rel, server.languages[Path(rel).suffix])
        except (LSPError, OSError):
            return None
        if items is None:
            return None
        return [(d["range"]["start"]["line"] + 1, " ".join(d["message"].split())[:300]) for d in items if d.get("severity", 1) == 1]

    async def query(self, action: str, rel: str, symbol: str, line: int = 0) -> str:
        """action: definition, references or hover. The symbol is located by name, since models miscount columns."""
        server, client = await self._client(rel)
        lines = (self.repo / rel).read_text("utf-8", "replace").split("\n")
        name = symbol.split(".")[-1]
        order = sorted(range(len(lines)), key=lambda i: abs(i - (line - 1))) if line else range(len(lines))
        spot = next(((i, c) for i in order if (c := _column(lines[i], name)) >= 0), None)
        if spot is None:
            return f"{name!r} does not appear in {rel}"
        row, col = spot
        col = len(lines[row][:col].encode("utf-16-le")) // 2
        lang = server.languages[Path(rel).suffix]
        if action == "hover":
            result = await client.at("hover", self.repo / rel, lang, row, col)
            contents = (result or {}).get("contents") or "no information"
            if isinstance(contents, list):
                contents = "\n".join(c if isinstance(c, str) else c.get("value", "") for c in contents)
            return contents if isinstance(contents, str) else contents.get("value", "")
        extra = {"context": {"includeDeclaration": True}} if action == "references" else {}
        result = await client.at(action, self.repo / rel, lang, row, col, **extra)
        spots = result if isinstance(result, list) else [result] if result else []
        out, root = [], str(self.repo.resolve())
        for s in spots[:60]:
            path = from_uri(s.get("uri") or s["targetUri"])
            at = (s.get("range") or s["targetSelectionRange"])["start"]["line"]
            if path.startswith(root + "/"):
                text = Path(path).read_text("utf-8", "replace").split("\n")
                out.append(f"{path[len(root) + 1:]}:{at + 1}: {text[at].strip()[:160] if at < len(text) else ''}")
            else:
                out.append(f"{Path(path).name}:{at + 1} (outside the repository)")
        more = f"\n[{len(spots) - 60} more]" if len(spots) > 60 else ""
        return "\n".join(out) + more if out else f"no {action} found for {name}"

    def files_changed(self, rels: List[str]) -> None:
        """Files were changed by a command, so servers must drop what they cached."""
        for client in self._clients.values():
            if client and client.alive:
                client.notify("workspace/didChangeWatchedFiles", {
                    "changes": [{"uri": to_uri((self.repo / r).resolve()), "type": 2 if (self.repo / r).exists() else 3} for r in rels]})

    def forget(self, rel: str) -> None:
        for client in self._clients.values():
            if client and client.alive:
                client.forget(self.repo / rel)

    async def close(self) -> None:
        for client in self._clients.values():
            if client:
                await client.stop()
        self._clients.clear()


def _column(line: str, name: str) -> int:
    start = 0
    while (c := line.find(name, start)) >= 0:
        before, after = line[c - 1:c], line[c + len(name):c + len(name) + 1]
        if not (before.isalnum() or before == "_" or after.isalnum() or after == "_"):
            return c
        start = c + 1
    return -1
