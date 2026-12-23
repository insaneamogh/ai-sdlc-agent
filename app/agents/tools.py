"""What an agent can do: query the code graph, read, edit, check and test its working copy.

The built-in tools are confined to a temporary copy of the repository. They cannot reach the
network, the app's files or the user's GitHub account. Tools of MCP servers come on top, only
when the user connected them.
"""

import fnmatch
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Type

from pydantic import BaseModel, Field

from app.codegraph import lsp
from app.codegraph.graph import CodeGraph, FactsCache
from app.config import Settings
from app.llm.mcp import Connectors
from app.schemas.pipeline import FileEdit, RepoPath
from app.services.changes import apply_edits
from app.services.diagnostics import run_tests, syntax_error
from app.services.repo_context import NOISE, SECRET, is_test
from app.services.sandbox import execution_mode, why_off
from app.services.workspace import Workspace

MAX_RESULT = 24_000
MAX_WRITE = 200_000


class Explore(BaseModel):
    query: str = Field(description="Symbol names, or a question such as 'how are sessions refreshed'", max_length=1000)


class Impact(BaseModel):
    symbol: str = Field(description="A function, class or Class.method")


class Search(BaseModel):
    text: str = Field(
        description="Literal text, case-insensitive. Separate alternatives with |", min_length=2, max_length=300
    )
    glob: str = Field("*", description="Only files matching this, e.g. src/*.py")


class ListFiles(BaseModel):
    glob: str = Field("*", description="e.g. src/* or *.toml")


class ReadFile(BaseModel):
    path: str
    start: int = Field(1, ge=1, description="First line")
    end: Optional[int] = Field(None, ge=1, description="Last line; by default 400 lines are shown")


class EditFile(BaseModel):
    path: RepoPath
    search: str = Field(description="Text copied exactly from the file. It must occur exactly once", min_length=1)
    replace: str


class ReplaceSymbol(BaseModel):
    path: RepoPath
    symbol: str = Field(description="A function, class or Class.method defined in the file")
    content: str = Field(description="The complete new definition, including decorators. Empty deletes it")


class WriteFile(BaseModel):
    path: RepoPath
    content: str = Field(description="The complete file", max_length=MAX_WRITE)


class DeleteFile(BaseModel):
    path: RepoPath


class CheckCode(BaseModel):
    pass


class RunTests(BaseModel):
    paths: List[RepoPath] = Field([], description="Test files. Empty: the tests that reach your changes")


class TeamGraph(BaseModel):
    query: str = Field(max_length=500)
    repo: str = Field(
        "", pattern=r"^(\w[\w.-]*(/\w[\w.-]*)*)?$", description="Another indexed repository, e.g. acme/payments"
    )


