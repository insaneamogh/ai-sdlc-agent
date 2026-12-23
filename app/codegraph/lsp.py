"""Compiler-grade diagnostics from language servers, over the Language Server Protocol."""

import json
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from app.services import sandbox

# Suffix -> (server command, LSP language id). Only Python's ships with this project;
# the others are used when they are installed.
_SERVERS = {
    ".py": (["basedpyright-langserver", "--stdio"], "python"),
    ".ts": (["typescript-language-server", "--stdio"], "typescript"),
    ".tsx": (["typescript-language-server", "--stdio"], "typescriptreact"),
    ".js": (["typescript-language-server", "--stdio"], "javascript"),
    ".jsx": (["typescript-language-server", "--stdio"], "javascriptreact"),
    ".go": (["gopls"], "go"),
    ".rs": (["rust-analyzer"], "rust"),
}
# Packages of the target repository are often not installed here; that is not the change's fault.
_ENVIRONMENT = {"reportMissingImports", "reportMissingModuleSource", "reportAttributeAccessIssue"}


def server_for(path: str, mode: str) -> Optional[Tuple[List[str], str]]:
    entry = _SERVERS.get(PurePosixPath(path).suffix)
    if not entry:
        return None
    (name, *arguments), language = entry
    program = shutil.which(name, path=str(Path(sys.executable).parent)) or shutil.which(name)
    # Pyright only reads code. The others may run build scripts, so they need the sandbox.
    if not program or (language != "python" and mode != "sandbox"):
        return None
    return [program, *arguments], language


class _Session:
    def __init__(self, command: List[str], root: Path, mode: str):
        self.root = root
        self.process = sandbox.start(
            command, root, "sandbox" if mode == "sandbox" else "host", writable=False,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self.messages: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        stream = self.process.stdout
        try:
            while True:
                length = 0
                while (line := stream.readline().strip()) or not length:
                    if not line:
                        return
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                self.messages.put(json.loads(stream.read(length)))
        except (ValueError, OSError):
            pass
        finally:
            self.messages.put(None)

    def send(self, method: Optional[str], params=None, **extra) -> None:
        message = {"jsonrpc": "2.0", **({"method": method, "params": params} if method else {}), **extra}
        body = json.dumps(message).encode()
        self.process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.process.stdin.flush()

    def receive(self, deadline: float) -> dict:
        try:
            message = self.messages.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("the language server did not answer in time") from None
        if message is None:
            raise OSError("the language server stopped")
        if "id" in message and "method" in message:  # a question from the server
            result = None
            if message["method"] == "workspace/configuration":
                analysis = {"typeCheckingMode": "basic", "diagnosticMode": "openFilesOnly"}
                sections = [i.get("section", "") for i in message["params"]["items"]]
                result = [analysis if s.endswith("analysis") else {"analysis": analysis} for s in sections]
            self.send(None, id=message["id"], result=result)
        return message

    def diagnose(self, texts: Dict[str, str], language: str, deadline: float) -> Dict[str, List[dict]]:
        self.send(
            "initialize",
            {
                "processId": None,
                "rootUri": self.root.as_uri(),
                "workspaceFolders": [{"uri": self.root.as_uri(), "name": "repo"}],
                "capabilities": {
                    "workspace": {"configuration": True, "workspaceFolders": True},
                    "textDocument": {"publishDiagnostics": {"versionSupport": True}},
                },
            },
            id=1,
        )
        while self.receive(deadline).get("id") != 1:
            pass
        self.send("initialized", {})
        self.send("workspace/didChangeConfiguration", {"settings": {}})
        for path, text in texts.items():
            document = {"uri": (self.root / path).as_uri(), "languageId": language, "version": 1, "text": text}
            self.send("textDocument/didOpen", {"textDocument": document})
        found: Dict[str, List[dict]] = {}
        uris = {(self.root / path).as_uri(): path for path in texts}
        settle = None
        while True:
            try:
                message = self.receive(min(deadline, settle or deadline))
            except TimeoutError:
                if len(found) == len(texts):
                    return found
                raise
            if message.get("method") == "textDocument/publishDiagnostics":
                path = uris.get(message["params"]["uri"])
                if path:
                    found[path] = message["params"]["diagnostics"]
                    if len(found) == len(texts):  # servers refine their answer for a moment
                        settle = time.monotonic() + 0.7


def _errors(
    root: Path, texts: Dict[str, str], command: List[str], language: str, mode: str, timeout: int
) -> Dict[str, List[Tuple[int, str]]]:
    session = _Session(command, root, mode)
    try:
        found = session.diagnose(texts, language, time.monotonic() + timeout)
    finally:
        sandbox.stop(session.process)
    return {
        path: [
            (d["range"]["start"]["line"] + 1, d["message"].split("\n")[0])
            for d in items
            if d.get("severity", 1) == 1 and d.get("code") not in _ENVIRONMENT
        ]
        for path, items in found.items()
    }


def new_errors(
    root: Path, files: Dict[str, Tuple[Optional[str], str]], mode: str, timeout: int = 30
) -> Tuple[List[str], List[str]]:
    """(errors the change introduced, files nothing could check) for `path -> (before, after)`."""
    groups: Dict[Tuple[str, ...], List[str]] = {}
    languages, unchecked, report = {}, [], []
    for path in files:
        server = server_for(path, mode)
        if server:
            groups.setdefault(tuple(server[0]), []).append(path)
            languages[path] = server[1]
        else:
            unchecked.append(path)
    root = root.resolve()
    for command, paths in groups.items():
        language = languages[paths[0]]
        try:
            after = _errors(root, {p: files[p][1] for p in paths}, list(command), language, mode, timeout)
            old = {p: files[p][0] for p in paths if after.get(p) and files[p][0] is not None}
            before = _errors(root, old, list(command), language, mode, timeout) if old else {}
        except (OSError, TimeoutError):
            unchecked += paths
            continue
        for path in paths:
            known = [_generic(text) for _, text in before.get(path, [])]
            for line, text in after[path]:
                if _generic(text) in known:
                    known.remove(_generic(text))
                else:
                    report.append(f"{path}:{line}: {text}")
    return report, unchecked


def _generic(message: str) -> str:
    return re.sub(r"\d+", "#", message)
