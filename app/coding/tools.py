"""The tools the model can call, and the checks around them."""

import asyncio
import difflib
import hashlib
import json
import re
import shlex
import textwrap
import time
from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.coding.graph import LiveGraph
from app.coding.lsp import LSPManager
from app.coding.lsp_client import LSPError
from app.coding.sandbox import network_policy, run_shell, sandbox_mode
from app.coding.workspace import Workspace, WorkspaceError
from app.config import Settings
from app.llm.mcp import Connectors
from app.services.diagnostics import syntax_error


class ToolError(Exception):
    """Something the model can act on. The text goes back to it."""


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    meta: Dict[str, Any] = field(default_factory=dict)


def _tool(name: str, description: str, required: List[str], **props) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


def _s(d: str, **kw) -> dict:
    return {"type": "string", "description": d, **kw}


def _i(d: str) -> dict:
    return {"type": "integer", "description": d}


PATH = _s("Path from the repository root, exactly as shown by the other tools")

READ_TOOLS = [
    _tool("explore_code", "Start here to understand code. Give symbol names or a question. Returns the source of the matching functions "
          "and classes, and who calls them and what they call. That source counts as read, so edit from it directly.", ["query"], query=_s("Symbol names, file names or a question, such as 'UserService login token refresh'")),
    _tool("read_file", "Read a file with line numbers. Use it for config, docs and parts of code that explore_code did not show.", ["path"],
          path=PATH, offset=_i("First line, from 1"), limit=_i("Number of lines, up to 800")),
    _tool("list_files", "List files, optionally filtered by a glob such as 'src/**/*.ts' or '*.toml'.", [], pattern=_s("Glob to match")),
    _tool("search_text", "Search file contents with a regular expression. For strings, config keys and messages; use explore_code for "
          "functions and classes.", ["pattern"], pattern=_s("Extended regular expression"), glob=_s("Only files matching this glob"),
          ignore_case={"type": "boolean", "description": "Ignore upper and lower case"}),
    _tool("code_intel", "Ask the language server about a symbol: where it is defined, every reference, or its type. More exact than "
          "searching. 'impact' lists everything that would be affected by changing it.", ["action", "symbol"],
          action=_s("What to look up", enum=["definition", "references", "hover", "impact"]), symbol=_s("Symbol name"),
          path=_s("File where the symbol appears. Needed for everything except impact."), line=_i("Line near the symbol, if known")),
    _tool("update_plan", "Record the steps of a task that needs several. Send the whole list each time, with one step in_progress.",
          ["steps"], steps={"type": "array", "items": {"type": "object", "required": ["step", "status"], "properties": {
              "step": _s("Short description"), "status": _s("State", enum=["pending", "in_progress", "done"])}}}),
]
WRITE_TOOLS = [
    _tool("edit_file", "Replace text in a file you have read. old_text must match exactly one place, so include enough surrounding "
          "lines. The result reports new syntax or type errors.", ["path", "old_text", "new_text"], path=PATH,
          old_text=_s("Existing text, without line numbers"), new_text=_s("Replacement text"),
          replace_all={"type": "boolean", "description": "Replace every match"}),
    _tool("write_file", "Create a file, or replace one completely. Prefer edit_file for changes to existing files.", ["path", "content"],
          path=PATH, content=_s("Complete file content")),
    _tool("delete_file", "Delete one file.", ["path"], path=PATH),
]


def _command_tool(network: str) -> dict:
    where = "in a sandbox" if network == "on" else "in a sandbox without network access"
    extra = {"network": {"type": "boolean", "description": "Ask the user for network access for this one command. Only for installing "
                         "dependencies or similar. Install Python packages into .venv and everything else inside the project."}}
    return _tool("run_command", f"Run a bash command at the repository root {where}. Use it for tests, builds and linters. Each call "
                 "is a new shell, with the project's .venv and node_modules/.bin on the PATH. Not for reading or editing files.", ["command"],
                 command=_s("The command"), timeout=_i("Seconds, up to 600"), **(extra if network == "ask" else {}))


TEAM_GRAPH = _tool("team_graph", "Query the organization's shared SpannerCG code graph, for code in other repositories.", ["query"],
                   query=_s("Symbol names or a question"), repo=_s("Another indexed repository, such as acme/payments"))
