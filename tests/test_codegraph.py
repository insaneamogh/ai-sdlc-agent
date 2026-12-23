import pytest

from app.codegraph.extract import parse
from app.codegraph.store import CodeGraph, words

FILES = {
    "shop/repo.py": "class Repo:\n    def save(self, x):\n        return x\n\n\nclass Cache:\n    def save(self, x):\n        return None\n",
    "shop/service.py": "from shop.repo import Repo\n\n\nclass OrderService:\n    def __init__(self):\n        self.repo = Repo()\n\n"
                       "    def place(self, order):\n        self._check(order)\n        return Repo.save(self.repo, order)\n\n"
                       "    def _check(self, order):\n        assert order\n",
    "shop/api.py": "from shop.service import OrderService\n\n\ndef create_order(body):\n    \"\"\"HTTP entry point.\"\"\"\n    return OrderService().place(body)\n",
    "web/app.ts": "import { fmt } from './util';\nexport const render = (o: Order) => fmt(o);\n",
    "web/util.ts": "export function fmt(o: any) { return String(o); }\n",
    "web/other.ts": "export function fmt(o: any) { return ''; }\n",
}


@pytest.fixture
def graph(tmp_path):
    repo = tmp_path / "r"
    for name, text in FILES.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    g = CodeGraph(repo, tmp_path / "g.db")
    g.sync()
    yield g
    g.close()


def names(edges):
    return {e[0].qname for e in edges}


def test_calls_resolve_through_scope_and_imports(graph):
    place = graph.find("OrderService.place")[0]
    assert names(graph.callers(place)) == {"create_order"}
    assert "OrderService._check" in names(graph.callees(place))
    assert "Repo.save" in names(graph.callees(place)) and "Cache.save" not in names(graph.callees(place))
    assert [e[0].path for e in graph.callees(graph.find("render")[0])] == ["web/util.ts"]  # not the same name in other.ts


def test_explore_gives_source_paths_and_connections(graph):
    out = graph.explore("how does create_order reach Repo.save")
    assert "return OrderService().place(body)" in out and "6\t" in out
    assert "create_order (shop/api.py:4) -> OrderService.place" in out
    assert "used by" in out


def test_edit_updates_only_that_file(graph):
    (graph.root / "shop/api.py").write_text("def nothing():\n    pass\n")
    graph.update("shop/api.py")
    assert graph.callers(graph.find("OrderService.place")[0]) == []
    assert graph.find("nothing") and not graph.find("create_order")
    (graph.root / "shop/repo.py").unlink()
    assert graph.sync()["changed"] == 1 and not graph.find("Repo")


def test_impact_is_transitive(graph):
    out = graph.impact("_check", depth=2)
    assert "OrderService.place" in out and "create_order" in out


def test_question_finds_symbols_by_meaning(graph):
    assert graph.search("place an order")[0].qname in ("OrderService.place", "OrderService", "create_order")
    assert words("getHTTPUserName_v2") == ["get", "http", "user", "name", "v2"]


def test_syntax_errors_are_reported_and_links_are_not_followed(graph, tmp_path):
    assert parse("a.py", "def f(:\n  pass\n").errors and not parse("a.py", "def f():\n  pass\n").errors
    (tmp_path / "secret.py").write_text("def hidden(): pass\n")
    (graph.root / "link.py").symlink_to(tmp_path / "secret.py")
    graph.sync()
    assert not graph.find("hidden")


@pytest.mark.parametrize("path,code,symbol,called", [
    ("a.go", "package x\nfunc (t *T) Do() { helper() }\n", "T.Do", "helper"),
    ("a.rs", "impl S { fn go(&self) { help(); } }\n", "S.go", "help"),
    ("A.java", "class A { void go(){ help(); } }\n", "A.go", "help"),
    ("a.cs", "class A { void Go(){ Help(); } }\n", "A.Go", "Help"),
    ("a.rb", "class A\n def go\n  help(1)\n end\nend\n", "A.go", "help"),
    ("a.php", "<?php\nclass A { function go(){ foo(); } }\n", "A.go", "foo"),
    ("a.c", "static int *go(int a){ return help(a); }\n", "go", "help"),
    ("a.cpp", "class A { public: void go(){ help(); } };\n", "A.go", "help"),
    ("a.kt", "class A {\n  fun go() {\n    help()\n  }\n}\n", "A.go", "help"),
    ("a.swift", "class A { func go() { help() } }\n", "A.go", "help"),
    ("a.tsx", "export const App = () => { return <Foo onClick={go} /> };\n", "App", "Foo"),
])
def test_languages(path, code, symbol, called):
    p = parse(path, code)
    assert symbol in [s.qname for s in p.symbols]
    assert (symbol, called) in [(r.src, r.name) for r in p.refs]
