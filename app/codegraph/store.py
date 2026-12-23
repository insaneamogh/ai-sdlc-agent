"""A code graph for one workspace, kept in SQLite.

Symbols and references are stored; edges are resolved when asked for. That keeps a re-index after an edit down to
the one file that changed, with no stale edges anywhere else.
"""

import hashlib
import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from app.codegraph.extract import language_of, parse

MAX_FILE_BYTES = 500_000
MAX_FILES = 20_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "dist", "build", "target", "vendor", "__pycache__", ".next",
             ".tox", ".mypy_cache", ".pytest_cache", "coverage", "third_party", "Pods", ".gradle"}
_SELF = {"self", "this", "cls", "super()", "super", "@", "$this"}
_STOP = set("the and for with that this from what where when how does into are was which who why can should would will all "
            "any use used using get set code file files function class method implement implemented work works is in of to a an it "
            "on or be do".split())


@dataclass(frozen=True)
class Node:
    id: int
    path: str
    qname: str
    name: str
    kind: str
    start: int
    end: int
    signature: str
    doc: str

    @property
    def where(self) -> str:
        return f"{self.path}:{self.start}"


def words(text: str) -> List[str]:
    """Split identifiers: 'getUserName' and 'get_user_name' both give get, user, name."""
    text = re.sub(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])", lambda m: f"{m[1] or m[3]} {m[2] or m[4]}", text)
    return [w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)]


