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

from app.codegraph.parser import VERSION, FileFacts, Import, Reference, Symbol, language_of, parse
from app.services.repo_context import RepoSnapshot, bm25, is_test

MAX_FILES = 8_000
KEEP_SECONDS = 30 * 24 * 3600
IMPLICIT_SELF = (".java", ".cs", ".rb", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".h")  # `f()` may mean `this.f()`
SELF = {"self", "this", "cls", "super", "$this", "static"}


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
    )


class CodeGraph:
    def __init__(self, repo: RepoSnapshot, cache: Optional[FactsCache] = None):
        self.repo = repo
        sources = {}
        for path in repo.paths:
            if language_of(path) and len(sources) < MAX_FILES:
                text = repo.read(path)
                if text is not None:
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
        self._by_stem: Dict[str, List[str]] = defaultdict(list)
        for path in self.facts:
            folder, name = posixpath.split(path)
            stem = name.split(".")[0]
            self._by_stem[posixpath.basename(folder) if stem in ("__init__", "index", "mod") else stem].append(path)
            if path.endswith((".go", ".java", ".cs")):  # these import folders
                self._by_stem[posixpath.basename(folder)].append(path)
        self.out: Dict[int, List[Edge]] = defaultdict(list)
        self.into: Dict[int, List[Edge]] = defaultdict(list)
        self._link()

    # -- building ----------------------------------------------------------

    def parent(self, node: int) -> Optional[int]:
        symbol = self.symbols[node]
        return self.base[self.files[node]] + 1 + symbol.parent if symbol and symbol.parent >= 0 else None

    def _module_files(self, path: str, module: str) -> List[str]:
        """Repository files an import refers to."""
        folder = posixpath.dirname(path)
        if path.endswith((".py", ".pyi")):
            dots = len(module) - len(module.lstrip("."))
            target = module.lstrip(".").replace(".", "/")
            if dots:
                for _ in range(dots - 1):
                    folder = posixpath.dirname(folder)
                target = posixpath.normpath(posixpath.join(folder, target)).lstrip("./")
        elif module.startswith("."):
            target = posixpath.normpath(posixpath.join(folder, module))
        else:
            target = module if "/" in module else module.replace(".", "/")
        target = re.sub(r"\.(jsx?|tsx?|mjs|cjs|h|hpp|hh)$", "", target)
        found = []
        for candidate in self._by_stem.get(posixpath.basename(target), ()):
            stem = re.sub(r"(/(__init__|index|mod))?\.[^/]*$", "", candidate)
            if stem == target or stem.endswith("/" + target) or posixpath.dirname(candidate).endswith(target):
                found.append(candidate)
            elif not candidate.endswith((".py", ".js", ".ts", ".tsx", ".jsx")) and target.endswith(
                posixpath.dirname(candidate) or "\0"
            ):
                found.append(candidate)  # Go and Java import paths start outside the repository
        return found

    def _link(self) -> None:
        seen: Set[Tuple[int, int]] = set()
        for path, facts in self.facts.items():
            base = self.base[path]
            names: Dict[str, Tuple[str, List[str]]] = {}
            imported: List[str] = []
            for item in facts.imports:
                files = self._module_files(path, item.module)
                imported += files
                for local, original in item.names.items():
                    # `from package import module` names a file, not a symbol.
                    names[local] = (
                        original,
                        files
                        + self._module_files(
                            path,
                            f"{item.module.rstrip('.')}.{original}"
                            if item.module.strip(".")
                            else item.module + original,
                        ),
                    )
                if not item.names:
                    names[re.split(r"[./]", item.module)[-1]] = ("", files)
            for reference in facts.references:
                source = base + 1 + reference.source
                for target, certain in self._resolve(path, source, reference, names, imported):
                    if target != source and (source, target) not in seen:
                        seen.add((source, target))
                        self.out[source].append(Edge(target, reference.kind, certain, reference.line))
                        self.into[target].append(Edge(source, reference.kind, certain, reference.line))

    def _resolve(self, path, source, reference, names, imported) -> List[Tuple[int, bool]]:
        name, receiver = reference.name, reference.receiver
        original, files = names.get(name, (name, []))
        candidates = self.by_name.get(original or name, [])
        if not candidates:
            return []

        def pick(test) -> List[Tuple[int, bool]]:
            return [(c, True) for c in candidates if test(c)][:3]

        def is_method(c) -> bool:
            return self.symbols[c].kind == "method"

        if receiver in SELF:
            owner = self.parent(source)
            family = {owner, *(e.target for e in self.out.get(owner, ()) if e.kind == "inherit")} if owner else set()
            found = pick(lambda c: self.parent(c) is not None and self.parent(c) in family)
            if found:
                return found
        elif receiver:
            module, module_files = names.get(receiver, (receiver, []))
            found = pick(lambda c: self.files[c] in module_files and not is_method(c)) or pick(
                lambda c: (
                    self.parent(c) is not None
                    and self.symbols[self.parent(c)].name == (module or receiver)
                    and self.files[c] in (path, *module_files, *imported)
                )
            )
            if found:
                return found
        else:
            owner = self.parent(source)
            if owner is not None and path.endswith(IMPLICIT_SELF):
                found = pick(lambda c: self.parent(c) == owner)
                if found:
                    return found
            found = (files and pick(lambda c: self.files[c] in files)) or pick(
                lambda c: self.files[c] == path and not is_method(c)
            )
            if found:
                return found
            folder = posixpath.dirname(path)
            if path.endswith((".go", ".java", ".cs", ".h", ".c", ".cc", ".cpp", ".hpp")):
                found = pick(
                    lambda c: (
                        not is_method(c) and (posixpath.dirname(self.files[c]) == folder or self.files[c] in imported)
                    )
                )
                if found:
                    return found
        # Last resort: the name is unique in the repository. Only good enough for calls and base classes.
        only = candidates[0]
        if (
            reference.kind != "use"
            and len(candidates) == 1
            and len(name) > 3
            and is_method(only) == bool(receiver)
            and language_of(path) == language_of(self.files[only])
        ):
            return [(only, False)]
        return []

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
        scores = bm25(query, {str(n): t for n, t in texts.items()})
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
