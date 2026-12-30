"""Answers questions about one symbol or file from a finished analysis: who uses it, what breaks, and the code around a question."""

import json
import re
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Dict, List, Optional

from app.services.repo_context import RepoSnapshot, bm25, widen

KINDS = ["calls", "extends", "uses"]


class _Files(RepoSnapshot):
    def __init__(self, root: Path):
        self.root, self.paths = root, []


class Index:
    def __init__(self, folder: Path, root: Path):
        data = json.loads((folder / "index.json").read_text("utf-8"))
        self.symbols = data["symbols"]
        self.files, self.imports, self.tests, self.unresolved = _Files(root), data["imports"], set(data["tests"]), data["unresolved"]
        self.slices, self.whole = data.get("slices", []), data.get("whole", 0)
        self.out, self.into = defaultdict(list), defaultdict(list)
        for a, b, kind, sure, line in data["edges"]:
            self.out[a].append((b, kind, sure, line))
            self.into[b].append((a, kind, sure, line))
        self.of_file: Dict[str, List[int]] = defaultdict(list)
        self.by_name: Dict[str, List[int]] = defaultdict(list)
        for node, symbol in enumerate(self.symbols):
            self.of_file[symbol[0]].append(node)
            if symbol[1]:
                self.by_name[symbol[1]].append(node)

    def name(self, node: int) -> str:
        path, name, _, _, _, parent, _, _ = self.symbols[node]
        return (f"{self.symbols[parent][1]}.{name}" if parent >= 0 and self.symbols[parent][1] else name) or path

    def view(self, node: int) -> dict:
        path, _, kind, start, end, _, signature, about = self.symbols[node]
        return {"id": node, "name": self.name(node), "file": path, "kind": kind, "line": start, "end": end, "signature": signature, "about": about}

    def find(self, target: str) -> List[int]:
        """`target` is a node number, a file, a symbol, `Class.method` or `file::symbol`."""
        target = target.strip()
        if target.isdigit() and int(target) < len(self.symbols):
            return [int(target)]
        if target in self.of_file:
            return list(self.of_file[target])
        path, _, name = target.rpartition("::") if target.split("::")[0] in self.of_file else ("", "", target)
        owner, _, last = re.sub(r"::|#", ".", name.rstrip("()")).rpartition(".")
        found = [n for n in self.by_name.get(last, ()) if not path or self.symbols[n][0] == path]
        return [n for n in found if self.name(n).endswith(f"{owner}.{last}")] if owner else found

    def search(self, text: str, limit: int = 20) -> List[dict]:
        words = [w for w in re.split(r"[^\w]+", text.lower()) if w]
        scored = []
        for node, symbol in enumerate(self.symbols):
            name = (symbol[1] or symbol[0]).lower()
            whole = f"{name} {symbol[0].lower()} {symbol[7].lower()}"
            if words and all(w in whole for w in words):
                scored.append((-(10 * (name == words[-1]) + 5 * name.startswith(words[0]) + 3 * (words[0] in name)), len(name), node))
        return [self.view(n) for _, _, n in sorted(scored)[:limit]]

    def impact(self, target: str, depth: int = 4) -> Optional[dict]:
        """Everything that may notice a change to `target`, by distance."""
        roots = self.find(target)
        if not roots:
            return None
        whole = target in self.of_file
        distance, through, queue = {n: 0 for n in roots}, {}, deque(roots)
        while queue:
            node = queue.popleft()
            if distance[node] >= depth:
                continue
            for source, kind, sure, line in self.into.get(node, ()):
                if source not in distance and not (whole and self.symbols[source][0] == target):
                    distance[source], through[source] = distance[node] + 1, (node, KINDS[kind], bool(sure), line)
                    queue.append(source)
        users = [{**self.view(n), "distance": d, "through": self.name(through[n][0]), "how": through[n][1], "sure": through[n][2], "at": through[n][3], "test": self.symbols[n][0] in self.tests} for n, d in distance.items() if d]
        users.sort(key=lambda u: (u["test"], u["distance"], u["file"], u["line"]))
        importers = {p for p, items in self.imports.items() if whole and any(target in i[4] for i in items)}
        files: Dict[str, int] = {}
        for user in users:
            files[user["file"]] = min(user["distance"], files.get(user["file"], 9))
        for path in importers:
            files.setdefault(path, 1)
        files.pop(target, None)
        names = {self.symbols[n][1] for n in roots if self.symbols[n][1]}
        maybe = [{"file": self.symbols[n][0], "line": line, "name": name} for name in names for n, line in self.unresolved.get(name, ())]
        code = [f for f in files if f not in self.tests]
        return {
            "target": self.view(roots[0]) if not whole else {"name": target, "file": target, "kind": "file", "line": 1}, "same_name": len(roots) if not whole else 1,
            "users": users[:300], "files": files, "tests": sorted(f for f in files if f in self.tests), "maybe": maybe[:20] if len(maybe) <= 20 else [], "maybe_count": len(maybe),
            "risk": "none" if not files else "low" if len(code) <= 2 else "medium" if len(code) <= 8 else "high",
        }  # fmt: skip

    def file(self, path: str) -> Optional[dict]:
        if path not in self.of_file:
            text = self.files.read(path)
            return {"path": path, "code": text, "symbols": [], "imports": [], "used_by": []} if text is not None else None
        symbols = [{**self.view(n), "users": len({a for a, *_ in self.into.get(n, ())}), "depth": self._depth(n)} for n in self.of_file[path] if self.symbols[n][1]]
        imports = [{"module": m, "line": line, "from": origin, "what": what, "files": files, "names": names} for m, line, origin, what, files, names in self.imports.get(path, ())]
        used: Dict[str, Counter] = defaultdict(Counter)
        for node in self.of_file[path]:
            for source, *_ in self.into.get(node, ()):
                if self.symbols[source][0] != path:
                    used[self.symbols[source][0]][self.name(node)] += 1
        for other, items in self.imports.items():
            if other != path and any(path in i[4] for i in items):
                used.setdefault(other, Counter())
        return {"path": path, "code": self.files.read(path), "symbols": symbols, "imports": imports, "used_by": [{"file": f, "names": [n for n, _ in names.most_common(4)]} for f, names in sorted(used.items())]}

    def _depth(self, node: int) -> int:
        depth, parent = 0, self.symbols[node][5]
        while parent >= 0 and self.symbols[parent][1] and depth < 5:
            depth, parent = depth + 1, self.symbols[parent][5]
        return depth

    def around(self, target: str, limit: int = 14) -> Optional[dict]:
        """One symbol, who calls it, and what it calls."""
        found = self.find(target)
        node = next((n for n in found if self.symbols[n][1]), found[0] if found else None)
        if node is None:
            return None

        def side(edges) -> List[dict]:
            return [{**self.view(n), "how": KINDS[k], "sure": bool(s), "at": line} for n, k, s, line in sorted(edges, key=lambda e: (self.symbols[e[0]][0] in self.tests, not e[2]))[:limit]]

        path, _, _, start, end, *_ = self.symbols[node]
        code = (self.files.read(path) or "").split("\n")[start - 1 : min(end, start + 119)]
        into, out = self.into.get(node, []), self.out.get(node, [])
        return {"symbol": self.view(node), "code": "\n".join(code), "users": side(into), "uses": side(out), "more_users": max(0, len(into) - limit), "more_uses": max(0, len(out) - limit)}

    def context(self, question: str, budget: int = 24_000) -> str:
        """One answer in place of many file reads: the code that matters for a question, with its callers and what it calls."""
        texts = {str(n): f"{s[1]} {s[1]} {s[1]} {s[0]} {s[6]} {s[7]}" for n, s in enumerate(self.symbols) if s[1]}
        scores = bm25(widen(question) if " " in question.strip() else question, texts)
        written = set(re.findall(r"[A-Za-z_]\w{2,}", question))
        for node, symbol in enumerate(self.symbols):
            if symbol[1]:
                scores[str(node)] = scores[str(node)] * (0.4 if symbol[0] in self.tests else 1) + (100 if symbol[1] in written and (len(symbol[1]) > 6 or "_" in symbol[1] or symbol[1] != symbol[1].lower()) else 0)
        best = [int(n) for n in sorted(scores, key=lambda n: -scores[n])[:10] if scores[n] > 0]
        for node in best[:3]:
            best += [b for b, kind, sure, _ in self.out.get(node, ())[:4] if sure and not kind and self.symbols[b][1]]
        parts, shown = [], defaultdict(list)
        for node in dict.fromkeys(best):
            path, _, _, start, end, _, signature, _ = self.symbols[node]
            if any(a <= start and end <= b for a, b in shown[path]):
                continue
            lines = (self.files.read(path) or "").split("\n")[start - 1 : end]
            text = f"--- {path}:{start}-{end} ---\n" + "\n".join(lines[:160] + ([f"[{len(lines) - 160} more lines]"] if len(lines) > 160 else []))
            for title, edges in (("Called by", self.into), ("Calls", self.out)):
                names = [f"{self.name(n)} ({self.symbols[n][0]}:{line if title == 'Called by' else self.symbols[n][3]})" for n, _, _, line in edges.get(node, ())[:8]]
                text += f"\n[{title}: {', '.join(names)}]" if names else ""
            if len(text) > budget:
                text = f"{path}:{start}  {signature}"
            if len(text) > budget:
                break
            budget -= len(text)
            shown[path].append((start, end))
            parts.append(text)
        return "\n\n".join(parts) or "Nothing in the code matches these words. Try the name of a function, class or file."