DELEGATE = _tool("delegate", "Give a helper a self-contained question about the code. It reads on its own, changes nothing, and returns "
                 "its findings, so a wide search does not fill your context. Call it several times at once for independent questions. "
                 "Not for something one explore_code call answers.", ["question"],
                 question=_s("What to find out, with every detail the helper needs. It cannot see this conversation."))
FINISH = _tool("finish", "End the task. Call it only when the work is complete and checked.", ["summary"],
               summary=_s("What you changed and why, for the user, in a few plain sentences"),
               unverified_reason=_s("Only if no check could be run: why not"))
READ_ONLY = {"explore_code", "read_file", "list_files", "search_text", "code_intel", "delegate", "team_graph"}
Approve = Callable[..., Awaitable[bool]]  # (kind, **details); kind is edit, command, network or connector

ALIASES = {"file": "path", "file_path": "path", "filepath": "path", "filename": "path", "old_string": "old_text", "new_string": "new_text",
           "old_str": "old_text", "new_str": "new_text", "cmd": "command", "text": "content", "contents": "content", "regex": "pattern",
           "question": "query", "symbols": "query", "plan": "steps"}

_CHECK = re.compile(
    r"\b(pytest|unittest|tox|nox|jest|vitest|mocha|ctest|rspec|phpunit|tsc|mypy|(based)?pyright|eslint|ruff check|node --test|node --check|py_compile|compileall"
    r"|(npm|pnpm|yarn|bun) (run )?(test|build|lint|check|typecheck)[\w:-]*|npx (jest|vitest|tsc|eslint)|go (test|vet|build)"
    r"|cargo (test|check|build|clippy)|mvn|gradlew?|dotnet (test|build)|make|swift (test|build)|python3? \S*test\S*\.py)\b")

# What may stand before the name of the check itself.
_RUNS_CHECK = re.compile(
    r"\s*(?:\w+=\S*\s+|(?:env|time|command|exec|xvfb-run)\s+|timeout\s+(?:-\S+\s+)*\S+\s+|(?:uv|poetry|pipenv|pdm|hatch|rye)\s+run\s+|bundle\s+exec\s+"
    r"|(?:npx|bunx|pnpm|pnpm\s+exec|yarn)\s+(?:-\S+\s+)*|(?:\S*/)?python[\d.]*\s+(?:-[A-Za-z]\s+)*-m\s+|(?:ba)?sh\s+-c\s+)*(?:\S*/)?" + _CHECK.pattern)


_INFO = re.compile(
    r"(?:^|\s)(?:--(?:version|help|co|collect-?only|list[\w-]*|dry-?run|no-run|just-print|recon|showconfig|show-only|fixtures|setup-plan|trace-config|markers|collect|tasks|describe|print-data-base)"
    r"|-(?-i:[hV])|--clean-only)(?:[=\s]|$)", re.I)
_ZERO_TESTS = re.compile(
    r"\b(?:ran 0 tests?|collected 0 items?|no tests? (?:ran|found|collected|to run|files found)|0 tests? (?:executed|collected)"
    r"|tests? run: 0\b|tests?:\s*0 total|running 0 tests?|no test files|0 passing\b|0 tests? passed|0 tests? total|tests?\s+0\b|0 examples?\b|0 tests? found)|^# tests 0\b", re.I | re.M)

_RAN_TESTS = re.compile(
    r"\b(?:(?:running|ran)\s+[1-9]\d* tests?\b|tests? run:\s*[1-9]\d*\b)"
    r"|^ok[ \t]+\S+[ \t]+(?:[\d.]+s|\(cached\))[ \t]*$", re.I | re.M)