class CodeGraph:
    def __init__(self, root: Path, db_path: Path, tracked: Optional[Callable[[], List[str]]] = None):
        """tracked lists the files that belong to the project, so ignored folders stay out. Without it the folder is walked."""
        self.root, self._tracked = root, tracked
        self._lock = threading.RLock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.executescript("""
            PRAGMA journal_mode=WAL; PRAGMA synchronous=OFF;
            CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, sha TEXT, language TEXT, lines INT);
            CREATE TABLE IF NOT EXISTS nodes(id INTEGER PRIMARY KEY, path TEXT, qname TEXT, name TEXT, kind TEXT, start INT,
                                             end INT, signature TEXT, doc TEXT);
            CREATE TABLE IF NOT EXISTS refs(path TEXT, src INT, name TEXT, kind TEXT, line INT, receiver TEXT);
            CREATE TABLE IF NOT EXISTS imports(path TEXT, module TEXT, names TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(name, qname, doc, path, tokenize='porter');
            CREATE INDEX IF NOT EXISTS n_name ON nodes(name); CREATE INDEX IF NOT EXISTS n_path ON nodes(path);
            CREATE INDEX IF NOT EXISTS r_name ON refs(name); CREATE INDEX IF NOT EXISTS r_src ON refs(src);
            CREATE INDEX IF NOT EXISTS r_path ON refs(path); CREATE INDEX IF NOT EXISTS i_path ON imports(path);
        """)
        self._imports: Dict[str, List[Tuple[str, str]]] = {}

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- indexing ----------------------------------------------------------

    def source_files(self) -> Iterable[str]:
        count = 0
        if self._tracked:
            for path in self._tracked():
                p = self.root / path
                if _worth_indexing(p) and not SKIP_DIRS & set(PurePosixPath(path).parts[:-1]) and count < MAX_FILES:
                    yield path
                    count += 1
            return
        stack = [self.root]
        while stack:
            for p in sorted(stack.pop().iterdir()):
                if p.is_symlink():
                    continue
                if p.is_dir():
                    if p.name not in SKIP_DIRS:
                        stack.append(p)
                elif _worth_indexing(p):
                    yield p.relative_to(self.root).as_posix()
                    count += 1
                    if count >= MAX_FILES:
                        return

    def sync(self) -> Dict[str, int]:
        """Index whatever changed on disk since last time."""
        with self._lock:
            known = dict(self._db.execute("SELECT path, sha FROM files"))
            seen, changed = set(), 0
            for path in self.source_files():
                seen.add(path)
                changed += self._index(path, known.get(path))
            for path in known.keys() - seen:
                self._forget(path)
                changed += 1
            self._db.commit()
            if changed:
                self._imports.clear()
            return {**self.stats(), "changed": changed}

    def update(self, path: str) -> None:
        with self._lock:
            row = self._db.execute("SELECT sha FROM files WHERE path=?", (path,)).fetchone()
            if (self.root / path).is_file():
                self._index(path, row[0] if row else None)
            elif row:
                self._forget(path)
            self._db.commit()
            self._imports.pop(path, None)

    def _forget(self, path: str) -> None:
        self._db.execute("DELETE FROM search WHERE rowid IN (SELECT id FROM nodes WHERE path=?)", (path,))
        for table in ("files", "nodes", "refs", "imports"):
            self._db.execute(f"DELETE FROM {table} WHERE path=?", (path,))

    def _index(self, path: str, known_sha: Optional[str]) -> int:
        data = (self.root / path).read_bytes()
        sha = hashlib.sha1(data).hexdigest()
        if sha == known_sha:
            return 0
        text = data.decode("utf-8", "replace")
        parsed = parse(path, text)
        self._forget(path)
        if parsed is None:
            return 0
        lines = text.count("\n") + 1
        self._db.execute("INSERT INTO files VALUES(?,?,?,?)", (path, sha, parsed.language, lines))
        ids = {}
        insert = "INSERT INTO nodes(path,qname,name,kind,start,end,signature,doc) VALUES(?,?,?,?,?,?,?,?)"
        ids[""] = self._db.execute(insert, (path, path, PurePosixPath(path).name, "file", 1, lines, "", "")).lastrowid
        for s in parsed.symbols:
            nid = self._db.execute(insert, (path, s.qname, s.name, s.kind, s.start, s.end, s.signature, s.doc)).lastrowid
            ids[s.qname] = nid
            self._db.execute("INSERT INTO search(rowid,name,qname,doc,path) VALUES(?,?,?,?,?)",
                             (nid, " ".join(words(s.name)), " ".join(words(s.qname)), s.doc, " ".join(words(path))))
        self._db.executemany("INSERT INTO refs VALUES(?,?,?,?,?,?)",
                             [(path, ids.get(r.src, ids[""]), r.name, r.kind, r.line, r.receiver) for r in parsed.refs])
        self._db.executemany("INSERT INTO imports VALUES(?,?,?)", [(path, m, n) for m, n in parsed.imports])
        return 1

    # ---- lookups -----------------------------------------------------------

    def _nodes(self, sql: str, args=()) -> List[Node]:
        with self._lock:
            return [Node(*r) for r in self._db.execute(
                f"SELECT n.id,n.path,n.qname,n.name,n.kind,n.start,n.end,n.signature,n.doc FROM nodes n {sql}", args)]

    def stats(self) -> Dict[str, int]:
        with self._lock:
            one = lambda q: self._db.execute(q).fetchone()[0]  # noqa: E731
            return {"files": one("SELECT count(*) FROM files"), "symbols": one("SELECT count(*) FROM nodes WHERE kind!='file'"),
                    "references": one("SELECT count(*) FROM refs")}

    def languages(self) -> Dict[str, int]:
        with self._lock:
            return dict(self._db.execute("SELECT language, count(*) c FROM files GROUP BY 1 ORDER BY c DESC"))

    def find(self, name: str) -> List[Node]:
        """Symbols by exact name, 'Class.method' or 'path/file.py::name'."""
        path = None
        if "::" in name:
            path, name = name.split("::", 1)
        hits = self._nodes("WHERE n.kind!='file' AND (n.name=? OR n.qname=? OR n.qname LIKE ?) ORDER BY n.path, n.start",
                           (name, name, f"%.{name}" if "." in name else name))
        return [h for h in hits if not path or h.path.endswith(path)]

    def find_in(self, path: str) -> List[Node]:
        return self._nodes("WHERE n.path=? AND n.kind!='file'", (path,))

    def _file_imports(self, path: str) -> List[Tuple[str, str]]:
        if path not in self._imports:
            with self._lock:
                self._imports[path] = self._db.execute("SELECT module, names FROM imports WHERE path=?", (path,)).fetchall()
        return self._imports[path]

    def _imported(self, path: str, target: Node) -> bool:
        """Does `path` import the file or the symbol where `target` lives?"""
        t = PurePosixPath(target.path)
        stem = t.parent.name if t.stem in ("__init__", "index", "mod") else t.stem
        for module, names in self._file_imports(path):
            tail = [s for s in re.split(r"[./\\:]+", re.sub(r"\.(js|jsx|ts|tsx|h|hpp|py)$", "", module)) if s]
            if tail and (tail[-1] == stem or tail[-1] == t.parent.name):
                return True
            listed = _name_set(names)
            if stem in listed or (target.name in listed and tail and any(s in t.parts or s == stem for s in tail)):
                return True
        return False

    def resolve(self, path: str, src_qname: str, name: str, receiver: str) -> Tuple[List[Node], bool]:
        """Best definitions for a reference. The flag is True when they were matched by scope or import, not just by name."""
        candidates = self._nodes("WHERE n.name=? AND n.kind NOT IN ('file','impl')", (name,))
        if not candidates:
            return [], False
        own = src_qname.rsplit(".", 1)[0] if "." in src_qname else ""
        root = receiver.split(".")[0]
        implicit_this = not receiver and language_of(path) in ("java", "csharp", "cpp", "kotlin", "swift", "ruby")
        if own and (receiver in _SELF or implicit_this):
            mine = [c for c in candidates if c.path == path and c.qname == f"{own}.{name}"]
            if mine:
                return mine, True
        if not receiver:
            local = [c for c in candidates if c.path == path and c.kind != "method"]
            if local:
                return local, True
        elif root not in _SELF:
            typed = [c for c in candidates if c.qname == f"{root}.{name}"]
            if typed:
                return typed, True
        imported = [c for c in candidates if c.path != path and self._imported(path, c)]
        if imported:
            return imported, True
        if receiver:
            candidates = [c for c in candidates if c.kind == "method"] or candidates
        near = [c for c in candidates if PurePosixPath(c.path).parent == PurePosixPath(path).parent]
        best = near or candidates
        return (best, False) if len(best) <= 3 else ([], False)

    def callees(self, node: Node) -> List[Tuple[Node, str, int, bool]]:
        with self._lock:
            refs = self._db.execute("SELECT name, kind, line, receiver FROM refs WHERE src=? ORDER BY line", (node.id,)).fetchall()
        out, seen = [], set()
        for name, kind, line, receiver in refs:
            targets, sure = self.resolve(node.path, node.qname, name, receiver)
            for t in targets:
                if t.id != node.id and t.id not in seen:
                    seen.add(t.id)
                    out.append((t, kind, line, sure))
        return out

    def callers(self, node: Node) -> List[Tuple[Node, str, int, bool]]:
        with self._lock:
            refs = self._db.execute(
                "SELECT s.id,s.path,s.qname,s.name,s.kind,s.start,s.end,s.signature,s.doc, r.kind, r.line, r.receiver "
                "FROM refs r JOIN nodes s ON s.id=r.src WHERE r.name=? ORDER BY r.path, r.line LIMIT 2000", (node.name,)).fetchall()
        out, seen = [], set()
        for row in refs:
            src, (kind, line, receiver) = Node(*row[:9]), row[9:]
            if src.id == node.id or src.id in seen:
                continue
            targets, sure = self.resolve(src.path, src.qname, node.name, receiver)
            if any(t.id == node.id for t in targets):
                seen.add(src.id)
                out.append((src, kind, line, sure))
        return out

    def path_between(self, a: Node, b: Node, depth: int = 4) -> Optional[List[Node]]:
        frontier, seen = [[a]], {a.id}
        for _ in range(depth):
            nxt = []
            for trail in frontier:
                for t, *_ in self.callees(trail[-1]):
                    if t.id == b.id:
                        return trail + [t]
                    if t.id not in seen and len(seen) < 400:
                        seen.add(t.id)
                        nxt.append(trail + [t])
            frontier = nxt
        return None

    def search(self, query: str, limit: int = 12) -> List[Node]:
        """Exact symbol names first, then full-text over split names, docs and paths."""
        scores: Dict[int, float] = defaultdict(float)
        found: Dict[int, Node] = {}
        for token in dict.fromkeys(re.findall(r"[A-Za-z_$][\w$]*(?:(?:\.|::)[A-Za-z_$][\w$]*)*", query)):
            looks_like_symbol = bool(re.search(r"[A-Z_.]|::", token[1:])) or token[:1].isupper()
            hits = self.find(token) if looks_like_symbol or token.lower() not in _STOP else []
            for h in hits[:8]:
                found[h.id] = h
                scores[h.id] += (100 if looks_like_symbol else 12) / len(hits[:8]) ** 0.5
        for file in re.findall(r"[\w./-]+\.\w{1,4}\b", query):
            for h in self._nodes("WHERE n.path LIKE ? AND n.kind!='file' ORDER BY n.start LIMIT 6", (f"%{file}",)):
                found[h.id] = h
                scores[h.id] += 40
        terms = [w for w in dict.fromkeys(words(query)) if w not in _STOP and len(w) > 1]
        if terms:
            match = " OR ".join(f'"{t}"' for t in terms)
            with self._lock:
                rows = self._db.execute("SELECT rowid, bm25(search, 10, 4, 3, 1.5) FROM search WHERE search MATCH ? ORDER BY 2 LIMIT 60",
                                        (match,)).fetchall()
            top = max((-r[1] for r in rows), default=1) or 1
            for rowid, rank in rows:
                node = found.get(rowid) or self._nodes("WHERE n.id=?", (rowid,))[0]
                found[rowid] = node
                hit = len(set(words(f"{node.qname} {node.path} {node.doc}")) & set(terms)) / len(terms)
                scores[rowid] += 20 * (-rank / top) * (0.4 + hit)
                if "test" in node.path.lower() and "test" not in terms:
                    scores[rowid] *= 0.4
        return [found[i] for i in sorted(scores, key=lambda i: (-scores[i], i))[:limit]]

    # ---- explore: the one call an agent needs ------------------------------

    def explore(self, query: str, max_chars: int = 14_000) -> str:
        """Source of the symbols a question is about, the calls between them, and what depends on them."""
        seeds = self.search(query)
        if not seeds:
            return f"No symbols match {query!r}. Try search_text for strings, config or docs."
        body, used, shown = [], 0, []
        by_file: Dict[str, List[Node]] = defaultdict(list)
        for n in seeds:
            if any(s.path == n.path and s.start <= n.start and n.end <= s.end for s in shown):
                continue
            text = self._source(n, max_chars // 3)
            if used + len(text) > max_chars * 0.75:
                if used:
                    continue
            used += len(text)
            shown.append(n)
            by_file[n.path].append(n)
        for path, nodes in by_file.items():
            body.append(f"## {path}")
            body += [self._source(n, max_chars // 3) for n in sorted(nodes, key=lambda n: n.start)]

        trails = []
        for a in shown[:5]:
            for b in shown[:5]:
                trail = self.path_between(a, b) if a.id != b.id else None
                if trail:
                    trails.append(" -> ".join(f"{t.qname} ({t.where})" for t in trail))
        # A trail contained in a longer one says nothing new.
        trails = [t for t in dict.fromkeys(trails) if not any(t != u and t in u for u in trails)]
        links = []
        for n in shown[:6]:
            for label, edges in (("used by", self.callers(n)), ("uses", self.callees(n))):
                if edges:
                    names = [f"{e.qname} ({e.path}:{line if label == 'used by' else e.start}){'' if sure else ' ~'}"
                             for e, _, line, sure in edges[:8]]
                    more = f", and {len(edges) - 8} more" if len(edges) > 8 else ""
                    links.append(f"- {n.qname} {label}: {', '.join(names)}{more}")
        if trails:
            body.append("## Call paths\n" + "\n".join(f"- {t}" for t in trails[:6]))
        if links:
            body.append("## Connections (~ means matched by name only)\n" + "\n".join(links))
        rest = [n for n in seeds if n not in shown]
        if rest:
            body.append("## Also relevant\n" + "\n".join(f"- {n.kind} {n.qname} ({n.where})" for n in rest))
        text = "\n\n".join(body)
        return text if len(text) <= max_chars else text[:max_chars] + "\n[cut: ask about fewer symbols]"

    def _source(self, n: Node, limit: int) -> str:
        try:
            lines = (self.root / n.path).read_text("utf-8", "replace").split("\n")
        except OSError:
            return ""
        out, size = [], 0
        for i in range(n.start, min(n.end, len(lines)) + 1):
            line = f"{i}\t{lines[i - 1]}"
            size += len(line) + 1
            if size > limit:
                out.append(f"[lines {i}-{n.end} not shown: read_file {n.path} offset={i}]")
                break
            out.append(line)
        return "\n".join(out)

    def impact(self, name: str, depth: int = 2) -> str:
        """Everything that would be affected by changing a symbol."""
        nodes = self.find(name)
        if not nodes:
            return f"No symbol named {name!r}."
        out = []
        for n in nodes[:4]:
            out.append(f"{n.kind} {n.qname} ({n.where})")
            frontier, seen = [n], {n.id}
            for level in range(1, depth + 1):
                nxt = []
                for node in frontier:
                    for src, kind, line, sure in self.callers(node):
                        if src.id not in seen:
                            seen.add(src.id)
                            nxt.append(src)
                            if len(seen) < 80:
                                out.append(f"{'  ' * level}{kind} from {src.qname} ({src.path}:{line}){'' if sure else ' ~'}")
                frontier = nxt
            if len(seen) == 1:
                out.append("  nothing in this repository refers to it")
        return "\n".join(out)

    def _hot(self, limit: int) -> List[tuple]:
        """Symbols referred to from the most places. Names defined four times or more are too vague to rank."""
        with self._lock:
            return self._db.execute(
                "SELECT n.path, n.qname, n.kind, n.signature, count(DISTINCT r.src) c FROM nodes n JOIN refs r ON r.name=n.name "
                "WHERE n.kind NOT IN ('file','impl') GROUP BY n.id HAVING (SELECT count(*) FROM nodes m WHERE m.name=n.name) < 4 "
                "ORDER BY c DESC LIMIT ?", (limit,)).fetchall()

    def hubs(self, limit: int = 24) -> List[dict]:
        return [{"path": p, "name": q, "kind": k, "users": c} for p, q, k, _, c in self._hot(limit)]

    def overview(self, max_chars: int = 5_000) -> str:
        """A map of the repository: directories, then the symbols most other code leans on."""
        with self._lock:
            files = self._db.execute("SELECT path, lines FROM files ORDER BY path").fetchall()
        dirs: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        for path, lines in files:
            d = str(PurePosixPath(path).parent)
            dirs[d][0] += 1
            dirs[d][1] += lines
        langs = ", ".join(f"{k} ({v} files)" for k, v in self.languages().items())
        out = [f"Languages: {langs or 'none recognised'}", "", "Directories:"]
        out += [f"  {d}/  {n} files, {ln} lines" for d, (n, ln) in sorted(dirs.items())[:60]]
        out += ["", "Most used symbols:"] + [f"  {path}: {sig or q}  [{c} users]" for path, q, _, sig, c in self._hot(25)]
        return "\n".join(out)[:max_chars]

    def neighbourhood(self, name: str, limit: int = 40) -> dict:
        """Nodes and edges around a symbol, for the graph view in the UI."""
        roots = self.find(name) or self.search(name, 1)
        if not roots:
            return {"nodes": [], "edges": []}
        root = roots[0]
        nodes, edges = {root.id: root}, []
        for n, kind, _, sure in self.callers(root)[:limit // 2]:
            nodes[n.id] = n
            edges.append({"from": n.id, "to": root.id, "kind": kind, "sure": sure})
        for n, kind, _, sure in self.callees(root)[:limit // 2]:
            nodes[n.id] = n
            edges.append({"from": root.id, "to": n.id, "kind": kind, "sure": sure})
        return {"root": root.id, "edges": edges, "nodes": [
            {"id": n.id, "name": n.qname if n.kind != "file" else n.name, "kind": n.kind, "path": n.path, "line": n.start,
             "signature": n.signature} for n in nodes.values()]}


def _worth_indexing(p: Path) -> bool:
    return bool(language_of(p.name) and not re.search(r"\.min\.|\.bundle\.|_pb2\.py$|\.d\.ts$", p.name)
                and not p.is_symlink() and p.stat().st_size <= MAX_FILE_BYTES)


def _name_set(names: str) -> set:
    return set(_IDENTS.findall(names))


_IDENTS = re.compile(r"[A-Za-z_$][\w$]*")
