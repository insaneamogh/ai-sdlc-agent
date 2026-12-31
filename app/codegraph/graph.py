"""The code graph: symbols as nodes; calls, inheritance and uses as edges.

Files are parsed once per content, across runs and repositories, so indexing a new commit
only costs the files that changed. References are resolved through scopes and imports.
A link that rests only on a unique name is marked as likely instead of certain.
"""

import hashlib
import json
import posixpath
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from app.codegraph.modules import Modules
from app.codegraph.parser import VERSION, FileFacts, Import, Reference, Symbol, language_of, parse
from app.services.repo_context import RepoSnapshot, bm25, widen, is_test

MAX_FILES = 8_000
KEEP_SECONDS = 30 * 24 * 3600
IMPLICIT_SELF = (".java", ".cs", ".rb", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".h", ".ino", ".pde")  # `f()` may mean `this.f()`
C_FILES = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".ino", ".pde")
SELF = {"self", "this", "cls", "super", "$this", "static", "Self", "parent"}
# Methods that lists, texts, files and patterns have too. A unique name says nothing about these.
COMMON = set(
    "add all any append apply bind call clear close connect contains copy count create delete done each emit end entries error exec exists extend filter find "
    "first flush format get group handle has index insert items join json keys last length list load lock lower map match next open parse pop post push put "
    "query read remove render replace reset resolve reverse run save search send set shift size slice sort split start stat status step stop strip submit "
    "test text then title trim update upper use validate value values wait write".split()
)
_RETURNS = re.compile(r"(?:->|\)\s*:)\s*[\"'&*]*(?:\w+\.)*(?:Optional\[|Promise<|Result<|Option<|Box<|Arc<)?[\"']?(?:\w+\.)*([A-Z]\w*)")
_TYPED = re.compile(r"\b(\w+)\??\s*:\s*[\"'&*]*(?:mut\s+)?(?:Optional\[)?(?:\w+\.)*([A-Z]\w*)")
_TYPED_BEFORE = re.compile(r"\b([A-Z]\w*)(?:<[^>]*>)?[&*\s]+(\w+)\s*(?=[,)=])")
_TYPED_AFTER = re.compile(r"\b(\w+)\s+\*?(?:\w+\.)?([A-Z]\w*)\s*(?=[,)])")  # Go


class Edge(NamedTuple):
    target: int
    kind: str
    certain: bool
    line: int


class FactsCache:
    """Parsed facts by content hash, in SQLite."""

    def __init__(self, path: Optional[Path] = None):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path or ":memory:", check_same_thread=False)
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, used_at INTEGER, facts TEXT)")
            self._db.execute("DELETE FROM facts WHERE used_at < ?", (int(time.time()) - KEEP_SECONDS,))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def load(self, files: Dict[str, bytes]) -> Tuple[Dict[str, FileFacts], int]:
        """Facts for `path -> source`, and how many files had to be parsed."""
        keys = {p: hashlib.sha256(f"{VERSION}:{language_of(p)}:".encode() + s).hexdigest() for p, s in files.items()}
        known: Dict[str, str] = {}
        wanted = list(set(keys.values()))
        with self._lock:
            for i in range(0, len(wanted), 500):
                part = wanted[i : i + 500]
                marks = ",".join("?" * len(part))
                known.update(self._db.execute(f"SELECT key, facts FROM facts WHERE key IN ({marks})", part))
        result, fresh, parsed = {}, {}, 0
        for path, source in files.items():
            key = keys[path]
            if key in known:
                result[path] = _load(json.loads(known[key]))
            else:
                result[path] = parse(path, source)
                fresh[key] = json.dumps(asdict(result[path]))
                parsed += 1
        now = int(time.time())
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO facts VALUES (?, ?, ?)", [(k, now, f) for k, f in fresh.items()]
            )
            self._db.executemany("UPDATE facts SET used_at = ? WHERE key = ?", [(now, k) for k in known])
        return result, parsed


def _load(data: dict) -> FileFacts:
    return FileFacts(
        [Symbol(**s) for s in data["symbols"]],
        [Reference(**r) for r in data["references"]],
        [Import(**i) for i in data["imports"]],
        data["has_errors"],
        data["exports"],
        data["types"],
        data["outside"],
    )