def is_check(command: str) -> bool:
    """Would exit code 0 mean the code was really tested or built? '|| true' or a trailing command would hide a failure."""
    if "||" in command:
        return False
    words = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>\n")
    words.whitespace, words.whitespace_split, words.commenters = " \t\r", True, ""
    last, commands = [], [""]  # the simple commands of the last statement; all have to succeed for exit code 0
    try:
        for word in words:
            if not set(word) <= set(";&|()<>\n"):
                commands[-1] += f" {word}"
            elif ";" in word or "\n" in word:
                last, commands = commands if any(commands) else last, [""]
            elif word == "&":
                return False  # nobody waits for it
            elif "&&" in word or "|" in word:
                commands.append("")
    except ValueError:
        return False
    last = commands if any(commands) else last

    def runs(c):
        match = _RUNS_CHECK.match(c)
        if not match or _INFO.search(c):
            return False
        tool = match[1].split()[0]
        args = c[match.end():].split()
        if tool in {"make", "mvn", "gradle", "gradlew", "tsc", "eslint", "jest", "vitest", "mocha", "rspec"} and "-v" in args:
            return False
        dry = {"make": "-n", "go": "-n", "ctest": "-N", "gradle": "-m", "gradlew": "-m"}
        if dry.get(tool) in args or (tool == "go" and any(a.split("=")[0] == "-list" for a in args)):
            return False
        if tool in {"make", "mvn", "gradle", "gradlew"}:
            goals = {a.lower() for a in args if not a.startswith("-") and "=" not in a}
            if goals and goals <= {"help", "version", "list", "tasks", "clean", "distclean", "cleanall"}:
                return False
        return True

    return not any(c.startswith(" !") for c in last) and any(runs(c) for c in last)


def validate(tool: dict, args: Dict[str, Any]) -> Dict[str, Any]:
    """Check arguments against the schema, fixing the slips that are safe to fix."""
    props, out = tool["parameters"]["properties"], {}
    for k, v in args.items():
        k = k if k in props else ALIASES.get(k, k)
        if k not in props or v is None:
            continue
        want = props[k]["type"]
        if want == "integer" and not isinstance(v, int):
            if not re.fullmatch(r"\d+(\.0)?", str(v)):
                raise ToolError(f"{k} must be a whole number")
            v = int(float(v))
        elif want == "boolean" and isinstance(v, str):
            v = v.lower() == "true"
        elif want == "string" and not isinstance(v, str):
            if not isinstance(v, (int, float)):
                raise ToolError(f"{k} must be text")
            v = str(v)
        elif want == "array" and not isinstance(v, list):
            raise ToolError(f"{k} must be a list")
        if "enum" in props[k] and v not in props[k]["enum"]:
            raise ToolError(f"{k} must be one of {', '.join(props[k]['enum'])}")
        out[k] = v
    missing = [r for r in tool["parameters"]["required"] if r not in out]
    if missing:
        raise ToolError(f"{tool['name']} needs {', '.join(missing)}. Call it again with every required argument.")
    return out


