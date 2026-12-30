"""The checks where the code is written: in a terminal, in CI, and as the last word before Claude Code or Codex says "done"."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

from app.codegraph.parser import language_of
from app.proof import check, strength
from app.services.repo_context import IGNORED_DIRS, is_test

MAX_FILE = 1_000_000


class NotHere(Exception):
    """There is nothing to compare with."""


def _git(folder: Path, *args: str) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    done = subprocess.run(["git", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false", *args], cwd=folder, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, env=env)
    if done.returncode:
        raise NotHere(done.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or "git failed")
    return done.stdout.decode("utf-8", "replace")


def _wanted(path: str) -> bool:
    return bool(language_of(path)) and not IGNORED_DIRS & set(path.split("/")[:-1])


def _read(root: Path, path: str) -> Optional[str]:
    p = root / path
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE or root not in p.resolve().parents:
            return None
        return p.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


class Change:
    """The difference between two states of a repository. `after` empty means the files as they are on disk."""

    def __init__(self, folder: Path, before: str = "HEAD", after: str = ""):
        self.root = Path(_git(folder, "rev-parse", "--show-toplevel").strip()).resolve()
        if before.startswith("-") or after.startswith("-"):
            raise NotHere("That is not a commit")
        try:
            self.before = _git(self.root, "rev-parse", "--verify", f"{before}^{{commit}}").strip()
        except NotHere:
            self.before = "" if before == "HEAD" else _missing(before)
        self.after = _git(self.root, "rev-parse", "--verify", f"{after}^{{commit}}").strip() if after else ""
        listed = _git(self.root, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", self.before, *([self.after] if after else []), "--") if self.before else ""
        fresh = _git(self.root, "ls-files", "-z", "--others", "--exclude-standard", *([] if self.before else ["--cached"])) if not after else ""
        self.paths = sorted({p for p in (listed + fresh).split("\0") if p and _wanted(p)})

    def _at(self, commit: str, path: str) -> Optional[str]:
        try:
            return _git(self.root, "show", f"{commit}:{path}") if commit else None
        except NotHere:
            return None

    def texts(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        old = {p: t for p in self.paths if (t := self._at(self.before, p)) is not None}
        new = {p: t for p in self.paths if (t := (self._at(self.after, p) if self.after else _read(self.root, p))) is not None}
        return old, new

    def everything(self) -> Iterator[Tuple[str, str]]:
        names = _git(self.root, "ls-tree", "-r", "-z", "--name-only", self.after) if self.after else _git(self.root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for path in sorted(set(names.split("\0"))):
            if path and _wanted(path):
                text = self._at(self.after, path) if self.after else _read(self.root, path)
                if text is not None:
                    yield path, text


def _missing(name: str) -> str:
    raise NotHere(f"There is no commit called {name}")


def look(change: Change, seconds: float = check.SECONDS) -> dict:
    old, new = change.texts()
    return check.check(old, new, change.everything, seconds, skip=is_test)


def compare(folder: Path, commit: str = "", base: str = "") -> Change:
    """One commit, everything since a branch left `base`, or what is not committed yet."""
    if base:
        return Change(folder, _git(folder, "merge-base", base, "HEAD").strip() if not base.startswith("-") else _missing(base))
    if commit:
        try:
            return Change(folder, f"{commit}^", commit)
        except NotHere:
            raise NotHere(f"{commit} has no earlier version to compare with") from None
    return Change(folder)


# ---- for people and for CI ---------------------------------------------------------------------------------------------


def annotations(result: dict) -> str:
    """Lines that GitHub Actions shows next to the code of a pull request."""
    clean = lambda s: s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")  # noqa: E731
    out = []
    for row in result["functions"]:
        if row["blocks"]:
            out.append(f"::error file={row['file']},line={row['at']},title=Stops working::{clean(check.sentence(row))}")
        elif row["status"] == "changed" and row["kind"] in check.DIFFERENT:
            out.append(f"::notice file={row['file']},line={row['at']},title=Behaves differently::{clean(check.sentence(row))}")
    out += [f"::error file={c['file']},line={c['line']},title=Call no longer fits::{clean(c['name'])} gets {c['given']} here, but it {clean(c['takes'])}" for c in result["callers"]]
    return "\n".join(out)


def command(folder: Path, commit: str, base: str, form: str, tests: str = "") -> int:
    """`sdlc check`. The exit code is 1 when something is certainly broken."""
    try:
        change = compare(folder, commit, base)
    except NotHere as e:
        print(str(e), file=sys.stderr)
        return 2
    if not change.paths:
        print("No code is different." if form != "json" else "{}")
        return 0
    result = look(change)
    if tests:
        result["tests"] = strength.measure(change, tests)
    if form == "json":
        print(json.dumps(result, indent=2))
    else:
        print(check.report(result))
        if tests:
            print("\n" + strength.report(result["tests"]))
        if form == "github" and annotations(result):
            print(annotations(result))
    return 1 if result["totals"]["blocking"] else 0


# ---- the last word before an agent stops -----------------------------------------------------------------------------------


def hook(raw: str) -> str:
    """A Stop hook. Claude Code and Codex send the same fields and read the same answer.

    What is certainly broken always sends the agent back. What merely behaves differently is asked about once.
    Nothing here may ever break the agent, so every problem of ours ends in silence.
    """
    try:
        given = json.loads(raw or "{}")
        folder = Path(given.get("cwd") or ".").resolve()
        change = Change(folder)
        if not change.paths:
            return ""
        result = look(change, 40)
    except (NotHere, ValueError, OSError, subprocess.SubprocessError, RecursionError):
        return ""
    totals, again = result["totals"], bool(given.get("stop_hook_active"))
    clear = [r for r in result["functions"] if r["status"] == "changed" and r["kind"] in ("crash", "endless", "answer", "effect") and len(r["assumed"]) <= 2]
    if not totals["blocking"] and (again or not clear):
        return ""
    if again and not _news(change, result):
        return ""  # it saw exactly this and decided to stay with it
    return json.dumps({"decision": "block", "reason": "Both versions of the changed functions were computed on the same inputs.\n\n" + check.report(result, 8) + "\n\nFix what is broken. Where a difference is what the user asked for, leave it, and mention it in your answer."})


def _news(change: Change, result: dict) -> bool:
    """Whether this is something the agent has not been told yet. Remembered inside .git, where it bothers nobody."""
    import hashlib

    mark = hashlib.sha256(json.dumps([[r["file"], r["name"], r["given"], r["after"]] for r in result["functions"] if r["blocks"]] + [[c["file"], c["line"], c["name"]] for c in result["callers"]]).encode()).hexdigest()
    try:
        place = Path(_git(change.root, "rev-parse", "--absolute-git-dir").strip()) / "sdlc-told"
        known = place.read_text("utf-8") if place.is_file() else ""
        place.write_text(mark, "utf-8")
        return known != mark
    except (NotHere, OSError):
        return False


def connect(folder: Path, agent: str, program: str) -> str:
    """Add the hook to a project's settings for Claude Code or Codex, and leave everything else in there alone."""
    root = Path(_git(folder, "rev-parse", "--show-toplevel").strip())
    place = root / (".claude/settings.json" if agent == "claude" else ".codex/hooks.json")
    try:
        settings = json.loads(place.read_text("utf-8")) if place.is_file() else {}
        groups = settings.setdefault("hooks", {}).setdefault("Stop", [])
    except (ValueError, AttributeError, TypeError):
        raise NotHere(f"{place} is not valid, so it was left alone") from None
    line = f"{program} hook"
    if any(line in str(h.get("command", "")) for g in groups for h in g.get("hooks", [])):
        return f"{place.relative_to(root)} already has it."
    groups.append({"hooks": [{"type": "command", "command": line, "timeout": 60}]})
    place.parent.mkdir(exist_ok=True)
    place.write_text(json.dumps(settings, indent=2) + "\n", "utf-8")
    after = " Open /hooks in Codex once to trust it." if agent == "codex" else ""
    return f"Added to {place.relative_to(root)}. From now on, {agent.capitalize()} cannot finish while a changed function is broken.{after}"


