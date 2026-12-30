"""Puts what was computed about a change next to what the rules found, and prepares the small piece of code a model needs."""

import re
from typing import Dict, List, Optional, Set, Tuple

from app.insight.project import Project, in_tests
from app.insight.review import Mark, _finding
from app.insight.wiring import Wiring
from app.proof import check, flow
from app.proof.ir import Module, walk

FOLLOW_LINES = 250_000  # how much code is followed for data flow


def _texts(project: Project) -> Dict[str, str]:
    return {s.path: s.text for s in project.code}


def behaviour(old: Project, new: Project) -> dict:
    """What the change does to the functions it touches."""
    before, after = _texts(old), _texts(new)
    changed = {p for p in after if before.get(p) != after[p]}
    return check.check({p: before[p] for p in changed if p in before}, {p: after[p] for p in changed}, after.items, skip=lambda p: in_tests(p) or new.by_tool(new.sources[p]))


def modules(project: Project) -> Dict[str, Module]:
    made, lines = {}, 0
    for source in project.code:
        if in_tests(source.path) or project.by_tool(source):
            continue
        lines += len(source.lines)
        if lines > FOLLOW_LINES:
            break
        module = check._lower(source.path, source.text)
        if module:
            made[source.path] = module
    return made


def outside_data(project: Project, wiring: Wiring) -> List[dict]:
    """Ways from outside data to a dangerous place, across files."""
    graph, made = project.graph, modules(project)
    calls: Dict[Tuple[str, int, str], int] = {}
    for node, edges in graph.out.items():
        for e in edges:
            if e.certain and graph.symbols[e.target]:
                calls[graph.files[node], e.line, graph.symbols[e.target].name] = e.target

    def link(path: str, line: int, name: str) -> Optional[Tuple[str, str]]:
        target = calls.get((path, line, name))
        if target is None:
            target = next((t for (p, _, n), t in ((k, v) for k, v in calls.items() if k[0] == path and k[2] == name)), None)
        if target is None or graph.files[target] not in made:
            return None
        title = graph.label(target).split(" (")[0]
        functions = made[graph.files[target]].functions
        return (graph.files[target], title) if title in functions else (graph.files[target], name) if name in functions else None

    handlers: Set[Tuple[str, int]] = set()
    for route in wiring.routes:
        symbol = graph.symbols[route.handler] if route.handler is not None and route.handler >= 0 else None
        if symbol and not route.lines:
            handlers.add((graph.files[route.handler], symbol.start))
    return flow.follow(made, handlers, link)


def mark(project: Project, wiring: Wiring, checks: Optional[dict]) -> List[dict]:
    """Findings that were computed: they carry their evidence with them."""
    found = []
    for way in outside_data(project, wiring):
        first, last = way["steps"][0], way["steps"][-1]
        note = " → ".join(f"{s['what']} ({s['file'].rsplit('/', 1)[-1]}:{s['line']})" for s in way["steps"])
        finding = _finding(project, Mark("outside-data", last["file"], last["line"], last["line"], note[0].upper() + note[1:]))
        found.append({**finding, "title": way["title"], "why": way["why"], "instead": way["instead"], "level": "likely", "path": way["steps"], "start_at": f"{first['file']}:{first['line']}"})
    for row in (checks or {}).get("functions", ()):
        if row["blocks"] or row["status"] == "new" and row["kind"] in ("crash", "endless"):
            rule = "breaks-input" if row["blocks"] else "fails-on-input"
            found.append({**_finding(project, Mark(rule, row["file"], row["at"], row["at"], check.sentence(row))), "level": row["level"], "where": row["name"]})
    for call in (checks or {}).get("callers", ()):
        found.append({**_finding(project, Mark("misfit-call", call["file"], call["line"], call["line"], f"`{call['name']}` gets {call['given']} here, but it {call['takes']}.")), "level": "proven"})
    return found


def merge(findings: List[dict], computed: List[dict]) -> List[dict]:
    """Computed findings replace a guess of the rules about the same line."""
    places = {(f["file"], f["line"]) for f in computed if f["rule"] == "outside-data"}
    kept = [f for f in findings if not (f["rule"] in ("sql-text", "shell-text", "eval", "raw-html", "unsafe-load") and (f["file"], f["line"]) in places)]
    order = ["high", "medium", "low"]
    level = {"proven": 0, "likely": 1, "opinion": 2}
    out = sorted([*computed, *kept], key=lambda f: (order.index(f["severity"]), level[f["level"]], f["kind"] == "slop", in_tests(f["file"]), f["file"], f["line"]))
    for number, finding in enumerate(out, 1):
        finding["id"] = f"R{number}"
    return out


# ---- the piece of code a model needs ---------------------------------------------------------------------------------


