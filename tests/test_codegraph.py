"""The code graph, language server, tools and sandbox on small real files."""

import socket
import subprocess
import sys

import pytest

from app.agents.tools import Toolbox
from app.codegraph import lsp
from app.codegraph.graph import CodeGraph, FactsCache
from app.codegraph.parser import parse
from app.config import get_settings
from app.services import sandbox
from app.services.diagnostics import syntax_error
from app.services.repo_context import RepoSnapshot
from app.services.workspace import Workspace

FILES = {
    "shop/__init__.py": "",
    "shop/money.py": "def convert(amount, rate):\n    return amount * rate\n",
    "shop/cart.py": (
        "from shop.money import convert\nfrom shop import base\n\n\n"
        "class Cart(base.Store):\n    def total(self):\n        return convert(self.sum(), 2)\n\n"
        "    def sum(self):\n        return 1\n"
    ),
    "shop/base.py": "class Store:\n    def save(self):\n        return True\n",
    "shop/unrelated.py": "def convert(text):\n    return text.upper()\n",
    "tests/test_cart.py": "from shop.cart import Cart\n\n\ndef test_total():\n    assert Cart().total() == 2\n",
    "web/api.ts": "export function load(id: string) { return fetch(id) }\n",
    "web/App.tsx": "import { load as get } from './api'\nexport const App = () => { get('x'); return <p/> }\n",
}


@pytest.fixture
def repo(tmp_path):
    for path, text in FILES.items():
        target = tmp_path / "repo" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return RepoSnapshot(tmp_path / "repo")


def names(graph, nodes):
    return {graph.label(n).split(" (")[0] for n in nodes}


def test_links_follow_imports_not_names(repo):
    graph = CodeGraph(repo)
    target = graph.find("convert", "shop/money.py")
    assert names(graph, [e.target for e in graph.into[target[0]] if e.kind == "call"]) == {"Cart.total"}
    assert not graph.into[graph.find("convert", "shop/unrelated.py")[0]]
    assert names(graph, [e.target for e in graph.into[graph.find("load")[0]] if e.kind == "call"]) == {"App"}
    base = graph.into[graph.find("Store")[0]]
    assert ("Cart", "inherit") in {(graph.symbols[e.target].name, e.kind) for e in base if graph.symbols[e.target]}


def test_impact_reaches_tests(repo):
    graph = CodeGraph(repo)
    assert graph.tests_reaching(graph.find("convert", "shop/money.py")) == ["tests/test_cart.py"]
    assert graph.tests_reaching(graph.find("convert", "shop/unrelated.py")) == []


def test_only_changed_files_are_parsed_again(repo, tmp_path):
    cache = FactsCache(tmp_path / "graph.db")
    first = CodeGraph(repo, cache)
    (repo.root / "shop/money.py").write_text("def convert(amount, rate):\n    return amount / rate\n")
    second = CodeGraph(repo, cache)
    assert (first.parsed, second.parsed) == (len(FILES), 1)
    cache.close()


SOURCES = {
    "a.js": ("class A { run() { help() } }\nfunction help() {}\n", "run", "help"),
    "a.ts": ("export class A { run(): void { help() } }\nconst help = (): number => 1\n", "run", "help"),
    "a.go": ("package a\ntype A struct{}\nfunc (a *A) Run() { help() }\nfunc help() {}\n", "Run", "help"),
    "A.java": ("class A { void run() { help(); } void help() {} }\n", "run", "help"),
    "a.rs": ("struct A;\nimpl A { fn run(&self) { self.help() } fn help(&self) {} }\n", "run", "help"),
    "a.c": ("void help() {}\nint run(int x) { help(); return x; }\n", "run", "help"),
    "a.cpp": (
        "class A { void help(); };\nvoid A::help() {}\nvoid start() { }\nint run() { start(); }\n",
        "run",
        "start",
    ),
    "A.cs": ("class A { void Run() { Help(); } void Help() {} }\n", "Run", "Help"),
    "a.rb": ("class A\n  def run\n    help()\n  end\n  def help\n  end\nend\n", "run", "help"),
    "a.php": ("<?php\nclass A { function run() { $this->help(); } function help() {} }\n", "run", "help"),
}


@pytest.mark.parametrize("path", SOURCES)
def test_every_language_has_symbols_and_calls(tmp_path, path):
    source, caller, callee = SOURCES[path]
    assert not parse(path, source.encode()).has_errors
    (tmp_path / path).write_text(source)
    graph = CodeGraph(RepoSnapshot(tmp_path))
    calls = {graph.symbols[e.target].name for n in graph.find(callee) for e in graph.into[n] if graph.symbols[e.target]}
    assert caller in calls