# ---- tools for any agent that speaks MCP --------------------------------------------------------------------------------------

_TOOLS = [
    {"name": "check_change", "description": "Run the old and the new version of every changed function side by side on the same inputs, without executing the project. Says what is broken, what behaves differently and which callers no longer fit. Call it before you say that a change is done.", "inputSchema": {"type": "object", "properties": {"base": {"type": "string", "description": "a branch to compare with; leave out for what is not committed yet"}}}},
    {"name": "context", "description": "The code that matters for a question, in one answer: matching functions with their callers and what they call. Use it instead of reading whole files.", "inputSchema": {"type": "object", "properties": {"question": {"type": "string", "description": "names of functions or classes, or a question"}}, "required": ["question"]}},
    {"name": "impact", "description": "What may break when a function, class or file changes, and which tests reach it.", "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]}},
]  # fmt: skip


def _tool(folder: Path, name: str, given: dict) -> str:
    if name == "check_change":
        change = compare(folder, base=str(given.get("base") or ""))
        return check.report(look(change, 40)) if change.paths else "No code is different."
    from app.codegraph.graph import CodeGraph
    from app.coding.graph import _Snapshot

    change = Change(folder)
    graph = CodeGraph(_Snapshot(change.root, [p for p, _ in change.everything()]))
    if name == "context":
        return graph.explore(str(given["question"])[:1000], 20_000)
    if name == "impact":
        nodes = graph.find(str(given["symbol"]))
        return graph.impact_text(str(given["symbol"]), nodes) if nodes else f"Nothing here is called {given['symbol']}"
    raise KeyError(name)


def serve(folder: Path) -> int:
    """An MCP server over standard input and output."""
    out = sys.stdout
    sys.stdout = sys.stderr  # nothing else may write between the messages
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue
        method, params, answer = message.get("method"), message.get("params") or {}, None
        if method == "initialize":
            answer = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "sdlc", "version": "1.0.0"}}
        elif method == "tools/list":
            answer = {"tools": _TOOLS}
        elif method == "ping":
            answer = {}
        elif method == "tools/call":
            try:
                text, failed = _tool(folder, params.get("name", ""), params.get("arguments") or {}), False
            except (NotHere, KeyError, ValueError, OSError, subprocess.SubprocessError) as e:
                text, failed = f"{type(e).__name__}: {e}", True
            answer = {"content": [{"type": "text", "text": text}], "isError": failed}
        reply = {"jsonrpc": "2.0", "id": message["id"], **({"result": answer} if answer is not None else {"error": {"code": -32601, "message": "Unknown method"}})}
        out.write(json.dumps(reply) + "\n")
        out.flush()
    return 0