class CodeGraph:
    def __init__(self, repo: RepoSnapshot, cache: Optional[FactsCache] = None):
        self.repo = repo
        sources, self.skipped = {}, []  # skipped: too large, not text, or past the limit
        for path in repo.paths:
            if language_of(path):
                text = repo.read(path) if len(sources) < MAX_FILES else None
                if text is None:
                    self.skipped.append(path)
                else:
                    sources[path] = text.encode("utf-8")
        own = None if cache else FactsCache()
        self.facts, self.parsed = (cache or own).load(sources)
        if own:
            own.close()
        # Node ids: every file is a node for its module-level code, followed by its symbols.
        self.files: List[str] = []
        self.symbols: List[Optional[Symbol]] = []
        self.base: Dict[str, int] = {}
        for path, facts in self.facts.items():
            self.base[path] = len(self.symbols)
            self.symbols += [None, *facts.symbols]
            self.files += [path] * (1 + len(facts.symbols))
        self.by_name: Dict[str, List[int]] = defaultdict(list)
        for node, symbol in enumerate(self.symbols):
            if symbol:
                self.by_name[symbol.name].append(node)
        self.out: Dict[int, List[Edge]] = defaultdict(list)
        self.into: Dict[int, List[Edge]] = defaultdict(list)
        self.imports: Dict[str, List[Tuple[Import, List[str]]]] = {}  # file -> what it imports, and the files that is
        self.unresolved: Dict[str, List[Tuple[int, int]]] = defaultdict(list)  # called name -> (caller, line)
        self._parents: Dict[int, int] = {}  # methods written in another file than their class
        self._link()

    # -- building ----------------------------------------------------------

    def parent(self, node: int) -> Optional[int]:
        symbol = self.symbols[node]
        if not symbol:
            return None
        return self.base[self.files[node]] + 1 + symbol.parent if symbol.parent >= 0 else self._parents.get(node)

    def _link(self) -> None:
        modules = Modules(self.facts, self.repo.paths, self.repo.read)
        self._names: Dict[str, Dict[str, Tuple[str, List[str], List[str]]]] = {}  # file -> local name -> (original, files, submodule)
        self._stars: Dict[str, List[str]] = {}
        self._orders: Dict[Tuple[str, int], Dict[str, int]] = {}
        self._top: Dict[Tuple[str, str], int] = {}
        for node, symbol in enumerate(self.symbols):
            if symbol and (symbol.kind != "method" or symbol.parent < 0):
                key = (self.files[node], symbol.name)
                if key not in self._top or symbol.parent < 0 <= self.symbols[self._top[key]].parent:
                    self._top[key] = node
        for path, facts in self.facts.items():
            names, stars, python = {}, [], path.endswith((".py", ".pyi"))
            self.imports[path] = []
            for item in facts.imports:
                files = modules.find(path, item.module)
                part: List[str] = []
                for local, original in item.names.items():
                    if original == "*":
                        stars += files
                        continue
                    if original not in ("", "default") and (python or path.endswith(".rs")):  # may name a file inside the package
                        joined = f"{item.module}.{original}" if item.module.strip(".") else item.module + original
                        part = modules.find(path, joined)
                        part = part if part != files else []
                    names[local] = (original, files, part)
                    files = list(dict.fromkeys(files + part)) if part and not files else files
                if not item.names:
                    names.setdefault(re.split(r"[./]", item.module)[-1], ("", files, []))
                    if not python:
                        stars += files
                self.imports[path].append((item, list(dict.fromkeys(files + part))))
            self._names[path], self._stars[path] = names, stars
        for path, facts in self.facts.items():
            for index, name in facts.outside.items():
                node = self.base[path] + 1 + int(index)
                owner = self._see(path, name) or self._only(name, ("class", "interface", "type"))
                if owner is not None and owner != node:
                    self._parents[node] = owner
        self._members: Dict[int, Dict[str, int]] = defaultdict(dict)
        self._attributes: Dict[int, Dict[str, str]] = defaultdict(dict)
        for node, symbol in enumerate(self.symbols):
            owner = self.parent(node)
            if symbol and owner is not None:
                self._members[owner].setdefault(symbol.name, node)
        for path, facts in self.facts.items():
            for key, name in facts.types.items():
                index, _, variable = key.partition(":")
                node = self.base[path] + 1 + int(index)
                owner = self.parent(node) if int(index) >= 0 else None
                if variable.startswith("self.") and owner is not None:
                    self._attributes[owner].setdefault(variable[5:], name)
        self._annotated: Dict[int, Dict[str, str]] = {}
        seen: Set[Tuple[int, int]] = set()
        for inherit in (True, False):  # base classes first: methods are looked up through them
            for path, facts in self.facts.items():
                base = self.base[path]
                for reference in facts.references:
                    if (reference.kind == "inherit") != inherit:
                        continue
                    source = base + 1 + reference.source
                    target, certain = self._resolve(path, source, reference)
                    if target is None or target == source or (source, target) in seen:
                        continue
                    seen.add((source, target))
                    self.out[source].append(Edge(target, reference.kind, certain, reference.line))
                    self.into[target].append(Edge(source, reference.kind, certain, reference.line))

    def _only(self, name: str, kinds: Tuple[str, ...]) -> Optional[int]:
        found = [n for n in self.by_name.get(name, ()) if self.symbols[n].kind in kinds]
        return found[0] if len(found) == 1 else None

    def _public(self, path: str, name: str, depth: int = 6) -> Optional[int]:
        """The symbol others get when they import `name` from this file, through any files that only pass it on."""
        facts = self.facts.get(path)
        if not facts or not depth:
            return None
        local = facts.exports.get(name, name)
        if (path, local) in self._top:
            return self._top[path, local]
        if local in self._names[path]:
            original, files, _ = self._names[path][local]
            if original:
                return next((n for f in files if f != path and (n := self._public(f, original, depth - 1)) is not None), None)
        if name == "default":
            stem = path.rsplit("/", 1)[-1].split(".")[0]
            return self._top.get((path, stem))
        if path.endswith(C_FILES):
            order = self._included(path, depth)
            found = [(order[self.files[n]], n) for n in self.by_name.get(name, ()) if self.files[n] in order and self._top.get((self.files[n], name)) == n]
            return min(found)[1] if found else None
        return next((n for f in self._stars[path] if f != path and (n := self._public(f, name, depth - 1)) is not None), None)

    def _included(self, path: str, depth: int) -> Dict[str, int]:
        """What a C file includes, through others too, in the order in which it is found.

        Headers include each other in thousands of ways, so each is followed again only when more depth is left than before.
        """
        if (path, depth) not in self._orders:
            order: Dict[str, int] = {}
            left: Dict[str, int] = {}
            stack = [(path, depth)]
            while stack:
                file, more = stack.pop()
                if more <= left.get(file, 0) or file not in self.facts:
                    continue
                left[file] = more
                order.setdefault(file, len(order))
                stack.extend((f, more - 1) for f in reversed(self._stars[file]) if f != file)
            self._orders[path, depth] = order
        return self._orders[path, depth]

    def _see(self, path: str, name: str) -> Optional[int]:
        """What a plain name means at the top level of this file."""
        if (path, name) in self._top:
            return self._top[path, name]
        if name in self._names[path]:
            original, files, _ = self._names[path][name]
            return next((n for f in files if (n := self._public(f, original or name)) is not None), None)
        found = next((n for f in self._stars[path] if (n := self._public(f, name)) is not None), None)
        if found is None and path.endswith((".go", ".java", ".cs", ".kt", ".scala", ".swift", ".h", ".c", ".cc", ".cpp", ".hpp", ".ino", ".pde")):
            folder = posixpath.dirname(path)
            for node in self.by_name.get(name, ()):
                if posixpath.dirname(self.files[node]) == folder and self._top.get((self.files[node], name)) == node:
                    return node
        return found

    def _member(self, owner: Optional[int], name: str, depth: int = 6) -> Optional[int]:
        """A method of a class or of the classes it builds on."""
        if owner is None or not depth:
            return None
        if name in self._members[owner]:
            return self._members[owner][name]
        bases = [e.target for e in self.out.get(owner, ()) if e.kind == "inherit" and e.target != owner]
        return next((n for b in bases if (n := self._member(b, name, depth - 1)) is not None), None)

    def _annotations(self, node: int) -> Dict[str, str]:
        if node not in self._annotated:
            text = self.symbols[node].signature
            path = self.files[node]
            if path.endswith((".java", ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".php", ".ino", ".pde")):
                found = {name: kind for kind, name in _TYPED_BEFORE.findall(text)}
            else:
                found = dict((_TYPED_AFTER if path.endswith(".go") else _TYPED).findall(text))
            self._annotated[node] = found
        return self._annotated[node]

    def _class_of(self, path: str, source: int, variable: str) -> Tuple[Optional[int], bool]:
        """(the class of a variable, whether anything is known about it)."""
        types, base, node = self.facts[path].types, self.base[path], source
        while node is not None and self.symbols[node]:
            name = types.get(f"{node - base - 1}:{variable}") or self._annotations(node).get(variable) or self._attributes[node].get(variable)
            if name:
                return self._see(path, name), True
            node = self.parent(node)
        name = types.get(f"-1:{variable}")
        return (self._see(path, name), True) if name else (None, False)

    def _resolve(self, path: str, source: int, reference: Reference) -> Tuple[Optional[int], bool]:
        """(the symbol a name stands for, whether that is certain)."""
        name, receiver = reference.name, reference.receiver
        names = self._names[path]
        if name not in self.by_name and name not in names:
            return None, False
        if not receiver:
            node = source
            while node is not None and self.symbols[node]:  # functions defined inside this one, and its class
                inner = self._members[node].get(name)
                if inner is not None and (self.symbols[inner].kind != "method" or path.endswith(IMPLICIT_SELF)):
                    return inner, True
                node = self.parent(node)
            if path.endswith(IMPLICIT_SELF):
                found = self._member(self.parent(source), name)
                if found is not None:
                    return found, True
            found = self._see(path, name)
            if found is not None:
                return found, True
            if name in names:
                return None, False  # it comes from a package outside this repository
        elif receiver in SELF:
            found = self._member(self.parent(source) if self.symbols[source] else None, name)
            node = self.parent(source) if self.symbols[source] else None
            if found is None and node is not None:  # a function inside a method
                found = self._member(self.parent(node), name)
            if found is not None:
                return found, True
        else:
            known = False
            owner, typed = self._class_of(path, source, receiver)
            if owner is None and not typed:
                owner = self._see(path, receiver)
                if owner is not None and self.symbols[owner].kind in ("function", "method"):  # `shop().total()`
                    returns = _RETURNS.search(self.symbols[owner].signature)
                    home = self.files[owner]
                    owner, known = (self._see(home, returns[1]), True) if returns else (None, False)
            found = self._member(owner, name)
            if found is not None:
                return found, True
            if receiver in names:
                original, files, part = names[receiver]
                for file in part or files if original in ("", "default") or part else ():
                    found = self._public(file, name)
                    if found is not None:
                        return found, True
                if not files and not part:
                    return None, False
            elif typed or known:
                return None, False  # a class from outside, or a method it does not have
        candidates = self.by_name.get(name, ())
        if reference.kind == "use" or not candidates:
            return None, False
        # Last resort: the name is unique in the repository. Only good enough for calls and base classes.
        fitting = [c for c in candidates if (self.symbols[c].kind == "method") == bool(receiver) and _family(path) == _family(self.files[c])]
        if len(fitting) == 1 and len(name) > 3 and not (receiver and name.lower() in COMMON):
            return fitting[0], False
        if fitting and reference.kind == "call":
            self.unresolved[name].append((source, reference.line))
        return None, False

    # -- reading -----------------------------------------------------------

    def label(self, node: int) -> str:
        symbol, path = self.symbols[node], self.files[node]
        if not symbol:
            return f"{path} (module level)"
        parent = self.parent(node)
        prefix = f"{self.symbols[parent].name}." if parent is not None else ""
        return f"{prefix}{symbol.name} ({path}:{symbol.start})"

    def stats(self) -> dict:
        languages = Counter(language_of(p) for p in self.facts)
        return {
            "files": len(self.facts),
            "symbols": sum(s is not None for s in self.symbols),
            "edges": sum(map(len, self.out.values())),
            "languages": [name for name, _ in languages.most_common()],
            "parsed": self.parsed,
            "skipped": len(self.skipped),
        }

    def find(self, name: str, path: Optional[str] = None) -> List[int]:
        """Nodes for `name` or `Class.name`."""
        owner, _, last = re.sub(r"::|#", ".", name.strip().rstrip("()")).rpartition(".")
        found = [n for n in self.by_name.get(last, []) if not path or self.files[n] == path]
        if owner:
            owner = owner.rpartition(".")[2]
            found = [n for n in found if self.parent(n) is not None and self.symbols[self.parent(n)].name == owner] or [
                n for n in found if owner in self.files[n]
            ]
        return found

    def rank(self, query: str, limit: int) -> List[int]:
        """Symbols that match the query best. Names written out in the query come first."""
        texts = {
            node: f"{self.files[node]} {s.name} {s.name} {s.name} {s.signature} {self._source(node)[:1500]}"
            for node, s in enumerate(self.symbols)
            if s and s.kind != "class" or s and s.end - s.start < 60
        }
        scores = bm25(widen(query) if " " in query.strip() else query, {str(n): t for n, t in texts.items()})
        written = set(re.findall(r"[A-Za-z_]\w{2,}", query))
        best = {}
        for node in texts:
            score = scores[str(node)] * (0.4 if is_test(self.files[node]) else 1)
            name = self.symbols[node].name
            if name in written and (len(name) > 6 or "_" in name or name != name.lower()):
                score += 100
            if score > 0:
                best[node] = score
        return sorted(best, key=lambda n: (-best[n], n))[:limit]

    def _source(self, node: int) -> str:
        symbol = self.symbols[node]
        lines = self._lines(self.files[node])
        return "\n".join(lines[symbol.start - 1 : symbol.end])

    def _lines(self, path: str) -> List[str]:
        cache = self.__dict__.setdefault("_line_cache", {})
        if path not in cache:
            cache[path] = (self.repo.read(path) or "").split("\n")
        return cache[path]

    def links(self, node: int, edges: Dict[int, List[Edge]], limit: int = 8) -> str:
        found = [e for e in edges.get(node, ()) if e.kind != "use" or e.certain]
        shown = [self.label(e.target) + ("" if e.certain else " [likely]") for e in found[:limit]]
        return ", ".join(shown) + (f" and {len(found) - limit} more" if len(found) > limit else "")

    def explore(self, query: str, budget: int, max_symbols: int = 12) -> str:
        """Source of the symbols that matter for `query`, with who calls them and what they call."""
        nodes = self.rank(query, max_symbols)
        # The direct neighbours of the best matches usually belong to the answer.
        for node in nodes[:3]:
            for edge in self.out.get(node, ())[:4]:
                if edge.certain and edge.kind == "call" and self.symbols[edge.target]:
                    nodes.append(edge.target)
        nodes = list(dict.fromkeys(nodes))
        covered: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
        blocks: Dict[str, List[str]] = {}
        for node in nodes:
            symbol, path = self.symbols[node], self.files[node]
            if any(a <= symbol.start and symbol.end <= b for a, b in covered[path]):
                continue
            block = self._block(node)
            if len(block) > budget:
                block = f"{path}:{symbol.start}-{symbol.end}  {symbol.signature}\n(source left out; use read_file)"
                if len(block) > budget:
                    break
            else:
                covered[path].append((symbol.start, symbol.end))
            budget -= len(block)
            blocks.setdefault(path, []).append(block)
        return "\n\n".join(b for group in blocks.values() for b in group) or "No matching symbols."

    def _block(self, node: int) -> str:
        symbol = self.symbols[node]
        lines = self._lines(self.files[node])[symbol.start - 1 : symbol.end]
        if len(lines) > 160:
            lines = lines[:160] + [f"[... {len(lines) - 160} more lines; use read_file ...]"]
        text = f"--- {self.files[node]}:{symbol.start}-{symbol.end} ---\n" + "\n".join(lines)
        for title, edges in (("Called by", self.into), ("Calls", self.out)):
            links = self.links(node, edges)
            if links:
                text += f"\n[{title}: {links}]"
        return text

    def outline(self, query: str, budget: int) -> str:
        """Signatures per file: the most relevant and most used files first."""
        relevance = bm25(query, {p: f"{p} " + " ".join(s.name for s in f.symbols) for p, f in self.facts.items()})
        used = Counter()
        for node, edges in self.into.items():
            used[self.files[node]] += len({self.files[e.target] for e in edges} - {self.files[node]})
        order = sorted(self.facts, key=lambda p: (is_test(p), -(relevance[p] + min(used[p], 20) / 4), p))
        parts = []
        for path in order:
            symbols = [s for s in self.facts[path].symbols if s.parent < 0 or s.kind == "method"]
            if not symbols:
                continue
            text = (
                path
                + "\n"
                + "\n".join(f"{'    ' if s.kind == 'method' else '  '}{s.signature[:140]}" for s in symbols[:40])
            )
            if len(text) > budget:
                break
            parts.append(text)
            budget -= len(text) + 1
        return "\n".join(parts)

    def impact(self, nodes: Iterable[int], depth: int = 4) -> Dict[int, int]:
        """Everything that may depend on `nodes`, with its distance."""
        distance = {n: 0 for n in nodes}
        queue = deque(distance)
        while queue:
            node = queue.popleft()
            if distance[node] >= depth:
                continue
            sources = [e.target for e in self.into.get(node, ())]
            if self.symbols[node] and self.symbols[node].kind == "method" and self.parent(node) is not None:
                sources += [e.target for e in self.into.get(self.parent(node), ()) if e.kind == "inherit"]
            for source in sources:
                if source not in distance:
                    distance[source] = distance[node] + 1
                    queue.append(source)
        return distance

    def reached_from(self, nodes: Iterable[int], depth: int = 6) -> Set[int]:
        """Everything these use, directly or through others."""
        seen, queue = {n: 0 for n in nodes}, deque(nodes)
        while queue:
            node = queue.popleft()
            for edge in self.out.get(node, ()) if seen[node] < depth else ():
                if edge.target not in seen:
                    seen[edge.target] = seen[node] + 1
                    queue.append(edge.target)
        return set(seen)

    def maybe(self, nodes: Iterable[int], limit: int = 12) -> List[Tuple[int, int]]:
        """(caller, line) of calls with the same name whose target could not be worked out."""
        names = {self.symbols[n].name for n in nodes if self.symbols[n]}
        found = [call for name in names for call in self.unresolved.get(name, ())]
        return found if len(found) <= limit else []  # a name like `get` is everywhere, and a long list says nothing

    def impact_text(self, name: str, nodes: List[int]) -> str:
        """What breaks when these change, for a model."""
        distance = self.impact(nodes)
        lines = ["Defined at: " + ", ".join(self.label(n) for n in nodes)]
        for depth in sorted(set(distance.values()) - {0}):
            labels = [self.label(n) for n, d in distance.items() if d == depth and not is_test(self.files[n])]
            if labels:
                lines.append(f"{'Direct' if depth == 1 else f'{depth} steps away'}: {', '.join(labels[:40])}")
        lines.append("Tests: " + (", ".join(self.tests_reaching(nodes)) or "none reach it"))
        maybe = self.maybe(nodes)
        if maybe:
            places = ", ".join(f"{self.files[n]}:{line}" for n, line in maybe)
            lines.append(f"Calls to something named {name} that could not be tied to a class, check them yourself: {places}")
        elif any(self.symbols[n] and self.unresolved.get(self.symbols[n].name) for n in nodes):
            lines.append(f"Many calls to something named {name} could not be tied to a class. Search for it before relying on this list.")
        return "\n".join(lines)

    def changed_symbols(self, files: Dict[str, Tuple[Optional[str], Optional[str]]]) -> List[int]:
        """Innermost symbols of this graph whose text differs, for `path -> (before, after)`."""
        changed = []
        for path, (before, after) in files.items():
            if path not in self.facts:
                continue
            other = before if self.repo.read(path) == after else after
            for index in range(len(self.facts[path].symbols)):
                source = self._source(self.base[path] + 1 + index)
                if source not in (other or "") and not any(
                    s.parent == index and self._source(self.base[path] + 1 + i) not in (other or "")
                    for i, s in enumerate(self.facts[path].symbols)
                ):
                    changed.append(self.base[path] + 1 + index)
        return changed

    def tests_reaching(self, nodes: Iterable[int]) -> List[str]:
        reached = self.impact(nodes)
        return sorted({self.files[n] for n in reached if is_test(self.files[n])})


def _family(path: str) -> str:
    language = language_of(path) or ""
    return {"typescript": "javascript", "tsx": "javascript", "vue": "javascript", "svelte": "javascript", "html": "javascript", "c": "cpp"}.get(language, language)