def apply_edit(text: str, old: str, new: str, replace_all: bool) -> Tuple[str, str]:
    """Returns (new text, note). Accepts differences in whitespace only when a single place matches."""
    if not old:
        raise ToolError("old_text is empty. Use write_file to create a file.")
    if old == new:
        raise ToolError("old_text and new_text are the same, so nothing would change. To add lines, give an existing line as old_text "
                        "and that line plus the new ones as new_text. If the file is broken, read it again first.")
    if old.endswith("\n") and new and not new.endswith("\n"):
        new += "\n"  # otherwise the next line would be glued onto the last new one
    count = text.count(old)
    if count == 1 and _splits_a_word(text, old):
        raise ToolError("old_text ends or starts in the middle of a word or number, so replacing it would leave a piece behind. "
                        + _closest(text.split("\n"), old.strip("\n").split("\n")))
    if count == 1 or (count and replace_all):
        return text.replace(old, new), f"{count} places" if count > 1 else ""
    if count > 1:
        at = [str(text[:m.start()].count("\n") + 1) for m in re.finditer(re.escape(old), text)][:10]
        raise ToolError(f"old_text matches {count} places (lines {', '.join(at)}). Add surrounding lines, or set replace_all.")

    if re.match(r"\s*\d+\t", old):  # copied with the line numbers from read_file
        strip = lambda t: re.sub(r"^\s*\d+\t", "", t, flags=re.M)  # noqa: E731
        return apply_edit(text, strip(old), strip(new), replace_all)

    lines, want = text.split("\n"), old.strip("\n").split("\n")
    for key, note in ((str.rstrip, ""), (str.strip, "matched despite different indentation")):
        target = [key(w) for w in want]
        if not any(target):
            break
        hits = [i for i in range(len(lines) - len(want) + 1) if [key(ln) for ln in lines[i:i + len(want)]] == target]
        if len(hits) == 1:
            return _splice(lines, hits[0], hits[0] + len(want), want, new, key is str.strip), note
    if len(want) == 1 and len(want[0].strip()) > 5 and text.count(want[0].strip()) == 1 and not _splits_a_word(text, want[0].strip()):  # part of a line, wrongly indented
        return text.replace(want[0].strip(), new.strip()), "matched despite different indentation"
    # Blank lines are the detail models lose most often when they copy a longer block.
    solid = [(i, ln.strip()) for i, ln in enumerate(lines) if ln.strip()]
    target = [w.strip() for w in want if w.strip()]
    hits = [n for n in range(len(solid) - len(target) + 1) if [t for _, t in solid[n:n + len(target)]] == target] if len(target) > 1 else []
    if len(hits) == 1:
        first, last = solid[hits[0]][0], solid[hits[0] + len(target) - 1][0]
        return _splice(lines, first, last + 1, want, new, True), "matched despite different blank lines"
    if len(new.strip()) > 8 and new.strip("\n") in text:
        raise ToolError("The file already contains new_text, so this change is already made. Move on to the next step.")
    short = " Use only the 1 to 5 lines that change as old_text." if len(want) > 8 else ""
    raise ToolError(f"old_text was not found.{short} " + _closest(lines, want))


def _splice(lines: List[str], start: int, end: int, want: List[str], new: str, reindent: bool) -> str:
    """Replace lines[start:end], moving the new text to the indentation that is really in the file."""
    body = new.strip("\n").split("\n") if new.strip("\n") else []
    if reindent and body:
        first = next(j for j, w in enumerate(want) if w.strip())
        found = next(ln for ln in lines[start:end] if ln.strip())
        has, had = _indent(found), _indent(want[first])
        if not had or not all(b.startswith(had) for b in body if b.strip()):  # the new text has an indentation of its own
            body, had = textwrap.dedent("\n".join(body)).split("\n"), ""
        body = [has + b.removeprefix(had) if b.strip() else b for b in body]
    return "\n".join(lines[:start] + body + lines[end:])


def _splits_a_word(text: str, part: str) -> bool:
    """Does the only match of `part` begin or end inside a longer name or number, like `== 3` in `== 300`?"""
    at = text.find(part)
    end = at + len(part)
    return bool(re.match(r"\w\w", text[max(0, at - 1):at + 1]) if at else False) or bool(re.match(r"\w\w", text[end - 1:end + 1]))


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _closest(lines: List[str], want: List[str]) -> str:
    anchor = max((w.strip() for w in want), key=len)
    near = difflib.get_close_matches(anchor, [ln.strip() for ln in lines if ln.strip()], n=1, cutoff=0.6)
    if not near:
        return "Nothing similar is in the file, so read it again."
    i = next(i for i, ln in enumerate(lines) if ln.strip() == near[0])
    a, b = max(0, i - 3), min(len(lines), i + len(want) + 3)
    return "The closest text is:\n" + "\n".join(f"{n + 1}\t{lines[n]}" for n in range(a, b))


def _now_reads(before: str, after: str, limit: int = 14) -> str:
    """The changed lines as they are now. An edit that matched only part of a line leaves the rest of it, and seeing that is the cure."""
    old, new = before.splitlines(), after.splitlines()
    a = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), min(len(old), len(new)))
    tail = next((i for i, (x, y) in enumerate(zip(reversed(old[a:]), reversed(new[a:]))) if x != y), min(len(old), len(new)) - a)
    first, last = max(0, a - 1), min(len(new), len(new) - tail + 1)
    rows = [f"{i + 1}\t{new[i][:300]}" for i in range(first, last)]
    return "\nIt now reads:\n" + "\n".join(rows if len(rows) <= limit else [*rows[:limit - 4], "...", *rows[-3:]])