def test_replace_symbol_touches_nothing_else(tmp_path):
    source = "import os\r\n\r\n\r\nclass A:\r\n    # keep  me\r\n    @property\r\n    def x(self):\r\n        return 'é'\r\n\r\n    def y(self): return 2  # tail\r\n"
    (tmp_path / "a.py").write_bytes(source.encode())
    with Workspace(RepoSnapshot(tmp_path), []) as work:
        tools = Toolbox(work, get_settings())
        tools.run("replace_symbol", {"path": "a.py", "symbol": "A.x", "content": "def x(self):\n    return 1"})
        old = "    @property\r\n    def x(self):\r\n        return 'é'"
        assert work.read("a.py") == source.replace(old, "    def x(self):\r\n        return 1")
        with pytest.raises(ValueError, match="Symbols there: A, x, y"):
            tools.run("replace_symbol", {"path": "a.py", "symbol": "z", "content": ""})
    assert (tmp_path / "a.py").read_bytes() == source.encode()  # the snapshot itself never changes


def test_tools_stay_inside_the_workspace(repo):
    (repo.root / ".env").write_text("SECRET=hunter2")
    with Workspace(RepoSnapshot(repo.root), []) as work:
        tools = Toolbox(work, get_settings())
        for name, arguments in [
            ("read_file", {"path": "../../etc/passwd"}),
            ("read_file", {"path": "/etc/passwd"}),
            ("read_file", {"path": ".env"}),
            ("write_file", {"path": "../x", "content": "x"}),
            ("write_file", {"path": ".env", "content": "x"}),
            ("write_file", {"path": "shop/cart.py", "content": "x"}),
            ("delete_file", {"path": ".env"}),
        ]:
            with pytest.raises(ValueError):
                tools.run(name, arguments)
        assert "hunter2" not in tools.run("search", {"text": "hunter2"})
        assert "convert" in tools.run("search", {"text": "CONVERT(", "glob": "shop/*"})


def test_spannercg_connector(repo, tmp_path, monkeypatch):
    fake = tmp_path / "spannercg"
    fake.write_text(f"#!{sys.executable}\nimport sys\nprint('ARGS', sys.argv[1:])\n")
    fake.chmod(0o755)
    monkeypatch.setenv("SPANNERCG_COMMAND", str(fake))
    get_settings.cache_clear()
    with Workspace(repo, []) as work:
        tools = Toolbox(work, get_settings())
        answer = tools.run("team_graph", {"query": "--help me", "repo": "acme/payments"})
        assert "['explore', '--repo', 'acme/payments', '--', '--help me']" in answer
        with pytest.raises(ValueError):
            tools.run("team_graph", {"query": "x", "repo": "--no-daemon"})


def test_language_server_reports_only_new_errors(repo):
    before = "import not_installed\n\n\ndef f():\n    return old_mistake\n"
    after = before + "\n\ndef g():\n    return new_mistake + f(1)\n"
    (repo.root / "shop/x.py").write_text(after)
    errors, unchecked = lsp.new_errors(repo.root, {"shop/x.py": (before, after), "a.zig": (None, "x")}, "off")
    assert unchecked == ["a.zig"]
    assert [e.split(":")[1] for e in errors] == ["9", "9"], errors
    assert "new_mistake" in errors[0]


@pytest.mark.parametrize(
    "path, text", [("a.py", "def f(:\n"), ("a.json", "{"), ("a.tsx", "const a = <p>\n"), ("a.go", "func {\n")]
)
def test_syntax_errors(path, text):
    checked, problem = syntax_error(path, text)
    assert checked and path in problem


@pytest.mark.skipif(not sandbox.available(), reason="needs bubblewrap")
def test_sandbox_isolates(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("hunter2")
    work = tmp_path / "work"
    work.mkdir()
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    script = f"""
import os, socket, pathlib
def attempt(f):
    try: return repr(f())
    except Exception as e: return type(e).__name__
print(attempt(lambda: open({str(secret)!r}).read()))
print(attempt(lambda: socket.create_connection(("127.0.0.1", {port}), 2)))
print(attempt(lambda: pathlib.Path("/usr/x").write_text("x")))
print(len([p for p in os.listdir("/proc") if p.isdigit()]) < 5)
open("made", "w").write("ok")
"""
    code, output = sandbox.run_command([sys.executable, "-c", script], work, 20, "sandbox")
    server.close()
    lines = output.split()
    assert code == 0 and lines[0] == "FileNotFoundError" and lines[1] == "ConnectionRefusedError", output
    assert lines[2] in ("OSError", "PermissionError") and lines[3] == "True"
    assert (work / "made").read_text() == "ok"


def test_background_processes_do_not_outlive_a_command(tmp_path):
    marker = "sleep 98.7654"
    sandbox.run_command(["sh", "-c", f"{marker} & exit 0"], tmp_path, 10)
    assert marker not in subprocess.run(["ps", "axo", "args"], capture_output=True, text=True).stdout.splitlines()
