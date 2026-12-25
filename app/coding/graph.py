"""The code graph of a folder that is being edited. Rebuilt when a file changed, which is cheap: parsed files are cached."""

import re
import threading
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Tuple

from app.codegraph.graph import CodeGraph, FactsCache
from app.codegraph.parser import language_of
from app.services.repo_context import IGNORED_DIRS, RepoSnapshot, is_test

HEADER = re.compile(r"^--- (.+):\d+-\d+ ---$", re.M)
_GENERATED = re.compile(r"\.min\.|\.bundle\.|_pb2\.py$|\.d\.ts$")


class Node(NamedTuple):
    id: int
    path: str
    name: str
    kind: str
    start: int
    signature: str

    @property
    def where(self) -> str:
        return f"{self.path}:{self.start}"


class _Snapshot(RepoSnapshot):
    def __init__(self, root: Path, paths: List[str]):
        self.root, self.paths = root, paths


class LiveGraph:
    def __init__(self, root: Path, tracked: Callable[[], List[str]], cache: Optional[FactsCache] = None):
        self.root, self._tracked, self._cache = root, tracked, cache or FactsCache()
        self._lock, self._graph, self._state = threading.RLock(), None, None

    @property
    def now(self) -> CodeGraph:
        """The graph of the files as they are on disk at this moment, whoever changed them."""
        with self._lock:
            state = []
            for path in self._tracked():
                if language_of(path) and not _GENERATED.search(path) and not IGNORED_DIRS & set(path.split("/")[:-1]):
                    try:
                        info = (self.root / path).lstat()
                    except OSError:
                        continue
                    state.append((path, info.st_mtime_ns, info.st_size))
            if self._graph is None or state != self._state:
                self._graph, self._state = CodeGraph(_Snapshot(self.root, [p for p, *_ in state]), self._cache), state
            return self._graph

    def _node(self, graph: CodeGraph, i: int) -> Node:
        symbol, path = graph.symbols[i], graph.files[i]
        if symbol is None:
            return Node(i, path, path.rsplit("/", 1)[-1], "file", 1, "")
        parent = graph.parent(i)
        owner = f"{graph.symbols[parent].name}." if parent is not None else ""
        return Node(i, path, owner + symbol.name, symbol.kind, symbol.start, symbol.signature)

    def stats(self) -> dict:
        found = self.now.stats()
        return {"files": found["files"], "symbols": found["symbols"], "references": found["edges"], "languages": found["languages"]}

    def overview(self, budget: int) -> str:
        graph = self.now
        languages = ", ".join(graph.stats()["languages"]) or "none recognised"
        return f"Languages: {languages}\n\n{graph.outline('', budget - 100)}"

    def explore(self, query: str, budget: int) -> Tuple[str, List[str]]:
        """(source with callers and callees, the files it came from)."""
        text = self.now.explore(query, budget - 500)
        return text, list(dict.fromkeys(HEADER.findall(text)))

    def impact(self, symbol: str) -> str:
        graph = self.now
        nodes = graph.find(symbol)
        if not nodes:
            return f"No symbol named {symbol}. Use explore_code to find it."
        distance = graph.impact(nodes)
        lines = ["Defined at: " + ", ".join(graph.label(n) for n in nodes)]
        for depth in sorted(set(distance.values()) - {0}):
            labels = [graph.label(n) for n, d in distance.items() if d == depth and not is_test(graph.files[n])]
            if labels:
                lines.append(f"{'Direct' if depth == 1 else f'{depth} steps away'}: {', '.join(labels[:40])}")
        return "\n".join([*lines, "Tests: " + (", ".join(graph.tests_reaching(nodes)) or "none reach it")])

    def find(self, name: str) -> List[Node]:
        graph = self.now
        return [self._node(graph, i) for i in graph.find(name)]

    def users_of(self, name: str) -> List[Tuple[Node, str, int]]:
        """(who, how, line) for everything that refers to the first symbol called `name`."""
        graph = self.now
        found = graph.find(name)
        return [(self._node(graph, e.target), e.kind, e.line) for e in graph.into.get(found[0], ())] if found else []

    def files_using(self, path: str) -> List[str]:
        """Other files that refer to anything in `path`."""
        graph = self.now
        inside = [i for i, p in enumerate(graph.files) if p == path]
        return sorted({graph.files[e.target] for i in inside for e in graph.into.get(i, ())} - {path})

    # ---- for the code map -----------------------------------------------------

    def hubs(self, limit: int = 24) -> List[dict]:
        graph = self.now
        used = {i: len({e.target for e in edges}) for i, edges in graph.into.items() if graph.symbols[i] and not is_test(graph.files[i])}
        best = sorted(used, key=lambda i: (-used[i], i))[:limit]
        return [{**self._public(self._node(graph, i)), "users": used[i]} for i in best]

    @staticmethod
    def _public(n: Node) -> dict:
        return {"id": n.id, "name": n.name, "path": n.path, "kind": n.kind, "line": n.start, "signature": n.signature}

    def neighbourhood(self, name: str, limit: int = 40) -> dict:
        """`name` may be path::Symbol, a symbol or a file."""
        graph = self.now
        path, _, symbol = name.rpartition("::")
        found = graph.find(symbol, path or None) or ([graph.base[name]] if name in graph.base else [])
        if not found:
            return {"root": None, "nodes": [], "edges": []}
        root = found[0]
        edges = [{"from": e.target, "to": root, "kind": e.kind, "sure": e.certain} for e in graph.into.get(root, ())[:limit]]
        edges += [{"from": root, "to": e.target, "kind": e.kind, "sure": e.certain} for e in graph.out.get(root, ())[:limit]]
        ids = dict.fromkeys([root, *(e["from"] for e in edges), *(e["to"] for e in edges)])
        return {"root": root, "nodes": [self._public(self._node(graph, i)) for i in ids], "edges": edges}