class Toolbox:
    """The tools of one agent step. `writes` is False for agents that only read."""

    def __init__(
        self,
        workspace: Workspace,
        settings: Settings,
        cache: Optional[FactsCache] = None,
        writes: bool = True,
        may_edit: Optional[Callable[[str], Optional[str]]] = None,
        connectors: Optional[Connectors] = None,
    ):
        self.workspace, self.settings, self.cache = workspace, settings, cache
        self.mode = execution_mode(settings)
        self._may_edit = may_edit or (lambda path: None)
        self._graph: Optional[CodeGraph] = None
        self._graph_version = -1
        self._used = 0
        self.connectors = connectors
        self.tests_ran = False
        self._tools: Dict[str, tuple] = {}

        def add(function: Callable, arguments: Type[BaseModel], description: str) -> None:
            self._tools[function.__name__] = (function, arguments, description)

        if workspace.base:
            add(
                self.explore,
                Explore,
                "Start here. Finds the code for a question or for symbol names, and returns its source together with its callers and callees. One call usually replaces several searches and file reads.",
            )
            add(
                self.impact,
                Impact,
                "Everything that depends on a symbol, directly or indirectly, and the tests that reach it. Use before changing a signature or behaviour.",
            )
            add(
                self.search,
                Search,
                "Find literal text in all files. For strings, configuration and anything that is not a symbol.",
            )
            add(self.list_files, ListFiles, "List file paths.")
        add(self.read_file, ReadFile, "Read lines of a file. Prefer explore for code.")
        if settings.spannercg_command and workspace.base:
            add(
                self.team_graph,
                TeamGraph,
                "Query the organization's shared SpannerCG code graph, for code in other repositories.",
            )
        if writes:
            add(self.edit_file, EditFile, "Replace one exact piece of text in a file.")
            add(
                self.replace_symbol,
                ReplaceSymbol,
                "Replace a whole function, method or class by name, leaving the rest of the file untouched.",
            )
            add(self.write_file, WriteFile, "Create a file.")
            add(self.delete_file, DeleteFile, "Delete a file.")
            add(
                self.check_code,
                CheckCode,
                "Check your changes: syntax, then type and name errors that were not there before.",
            )
            if self.mode != "off":
                add(self.run_tests, RunTests, "Run tests against your working copy, in an isolated copy of it.")

    def definitions(self) -> List[dict]:
        result = []
        for name, (_, arguments, description) in self._tools.items():
            schema = arguments.model_json_schema()
            schema.pop("title", None)
            for field in schema.get("properties", {}).values():
                field.pop("title", None)
            result.append({"name": name, "description": description, "parameters": schema})
        return result + (self.connectors.definitions() if self.connectors else [])

    def run(self, name: str, arguments: dict) -> str:
        """The tool's answer. Raises ValueError with something the model can act on."""
        external = self.connectors is not None and name in self.connectors
        if name not in self._tools and not external:
            raise ValueError(f"there is no tool named {name}. Available: {', '.join(self._tools)}")
        left = self.settings.max_tool_chars - self._used
        if external and left > 0:
            text = self.connectors.run(name, arguments)
        elif not external:
            function, model, _ = self._tools[name]
            text = function(**dict(model.model_validate(arguments)))
        if (
            left <= 0
            and external
            or left <= 0
            and name in ("explore", "impact", "search", "list_files", "read_file", "team_graph")
        ):
            return "The reading budget of this step is used up. Work with what you have and finish."
        if len(text) > MAX_RESULT:
            text = text[:MAX_RESULT] + f"\n[... {len(text) - MAX_RESULT} more characters; narrow the request ...]"
        self._used += len(text)
        return text

    @property
    def graph(self) -> CodeGraph:
        """The graph of the working copy as it is now."""
        if self._graph_version != self.workspace.version:
            self._graph = CodeGraph(self.workspace, self.cache)
            self._graph_version = self.workspace.version
        return self._graph

    # -- reading -----------------------------------------------------------

    def explore(self, query: str) -> str:
        return self.graph.explore(query, MAX_RESULT - 2_000)

    def impact(self, symbol: str) -> str:
        nodes = self.graph.find(symbol)
        if not nodes:
            raise ValueError(f"no symbol named {symbol!r}. Use explore to find it")
        graph = self.graph
        distance = graph.impact(nodes)
        lines = ["Defined at: " + ", ".join(graph.label(n) for n in nodes)]
        for depth in sorted(set(distance.values()) - {0}):
            labels = [graph.label(n) for n, d in distance.items() if d == depth and not is_test(graph.files[n])]
            if labels:
                lines.append(f"{'Direct' if depth == 1 else f'{depth} steps away'}: " + ", ".join(labels[:40]))
        lines.append("Tests: " + (", ".join(graph.tests_reaching(nodes)) or "none reach it"))
        return "\n".join(lines)

    def search(self, text: str, glob: str) -> str:
        wanted = [t.lower() for t in text.split("|") if t]
        found, total = [], 0
        for path in self.workspace.paths:
            if not fnmatch.fnmatch(path, glob) or path.rsplit("/", 1)[-1].lower() in NOISE:
                continue
            for number, line in enumerate((self.workspace.read(path) or "").split("\n"), 1):
                if any(t in line.lower() for t in wanted):
                    total += 1
                    if len(found) < 100:
                        found.append(f"{path}:{number}: {line.strip()[:200]}")
        if not found:
            return "No matches."
        return "\n".join(found) + (f"\n[{total - len(found)} more matches]" if total > len(found) else "")

    def list_files(self, glob: str) -> str:
        paths = [p for p in self.workspace.paths if fnmatch.fnmatch(p, glob)]
        return (
            "\n".join(paths[:500]) + (f"\n[{len(paths) - 500} more]" if len(paths) > 500 else "") or "No files match."
        )

    def _existing(self, path: str) -> str:
        """The text of a file in the working copy."""
        path = str(FilePath(path=path).path)
        text = self.workspace.read(path)
        if text is None:
            known = [p for p in self.workspace.paths if p.rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1]]
            hint = f" Did you mean {', '.join(known[:3])}?" if known and path not in known else ""
            raise ValueError(f"{path} is not a readable text file in the repository.{hint}")
        return text

    def read_file(self, path: str, start: int, end: Optional[int]) -> str:
        lines = self._existing(path).split("\n")
        if start > len(lines):
            raise ValueError(f"{path} has only {len(lines)} lines")
        end = min(end or start + 399, len(lines))
        return f"{path}, lines {start}-{end} of {len(lines)}:\n" + "\n".join(lines[start - 1 : end])

    def team_graph(self, query: str, repo: str) -> str:
        command = [self.settings.spannercg_command, "explore", *(["--repo", repo] if repo else []), "--", query]
        try:
            # The user's own installation: it needs their environment to reach Google Cloud.
            done = subprocess.run(command, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"SpannerCG is not reachable: {type(exc).__name__}") from exc
        if done.returncode:
            raise ValueError(f"SpannerCG failed: {(done.stderr or done.stdout)[-500:]}")
        return done.stdout

    # -- writing -----------------------------------------------------------

    def _allow(self, path: str) -> None:
        if SECRET.search(path.rsplit("/", 1)[-1]):
            raise ValueError(f"{path} looks like a secret and cannot be changed")
        reason = self._may_edit(path)
        if reason:
            raise ValueError(reason)

    def _save(self, path: str, content: str) -> str:
        self.workspace.write(path, content)
        checked, problem = syntax_error(path, content)
        return f"Saved {path}." + (f" But it no longer parses: {problem}" if problem else "")

    def edit_file(self, path: str, search: str, replace: str) -> str:
        self._allow(path)
        return self._save(path, apply_edits(path, self._existing(path), [FileEdit(search=search, replace=replace)]))

    def replace_symbol(self, path: str, symbol: str, content: str) -> str:
        self._allow(path)
        text = self._existing(path)
        nodes = self.graph.find(symbol, path)
        if len(nodes) != 1:
            names = [s.name for s in self.graph.facts[path].symbols][:60] if path in self.graph.facts else []
            problem = "is defined more than once; use Class.method or edit_file" if nodes else "is not defined"
            raise ValueError(f"{symbol} {problem} in {path}. Symbols there: {', '.join(names) or 'none'}")
        found = self.graph.symbols[nodes[0]]
        source = text.encode("utf-8")
        line_start = source.rfind(b"\n", 0, found.start_byte) + 1
        indent = source[line_start : found.start_byte].decode("utf-8")
        content = content.strip("\n")
        if not indent.strip() and content:  # accept the definition with or without its indentation
            lines = content.split("\n")
            if not lines[0].startswith(indent):
                lines = [indent + line if line.strip() else line for line in lines]
            content = "\n".join(lines)
        elif indent.strip():
            line_start = found.start_byte
        if b"\r\n" in source:
            content = content.replace("\r\n", "\n").replace("\n", "\r\n")
        result = source[:line_start] + content.encode("utf-8") + source[found.end_byte :]
        return self._save(path, result.decode("utf-8"))

    def write_file(self, path: str, content: str) -> str:
        self._allow(path)
        if self.workspace.exists(path) and path not in self.workspace.tool_changes():
            raise ValueError(f"{path} already exists; use edit_file or replace_symbol")
        return self._save(path, content)

    def delete_file(self, path: str) -> str:
        self._allow(path)
        self._existing(path)
        self.workspace.write(path, None)
        return f"Deleted {path}."

    # -- checking ----------------------------------------------------------

    def check_code(self) -> str:
        changed = self.workspace.changed_texts()
        if not changed:
            return "You have not changed anything yet."
        problems = [p for path, (_, text) in changed.items() if (p := syntax_error(path, text)[1])]
        if problems:
            return "Syntax errors:\n" + "\n".join(problems)
        errors, unchecked = lsp.new_errors(self.workspace.root, changed, self.mode)
        note = f"\nOnly the syntax was checked for: {', '.join(unchecked)}" if unchecked else ""
        if errors:
            return "New errors:\n" + "\n".join(errors[:50]) + note
        return f"No new errors in {len(changed)} changed file(s)." + note

    def run_tests(self, paths: List[str]) -> str:
        if self.mode == "off":
            raise ValueError(f"tests cannot run: {why_off(self.settings)}")
        if not paths:
            changed = {p: t for p, t in self.workspace.changed_texts().items()}
            nodes = self.graph.changed_symbols(changed)
            paths = self.graph.tests_reaching(nodes) + [p for p in changed if is_test(p)]
            paths = list(dict.fromkeys(paths))[:40]
            if not paths:
                return "No test reaches your changes. Name the test files to run."
        files = {path: self._existing(path) for path in paths}
        with tempfile.TemporaryDirectory(prefix="sdlc-test-") as folder:
            copy = Path(folder).resolve()
            shutil.copytree(self.workspace.root, copy, dirs_exist_ok=True, symlinks=True)
            timeout = self.settings.test_timeout_seconds
            passed, output, unsupported, problems = run_tests(files, copy, self.mode, timeout, self.settings)
        note = f"\nNot run, because they have no supported runner: {', '.join(unsupported)}" if unsupported else ""
        note += "".join(f"\nNote: {problem}" for problem in problems)
        self.tests_ran = self.tests_ran or passed is not None
        title = {True: "All tests passed.", False: "Tests failed.", None: "The tests did not finish."}[passed]
        if passed is None and len(unsupported) == len(files):
            return "No tests ran." + note
        return f"{title}{note}\n{output[-12_000:]}"


class FilePath(BaseModel):
    path: RepoPath