class Toolbox:
    def __init__(self, ws: Workspace, graph: LiveGraph, lsp: LSPManager, home: Path, mode: str, settings: Settings,
                 approve: Approve, on_plan: Callable[[list], Awaitable[None]], output_cap: int = 16_000,
                 hide: Callable[[str], str] = lambda text: text, connectors: Optional[Connectors] = None):
        self.settings, self.connectors = settings, connectors
        self.sandbox, self.network = sandbox_mode(settings), network_policy(settings)
        self.ws, self.graph, self.lsp, self.home = ws, graph, lsp, home
        self.approve, self.on_plan, self.cap = approve, on_plan, output_cap
        self.hide = hide                        # takes the project's own secrets out of what the model sees
        self.helper: Optional[Callable[[str], Awaitable[str]]] = None  # set by the agent; runs one delegated question
        self.set_mode(mode)
        self.plan: List[dict] = []
        self.seen: Dict[str, str] = {}          # path -> hash of the content the model last saw
        self.edited: set = set()
        self.baseline: Dict[str, Counter] = {}  # errors that were there before this run touched the file
        self.checks: List[dict] = []

    def set_mode(self, mode: str) -> None:
        """build changes code, plan and helper only read."""
        extra = [DELEGATE] if mode != "helper" else []
        extra += [TEAM_GRAPH] if self.settings.spannercg_command else []
        if mode == "build":
            extra += WRITE_TOOLS + ([_command_tool(self.network)] if self.sandbox != "off" else [])
        if mode != "helper" and self.connectors:
            extra += self.connectors.definitions()
        read = [t for t in READ_TOOLS if mode != "helper" or t["name"] != "update_plan"]
        self.specs = read + extra + [FINISH]
        self.by_name = {t["name"]: t for t in self.specs}

    def for_helper(self) -> "Toolbox":
        """The same code, a fresh memory of what was read, and no way to change anything."""
        return Toolbox(self.ws, self.graph, self.lsp, self.home, "helper", self.settings, self.approve, self.on_plan, self.cap, self.hide)

    async def run(self, name: str, args: Optional[dict]) -> ToolResult:
        result = await self._run(name, args)
        result.content = self.hide(result.content)
        return result

    async def _run(self, name: str, args: Optional[dict]) -> ToolResult:
        spec = self.by_name.get(name)
        try:
            if spec is None:
                near = difflib.get_close_matches(name, self.by_name, n=1)
                raise ToolError(f"There is no tool called {name}.{f' Did you mean {near[0]}?' if near else ''} "
                                f"Available: {', '.join(self.by_name)}")
            if args is None:
                raise ToolError("The arguments were not valid JSON. If the content is long, write the file in smaller edits.")
            if self.connectors and name in self.connectors:
                return await self._connector(name, args)
            result = await getattr(self, f"_{name}")(**validate(spec, args))
            return result if isinstance(result, ToolResult) else ToolResult(result)
        except (ToolError, WorkspaceError, LSPError, ValueError) as e:
            return ToolResult(str(e), is_error=True)
        except OSError as e:
            return ToolResult(f"{e.strerror or e}: {args.get('path', '')}", is_error=True)

    def _clip(self, text: str, hint: str = "") -> str:
        if len(text) <= self.cap:
            return text
        return text[:self.cap * 2 // 3] + f"\n[{len(text) - self.cap} characters not shown{'. ' + hint if hint else ''}]\n" + text[-self.cap // 3:]

    # ---- reading -------------------------------------------------------------

    async def _explore_code(self, query: str) -> str:
        text, paths = await asyncio.to_thread(self.graph.explore, query, self.cap)
        for path in paths:
            self._saw(path)
        return text

    def _saw(self, rel: str) -> None:
        self.seen[rel] = hashlib.sha1((self.ws.repo / rel).read_bytes()).hexdigest()

    async def _read_file(self, path: str, offset: int = 1, limit: int = 400) -> str:
        p = self.ws.path(path)
        if p.is_dir():
            return await self._list_files(f"{path.strip('/')}/*" if path.strip("./") else "*")
        if not p.exists():
            raise await self._missing(path)
        data = p.read_bytes()
        if b"\0" in data[:8000]:
            raise ToolError(f"{path} is a binary file ({len(data)} bytes)")
        lines = data.decode("utf-8", "replace").split("\n")
        start = max(1, offset)
        out, size, end = [], 0, start - 1
        for i in range(start, min(len(lines), start + min(max(limit, 1), 800) - 1) + 1):
            line = f"{i}\t{lines[i - 1][:2000]}"
            size += len(line) + 1
            if size > self.cap and out:
                break
            out.append(line)
            end = i
        self._saw(self.ws.rel(p))
        if not out:
            return f"[{path} has {len(lines)} lines]"
        return "\n".join(out) + (f"\n[lines {start}-{end} of {len(lines)}. Continue with offset={end + 1}]" if end < len(lines) else "")

    async def _missing(self, path: str, otherwise: str = "") -> ToolError:
        """Name the file the model probably meant. Models often add or drop a leading folder."""
        files = await self.ws.files()
        same = [f for f in files if f.rsplit("/", 1)[-1] == Path(path).name] or difflib.get_close_matches(path, files, n=3)
        if len(same) == 1:
            return ToolError(f"{path} does not exist. The file is {same[0]}. Use that path.")
        return ToolError(f"{path} does not exist. " + (f"Did you mean {', '.join(same[:4])}?" if same else otherwise))

    async def _list_files(self, pattern: str = "") -> str:
        files = await self.ws.files()
        if pattern:
            flat = pattern.replace("**/", "*").replace("**", "*").removeprefix("./")
            files = [f for f in files if fnmatch(f, flat) or fnmatch(f, pattern.replace("**/", "")) or ("/" not in pattern and fnmatch(f.rsplit("/", 1)[-1], pattern))]
        if not files:
            return "No files match" if pattern else "The repository is empty"
        return "\n".join(files[:400]) + (f"\n[{len(files) - 400} more. Narrow the pattern.]" if len(files) > 400 else "")

    async def _search_text(self, pattern: str, glob: str = "", ignore_case: bool = False) -> str:
        spec = [f":(glob){glob if '/' in glob else '**/' + glob}"] if glob else []
        out = await self.ws.git("grep", "-nIE", "--untracked", "--no-color", "-m", "50", *(["-i"] if ignore_case else []), "-e", pattern,
                                "--", *spec, check=False, timeout=30)
        rows = [r[:300] for r in out.splitlines()]
        if not rows:
            return "No matches"
        return self._clip("\n".join(rows[:200]) + (f"\n[{len(rows) - 200} more matches]" if len(rows) > 200 else ""), "Narrow the pattern or glob")

    async def _code_intel(self, action: str, symbol: str, path: str = "", line: int = 0) -> str:
        if action == "impact":
            return self._clip(await asyncio.to_thread(self.graph.impact, symbol))
        if not path:
            nodes = await asyncio.to_thread(self.graph.find, symbol)
            if not nodes:
                raise ToolError(f"No symbol named {symbol}. Give the path of a file where it appears.")
            path, line = nodes[0].path, line or nodes[0].start
        rel = self.ws.rel(self.ws.path(path))
        if not (self.ws.repo / rel).is_file():
            raise await self._missing(path)
        try:
            return self._clip(await self.lsp.query(action, rel, symbol, line))
        except LSPError as e:  # fall back to the graph instead of failing
            nodes = await asyncio.to_thread(self.graph.find, symbol)
            if not nodes:
                raise
            if action == "references":
                rows = [f"{n.path}:{ln}: {kind} from {n.name}" for n, kind, ln in await asyncio.to_thread(self.graph.users_of, symbol)]
            else:
                rows = [f"{n.where}: {n.signature}" for n in nodes]
            return f"[{e}. From the code graph instead:]\n" + ("\n".join(rows) or "nothing found")

    async def _delegate(self, question: str) -> str:
        if not self.helper:
            raise ToolError("Helpers are not available here. Look it up yourself.")
        return self._clip(await self.helper(question))

    async def _team_graph(self, query: str, repo: str = "") -> str:
        if repo and not re.fullmatch(r"\w[\w.-]*(/\w[\w.-]*)*", repo):
            raise ToolError("repo must look like owner/name")
        # The user's own installation: it needs their environment to reach Google Cloud.
        proc = await asyncio.create_subprocess_exec(
            self.settings.spannercg_command, "explore", *(["--repo", repo] if repo else []), "--", query,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 60)
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            proc.kill()
            await proc.wait()
            if isinstance(e, asyncio.CancelledError):
                raise
            raise ToolError("SpannerCG did not answer in time. Use explore_code.")
        text = out.decode("utf-8", "replace")
        if proc.returncode:
            raise ToolError(f"SpannerCG failed: {text.strip()[-400:]}")
        return self._clip(text)

    async def _connector(self, name: str, args: dict) -> ToolResult:
        """A tool of a server the user connected. It acts outside the sandbox, so it is asked for like a command."""
        if not await self.approve("connector", text=f"{name} {json.dumps(args, ensure_ascii=False)[:2000]}"):
            raise ToolError("The user did not allow this. Continue without it.")
        return ToolResult(self._clip(await asyncio.to_thread(self.connectors.run, name, args)))

    async def _update_plan(self, steps: list) -> str:
        clean = [{"step": str(s.get("step", ""))[:200], "status": s.get("status") if s.get("status") in ("in_progress", "done") else "pending"}
                 for s in steps if isinstance(s, dict) and s.get("step")]
        if not clean:
            raise ToolError("Each step needs a step and a status")
        self.plan = clean[:20]
        await self.on_plan(self.plan)
        return "Plan saved"

    # ---- writing -------------------------------------------------------------

    def _require_read(self, p: Path, rel: str) -> None:
        if rel not in self.seen:
            raise ToolError(f"Read {rel} before changing it")
        if self.seen[rel] != hashlib.sha1(p.read_bytes()).hexdigest():
            raise ToolError(f"{rel} changed since you read it. Read it again.")

    async def _edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> ToolResult:
        p = self.ws.path(path, write=True)
        if not p.is_file():
            raise await self._missing(path, "Use write_file to create it.")
        rel = self.ws.rel(p)
        self._require_read(p, rel)
        raw = p.read_bytes().decode("utf-8")
        crlf = "\r\n" in raw
        after, note = apply_edit(raw.replace("\r\n", "\n"), old_text.replace("\r\n", "\n"), new_text.replace("\r\n", "\n"), replace_all)
        return await self._save(p, rel, after.replace("\n", "\r\n") if crlf else after, note, show=True)

    async def _write_file(self, path: str, content: str) -> ToolResult:
        p = self.ws.path(path, write=True)
        if p.is_dir():
            raise ToolError(f"{path} is a folder")
        rel = p.relative_to(self.ws.repo.resolve()).as_posix()
        if p.exists():
            self._require_read(p, rel)
        return await self._save(p, rel, content, "")

    async def _delete_file(self, path: str) -> ToolResult:
        p = self.ws.path(path, write=True)
        if not p.is_file():
            raise await self._missing(path)
        rel = self.ws.rel(p)
        users = await asyncio.to_thread(self.graph.files_using, rel)
        await self._allow_edit(rel, f"Delete {rel}", "")
        p.unlink()
        self.lsp.forget(rel)
        self.edited.discard(rel)
        used = f" Still used by {', '.join(users[:8])}." if users else ""
        return ToolResult(f"Deleted {rel}.{used}", meta={"path": rel})

    async def _save(self, p: Path, rel: str, text: str, note: str, show: bool = False) -> ToolResult:
        if rel not in self.baseline:
            self.baseline[rel] = Counter(m for _, m in await self._errors(rel)) if p.exists() else Counter()
        existed = p.exists()
        raw = p.read_bytes() if existed else b""
        before = raw.decode("utf-8", "replace")
        diff = "\n".join(list(difflib.unified_diff(before.splitlines(), text.splitlines(), rel, rel, lineterm="", n=2))[2:])
        await self._allow_edit(rel, f"{'Change' if existed else 'Create'} {rel}", diff)
        if (p.read_bytes() if p.exists() else b"") != raw:  # the user may have saved it while deciding
            raise ToolError(f"{rel} was changed by someone else in the meantime. Read it again.")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        self._saw(rel)
        self.edited.add(rel)
        rows = diff.split("\n")
        meta = {"path": rel, "diff": diff[:6000], "added": sum(d[:1] == "+" for d in rows), "removed": sum(d[:1] == "-" for d in rows)}
        problems = await self.new_errors(rel)
        meta["errors"] = len(problems)
        after = text
        text = f"Saved {rel} (+{meta['added']} -{meta['removed']}){', ' + note if note else ''}."
        if show:
            text += _now_reads(before, after)
        if problems:
            text += "\nNew problems:\n" + "\n".join(f"  line {ln}: {msg}" for ln, msg in problems[:12])
        return ToolResult(text, meta=meta)

    async def _allow_edit(self, rel: str, what: str, diff: str) -> None:
        if not await self.approve("edit", path=rel, text=what, diff=diff[:20_000]):
            raise ToolError(f"The user did not allow this change to {rel}. Do not repeat it. Try what they would accept, or finish and explain.")

    async def _errors(self, rel: str) -> List[Tuple[int, str]]:
        _, problem = await asyncio.to_thread(syntax_error, rel, (self.ws.repo / rel).read_text("utf-8", "replace"))
        if problem:
            at = re.search(r"line (\d+)", problem) or re.match(re.escape(rel) + r":(\d+):", problem)
            text = re.sub(r"^:?(\d+:)? ?", "", problem.removeprefix(rel))
            return [(int(at[1]) if at else 1, text if "syntax" in text.lower() else f"syntax error: {text}")]
        return await self.lsp.errors(rel) or []

    async def new_errors(self, rel: str) -> List[Tuple[int, str]]:
        """Errors this run introduced, compared by message because line numbers move."""
        left, out = Counter(self.baseline.get(rel, Counter())), []
        for ln, msg in await self._errors(rel):
            if left[msg] > 0:
                left[msg] -= 1
            else:
                out.append((ln, msg))
        return out

    # ---- commands ------------------------------------------------------------

    async def _run_command(self, command: str, timeout: int = 0, network: bool = False) -> ToolResult:
        asked = time.monotonic()
        network = network and self.network == "ask"
        allowed = await self.approve("network" if network else "command", text=command)
        waited = round((time.monotonic() - asked) * 1000)  # the user's time, not the command's
        if not allowed:
            raise ToolError("The user did not allow this command. Do not try it again in another form. Continue without it, or finish and say what is left.")
        before = {c["path"] for c in await self.ws.changes()}
        limit = min(timeout or self.settings.command_timeout_seconds, 600)
        code, out, timed_out = await run_shell(command, self.ws.repo, self.home, limit, mode=self.sandbox,
                                               net=network or self.network == "on", own_folder=self.ws.in_place)
        after = {c["path"] for c in await self.ws.changes()}
        if after:
            self.lsp.files_changed(sorted(after))
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out).strip()
        check = is_check(command) and (not _ZERO_TESTS.search(text) or bool(_RAN_TESTS.search(text)))
        if check:
            self.checks.append({"command": command, "exit": code, "tree": await self.ws.tree()})
        head = f"timed out after {limit}s" if timed_out else f"exit code {code}"
        created = sorted(after - before)
        extra = f"\n[the command also changed: {', '.join(created[:10])}]" if created else ""
        if code and not network and re.search(r"Could not resolve host|ENOTFOUND|EAI_AGAIN|name resolution|NameResolutionError|network is unreachable"
                                              r"|nodename nor servname|from versions: none|Failed to establish a new connection", text):
            extra += ("\n[this command had no network access. Set network to true to ask the user for it]" if self.network == "ask"
                      else "\n[commands have no network access here, so packages cannot be installed]")
        return ToolResult(f"[{head}]\n{self._clip(text) or '(no output)'}{extra}", is_error=code != 0,
                          meta={"exit": code, "command": command, "check": check, "waited_ms": waited, "network": network})

    async def passing_check(self) -> Optional[dict]:
        """The latest test or build that passed on exactly the code as it is now."""
        tree = await self.ws.tree()
        same = [c for c in self.checks if c["tree"] == tree]
        return same[-1] if same and same[-1]["exit"] == 0 else None