def slices(old: Project, new: Project, limit: int = 60) -> List[dict]:
    """For each changed function: its code before and after, the places that call it, and the first lines of what it calls."""
    graph, out = new.graph, []
    for path in sorted(p for p in _texts(new) if not in_tests(p)):
        source, was = new.sources[path], old.sources.get(path)
        if was is not None and was.text == source.text or new.by_tool(source):
            continue
        a, b = check._lower(path, was.text) if was else None, check._lower(path, source.text)
        if not b:
            continue
        pairs = check.behaviour.changed(a, b) if a else [(None, f) for f in b.functions.values()]
        nodes = {graph.symbols[n].start: n for n in new.symbols_in(path)}
        for before, after in pairs[: limit - len(out)]:
            node = nodes.get(after.line)
            callers = [_around(new, e.target, e.line) for e in graph.into.get(node, ())[:10]] if node is not None else []
            calls = [f"{graph.files[e.target]}:{graph.symbols[e.target].start} {graph.symbols[e.target].signature}  {new.about(e.target)}".strip() for e in graph.out.get(node, ())[:14] if e.certain and graph.symbols[e.target]] if node is not None else []
            out.append({
                "file": path, "name": after.title, "line": after.line, "end": after.end, "before": "\n".join(was.lines[before.line - 1 : before.end]) if before else "", "after": "\n".join(source.lines[after.line - 1 : after.end]),
                "callers": [c for c in callers if c], "calls": list(dict.fromkeys(calls)), "mentions": sorted({x[2] for x in walk(after.body) if x[0] == "var" and x[2] in b.constants})[:12],
            })  # fmt: skip
    return out


def _around(project: Project, node: int, line: int) -> str:
    path = project.graph.files[node]
    source = project.sources.get(path)
    if not source or in_tests(path):
        return ""
    lines = source.lines[max(0, line - 3) : line + 3]
    return f"{path}:{line} in {project.graph.label(node).split(' (')[0]}\n" + "\n".join(lines)


def whole_files(old: Project, new: Project) -> int:
    """Characters a reviewer reads who opens every changed file and every file directly connected to one."""
    graph = new.graph
    changed = {p for p in new.sources if p in graph.facts and (p not in old.sources or old.sources[p].text != new.sources[p].text) and not in_tests(p)}
    near = set(changed)
    for path in changed:
        for node in [graph.base.get(path, -1), *new.symbols_in(path)]:
            near |= {graph.files[e.target] for e in [*graph.out.get(node, ()), *graph.into.get(node, ())] if e.certain}
    return sum(len(new.sources[p].text) for p in near if p in new.sources and not in_tests(p))


# ---- several repositories as one system ---------------------------------------------------------------------------------


def across(old: Optional[Project], new: Project, wiring: Wiring, before: Optional[Wiring]) -> List[dict]:
    """Where one repository of a system no longer fits another: an address that is gone, or a field that others still read."""
    if not before or not old:
        return []
    out, still = [], {(r.method, "/".join(_plain(r.path))) for r in wiring.routes}
    for request in before.requests:
        route = before.routes[request.route]
        if (route.method, "/".join(_plain(route.path))) not in still and new.sources.get(request.file) and old.sources[request.file].text == new.sources[request.file].text:
            out.append({**_finding(new, Mark("lost-address", request.file, request.line, request.line, f"This calls {route.method} {route.path}, which `{route.file}` no longer offers.")), "level": "likely"})
    fields = [_fields(old, r) for r in before.routes]
    for index, route in enumerate(before.routes):
        gone = {n for n in fields[index] if len(n) > 3} - _every_word(new, route.file)
        if not gone:
            continue
        for request in (r for r in before.requests if r.route == index):
            source = new.sources.get(request.file)
            if not source:
                continue
            elsewhere = {n for r in before.requests if r.file == request.file and r.route != index for n in fields[r.route]}
            gone -= elsewhere  # it may come from another address this file asks
            for name in sorted(gone):
                spot = re.search(rf"(\.|[\"'\[{{,]\s*){re.escape(name)}\b", source.code)
                if spot:
                    line = source.line_at(spot.start())
                    out.append({**_finding(new, Mark("lost-field", request.file, line, line, f"`{name}` was part of {route.method} {route.path} and is gone from `{route.file}`.")), "level": "likely"})
    return out


def _plain(path: str) -> List[str]:
    return [("*" if re.match(r"[:{<$*]", p) else p) for p in path.strip("/").split("/")]


def _fields(project: Project, route) -> Set[str]:
    """Names of the fields a route answers with or reads: keys of the maps in its handler."""
    source = project.sources[route.file]
    module = check._lower(route.file, source.text)
    symbol = project.graph.symbols[route.handler] if route.handler is not None and route.handler >= 0 else None
    first, last = route.lines or ((symbol.start, symbol.end) if symbol else (route.line, route.line + 40))
    found: Set[str] = set()
    for f in module.functions.values() if module else ():
        if f.line <= last and f.end >= first:
            for x in walk(f.body):
                if x[0] == "dict" and first <= x[1] <= last:
                    found |= {k[2] for k, _ in x[2] if k and k[0] == "const" and isinstance(k[2], str)}
    if not found:
        found = {m[1] for line in source.lines[first - 1 : last] for m in re.finditer(r"[\"'](\w{3,})[\"']\s*:", line)}
    return {n for n in found if len(n) > 2}


def _every_word(project: Project, path: str) -> Set[str]:
    source = project.sources.get(path)
    return set(re.findall(r"\w+", source.text)) if source else set()


