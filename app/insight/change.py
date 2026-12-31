"""Explains a change: what each edited part did before, what it does now, who notices, and what there is to learn from it."""

import difflib
import hashlib
import posixpath
import re
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from app.insight import knowledge
from app.insight import map as project_map
from app.hardware import touches
from app.insight.concepts import CONCEPTS
from app.insight.map import language_name
from app.insight.project import Project, in_tests
from app.insight.source import Source
from app.insight.wiring import Wiring

MAX_FILES, MAX_LINES = 80, 420  # shown in full; the rest is named
ORDER = {"data": 0, "logic": 1, "api": 2, "ui": 3, "setup": 4, "tests": 5, "docs": 6}


class Version(NamedTuple):
    project: Project
    wiring: Wiring


def _names(project: Project, path: str) -> Dict[str, int]:
    """Qualified name -> node, for everything defined in a file."""
    if path not in project.graph.facts:
        return {}
    return {project.graph.label(n).split(" (")[0]: n for n in project.symbols_in(path)}


def _text(project: Project, node: int) -> str:
    """The code of a symbol without what is defined inside it: that is told separately."""
    symbol, source = project.graph.symbols[node], project.sources[project.graph.files[node]]
    inner = {n for child in project.graph._members[node].values() for s in [project.graph.symbols[child]] if symbol.start < s.start for n in range(s.start, s.end + 1)}
    return "\n".join(source.code_lines[n - 1] for n in range(symbol.start, symbol.end + 1) if n not in inner)


_PLAIN = set(
    "and or not with None True False null true false undefined for while return if else elif try except finally await async new this self let const var function def lambda "
    "str int bool float list dict set tuple len range string number strip split join append get items keys values map filter print the".split()
)


def _words(old: str, new: str) -> List[str]:
    """For changes that no other sentence covers: the names and numbers that came, and those that went."""
    find = lambda text: [w for w in dict.fromkeys(re.findall(r"[A-Za-z_]\w{2,}|\b\d{2,}(?:\.\d+)?\b", text)) if w not in _PLAIN]  # noqa: E731
    before, after = find(old), find(new)
    came, went = [w for w in after if w not in before], [w for w in before if w not in after]
    if len(came) == len(went) == 1:
        return [f"`{went[0]}` became `{came[0]}`."]
    return ([f"Works with {_listed(came, 3)} now."] if came else []) + ([f"Does without {_listed(went, 3)} now."] if went else [])


_SETTING = re.compile(r"""^\s*(?:export\s+|const\s+|-\s+)?["']?([\w@/.-]+)["']?\s*(?::=|[:=]=?|>=|~=|\s(?=v\d))\s*(.+?),?\s*$""")


def _settings(old: Source, new: Source, gone: List[int], came: List[int]) -> List[str]:
    """Settings, versions and constants that changed outside of any function."""
    def pairs(source, lines) -> Dict[str, str]:
        found = {}
        for n in lines:
            m = _SETTING.match(source.code_lines[n - 1]) if source and n <= len(source.code_lines) else None
            if m and len(m[2]) < 80 and m[2] not in ("{", "[", "(") and not re.match(r"(import|from|return|if)\b", m[1]):
                found[m[1]] = m[2].strip("\"' ")
        return found

    before, after, said = pairs(old, gone), pairs(new, came), []
    for name, value in after.items():
        known = knowledge.describe(name)
        about = f" {known.what}." if known else ""
        if name in before and before[name] != value:
            said.append(f"`{name}` goes from `{before[name]}` to `{value}`.{about}")
        elif name not in before:
            said.append(f"New: `{name}` is `{value}`.{about}")
    said += [f"`{name}` is gone." for name in before if name not in after]
    return said[:8]


def _hunks(before: List[str], after: List[str]) -> Tuple[List[dict], List[int], List[int]]:
    """(the diff in pieces, removed line numbers, added line numbers)."""
    pieces, gone, new, shown = [], [], [], 0
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=len(before) > 3_000)
    for group in matcher.get_grouped_opcodes(3):
        lines = []
        for tag, a1, a2, b1, b2 in group:
            if tag == "equal":
                lines += [[" ", a1 + i + 1, b1 + i + 1, before[a1 + i][:400]] for i in range(a2 - a1)]
                continue
            gone += range(a1 + 1, a2 + 1)
            new += range(b1 + 1, b2 + 1)
            lines += [["-", i + 1, None, before[i][:400]] for i in range(a1, a2)]
            lines += [["+", None, i + 1, after[i][:400]] for i in range(b1, b2)]
        if shown < MAX_LINES:
            pieces.append(lines[: MAX_LINES - shown])
        shown += len(lines)
    return pieces, gone, new


# ---- what is different about one function ---------------------------------------------


def _parameters(signature: str) -> Set[str]:
    inside = re.search(r"\((.*)\)", signature, re.DOTALL)
    names = re.findall(r"(?:^|,)\s*[*&.{\s]*(?:mut\s+)?([A-Za-z_$][\w$]*)", re.sub(r"\([^()]*\)|\[[^\[\]]*\]|=[^,)]*", "", inside[1])) if inside else []
    return {n for n in names if n not in ("self", "cls", "this")}


def _listed(names: List[str], limit: int = 4) -> str:
    shown = [f"`{n}`" for n in names[:limit]]
    if len(names) > limit:
        shown.append(f"{len(names) - limit} more")
    return " and ".join([", ".join(shown[:-1]), shown[-1]] if len(shown) > 1 else shown)


_FAILS = re.compile(r"\braise\s+([A-Z]\w*)|\bthrow\s+(?:new\s+)?([A-Z]\w*)")
_IF = re.compile(r"^\s*(?:\}\s*)?(?:if|elif|else if|unless|guard)\b\s*(.+?)\s*[:{]?\s*$")


def _behaviour(old: str, new: str) -> List[str]:
    """What the lines that came and went say about behaviour, in words."""
    before, after = [x.strip() for x in old.split("\n")], [x.strip() for x in new.split("\n")]
    came, went = [x for x in after if x and x not in before], [x for x in before if x and x not in after]
    said = []
    checks = [m[1].strip("() ") for x in came if (m := _IF.match(x)) and len(m[1]) < 90]
    if checks:
        said.append(f"Checks something new first: {_listed(checks, 2)}.")
    gone = [m[1].strip("() ") for x in went if (m := _IF.match(x)) and len(m[1]) < 90]
    if gone and not any(_IF.match(x) for x in came):
        said.append(f"No longer checks {_listed(gone, 2)}.")
    fails = sorted({a or b for x in came for a, b in _FAILS.findall(x)} - {a or b for x in before for a, b in _FAILS.findall(x)})
    if fails:
        said.append(f"Can now stop with {_listed(fails)}, so whoever calls it has to expect that.")
    if any(re.match(r"(try\b|\}?\s*catch\b|except\b|rescue\b)", x) for x in came) and not any(re.match(r"(try\b|\}?\s*catch\b|except\b)", x) for x in went):
        said.append("Catches errors that used to go up to the caller.")
    if any(re.match(r"(for|while)\b", x) or re.search(r"\.(map|forEach|filter)\(", x) for x in came) and not any(re.match(r"(for|while)\b", x) for x in went):
        said.append("Goes through a list now.")
    if any("await " in x for x in came) and not any("await " in x for x in before):
        said.append("Waits for something slow now, such as the network.")
    returns = lambda lines: [x for x in lines if re.match(r"return\b", x)]  # noqa: E731
    if returns(came) and returns(went) and len(returns(came)[0]) + len(returns(went)[0]) < 130:
        said.append(f"Gives back something different: `{returns(came)[0][6:].strip(' ;')}` in place of `{returns(went)[0][6:].strip(' ;')}`.")
    return said


def _calls(version: Version, node: int) -> Dict[str, str]:
    graph = version.project.graph
    return {graph.label(e.target).split(" (")[0]: graph.files[e.target] for e in graph.out.get(node, ()) if e.kind == "call" and graph.symbols[e.target]}


def _data(version: Version, node: int) -> Set[Tuple[str, str]]:
    return {(how, t.name) for t in version.wiring.tables for n, _, how in t.uses if n == node}


def _sent(version: Version, node: int) -> Set[str]:
    return {f"{r.method} {version.wiring.routes[r.route].path}" for r in version.wiring.requests if r.sender == node}


def _part(old: Version, new: Version, name: str, a: Optional[int], b: Optional[int]) -> dict:
    """One function or class that was added, changed or removed."""
    version, node = (new, b) if b is not None else (old, a)
    graph, symbol = version.project.graph, version.project.graph.symbols[node]
    said: List[str] = []
    one = two = ""
    if a is not None and b is not None:
        one, two = _text(old.project, a), _text(new.project, b)
        if one.split() == two.split():
            said.append("Only comments or layout changed. It does the same as before.")
        else:
            was, now = _parameters(old.project.graph.symbols[a].signature), _parameters(symbol.signature)
            if now - was:
                said.append(f"Takes {_listed(sorted(now - was))} now.")
            if was - now:
                said.append(f"No longer takes {_listed(sorted(was - now))}, so every caller has to match.")
            said += _behaviour(one, two)
    calls_before, calls_now = _calls(old, a) if a is not None else {}, _calls(new, b) if b is not None else {}
    inside = {c for c in calls_now if c.startswith(f"{name}.")}
    came = [c for c in calls_now if c not in calls_before and c not in inside]
    went = [c for c in calls_before if c not in calls_now]
    if b is not None:
        if came:
            said.append(f"{'Now also calls' if a is not None else 'Calls'} {_listed(came)}.")
        if went:
            said.append(f"No longer calls {_listed(went)}.")
        for how, table in sorted(_data(new, b) - (_data(old, a) if a is not None else set())):
            said.append(f"Now {how} the `{table}` data." if a is not None else f"{how.capitalize()} the `{table}` data.")
        for request in sorted(_sent(new, b) - (_sent(old, a) if a is not None else set())):
            said.append(f"Sends `{request}` to the server.")
        if a is not None and not said:
            said += _words(one, two) or ["The order or the details inside changed. Its inputs and the functions it calls are the same."]
    users = [graph.label(e.target).split(" (")[0] for e in graph.into.get(node, ()) if e.kind != "inherit" and not in_tests(graph.files[e.target])]
    return {
        "name": name, "kind": symbol.kind, "status": "changed" if a is not None and b is not None else "added" if b is not None else "removed", "line": symbol.start, "about": version.project.about(node),
        "signature": symbol.signature, "before": old.project.graph.symbols[a].signature if a is not None and b is not None and old.project.graph.symbols[a].signature != symbol.signature else "",
        "said": said, "users": list(dict.fromkeys(users))[:6], "new_calls": came[:8],
    }  # fmt: skip


# ---- the whole change ---------------------------------------------------------------------


def _ideas(source: Source, added: List[int], is_new: bool, seen: Set[str]) -> List[dict]:
    """Things worth learning that the added lines use, each told once."""
    lines, found = set(added), []
    device = touches(source)
    for concept in sorted((c for c in CONCEPTS if device or c.group != "Hardware"), key=lambda c: device and c.group != "Hardware"):
        if concept.id in seen or concept.id in ("process", "frontend", "types", "dependencies", "css"):
            continue
        spot = None
        if concept.code:
            spot = next((source.line_at(m.start()) for m in re.finditer(concept.code, source.code, re.M) if source.line_at(m.start()) in lines), None)
        if spot is None and is_new and concept.files and re.search(concept.files, source.path):
            spot = 1
        if spot is not None:
            seen.add(concept.id)
            found.append({"id": concept.id, "title": concept.title, "what": concept.what, "why": concept.why, "machine": concept.machine, "line": spot})
        if len(found) == 2:
            break
    return found


def _new_packages(old: Version, new: Version, paths: Set[str]) -> List[dict]:
    known = {project_map._package_name(p, i.module) for p, items in old.project.graph.imports.items() for i, _ in items}
    found = {}
    for path in paths:
        for item, files in new.project.graph.imports.get(path, ()):
            name = project_map._package_name(path, item.module)
            if name and not files and name not in known and name not in found and project_map.origin(new.project, path, item.module, files)[0] == "package":
                about = knowledge.describe(name)
                found[name] = {"name": name, "what": about.what if about else "", "file": path, "line": item.line}
    return list(found.values())


def explain(old: Version, new: Version, findings: List[dict], flows: List[dict]) -> dict:
    before, after = old.project, new.project
    layers = {p: project_map.layer_of(after, new.wiring, s) for p, s in after.sources.items()}
    every = sorted({*before.paths, *after.paths, *before.generated, *after.generated})
    steps, others, touched, added_lines, seen = [], [], {}, {}, set()
    for path in every:
        a, b = before.sources.get(path), after.sources.get(path)
        if a is None and b is None or path in before.generated or path in after.generated:
            one, two = before.root / path, after.root / path
            if one.is_file() != two.is_file() or one.is_file() and one.stat().st_size != two.stat().st_size:
                others.append(path)
            continue
        if a is not None and b is not None and a.text == b.text:
            continue
        hunks, gone, came = _hunks(a.lines if a else [], b.lines if b else [])
        old_names, new_names = _names(before, path), _names(after, path)
        hit = {after.graph.label(n).split(" (")[0] for line in came if b.lines[line - 1].strip() and (n := after.around(path, line)) >= 0 and after.graph.symbols[n]} if b and path in after.graph.facts else set()
        hit |= {before.graph.label(n).split(" (")[0] for line in gone if a.lines[line - 1].strip() and (n := before.around(path, line)) >= 0 and before.graph.symbols[n]} if a and path in before.graph.facts else set()
        hit |= {n for n in new_names if n not in old_names} | {n for n in old_names if n not in new_names}
        fresh = {n for n in hit if n not in old_names}
        removed = {n for n in hit if n not in new_names}
        # A new class speaks for its methods, and a removed one too.
        parts = [n for n in hit if not any(n != o and n.startswith(f"{o}.") for o in (fresh if n in fresh else removed if n in removed else ()))]
        # What holds a changed part is not itself changed, unless its own lines are.
        parts = [n for n in parts if n in fresh or n in removed or not any(o.startswith(f"{n}.") for o in hit) or _text(before, old_names[n]).split() != _text(after, new_names[n]).split()]
        made = [_part(old, new, n, old_names.get(n), new_names.get(n)) for n in parts]
        rank = {"changed": 1, "added": 0, "removed": 2}
        made.sort(key=lambda p: (rank[p["status"]], p["line"]))
        touched[path] = {n: (old_names.get(n), new_names.get(n)) for n in hit}
        added_lines[path] = came
        layer = layers.get(path) or project_map.layer_of(before, old.wiring, a)
        side, source = (new, b) if b else (old, a)
        loose = lambda project, lines: [n for n in lines if path not in project.graph.facts or not project.graph.symbols[project.around(path, n)]]  # noqa: E731
        notes = _settings(a, b, loose(before, gone) if a else [], loose(after, came) if b else []) if layer != "docs" else []
        steps.append({
            "notes": notes, "file": path, "layer": layer, "language": language_name(path), "status": "changed" if a and b else "added" if b else "removed", "added": len(came), "removed": len(gone),
            "purpose": project_map.purpose_of(side.project, side.wiring, source, layer)[0], "parts": made[:24], "hunks": hunks, "cut": sum(map(len, hunks)) >= MAX_LINES, "ideas": [], "reaches": [], "tests": [], "findings": [],
        })  # fmt: skip

    changed = {s["file"] for s in steps}
    _find_moves(old, new, steps)
    broken = _left_behind(old, new, touched)
    for step in steps:
        path = step["file"]
        lines = set(added_lines[path])
        step["findings"] = [f["id"] for f in findings if f["file"] == path and (lines & set(range(f["line"], f["end"] + 1)) or f["rule"] == "dead-code" and f["line"] in lines)]
        nodes = [b for a, b in touched[path].values() if a is not None and b is not None]
        reach = after.graph.impact(nodes, 2) if nodes else {}
        files = defaultdict(set)
        for node, distance in reach.items():
            if distance == 1 and after.graph.files[node] != path:
                files[after.graph.files[node]].add(after.graph.label(node).split(" (")[0])
        step["reaches"] = [{"file": f, "names": sorted(n)[:4], "changed": f in changed} for f, n in sorted(files.items(), key=lambda x: (x[0] in changed, x[0])) if not in_tests(f)][:12]
        all_nodes = [b for _, b in touched[path].values() if b is not None]
        step["tests"] = after.graph.tests_reaching(all_nodes)[:6] if all_nodes else []
        step["left_behind"] = broken.get(path, [])
    steps = _reading_order(after, steps)
    for step in steps:
        source = after.sources.get(step["file"])
        if source and step["layer"] not in ("docs", "tests"):
            step["ideas"] = _ideas(source, added_lines[step["file"]], step["status"] == "added", seen)

    routes = lambda v: {(r.method, r.path): r for r in v.wiring.routes}  # noqa: E731
    tables = lambda v: {t.name: t for t in v.wiring.tables}  # noqa: E731
    now, was = routes(new), routes(old)
    news = [{"kind": "address", "name": f"{m} {p}", "what": "A new web address", "file": now[m, p].file, "line": now[m, p].line} for m, p in now if (m, p) not in was]
    news += [{"kind": "gone", "name": f"{m} {p}", "what": "A web address that no longer exists. Whoever still calls it gets an error", "file": was[m, p].file, "line": 0} for m, p in was if (m, p) not in now]
    news += [{"kind": "data", "name": n, "what": f"A new {t.kind} for data", "file": t.file, "line": t.line} for n, t in tables(new).items() if n not in tables(old)]
    news += [{"kind": "package", "name": p["name"], "what": p["what"] or "A package the project did not use before", "file": p["file"], "line": p["line"]} for p in _new_packages(old, new, changed)]
    marks = {i for s in steps for i in s["findings"]}
    for finding in findings:
        finding["new"] = finding["id"] in marks
    here = {(s["file"], p["name"]) for s in steps for p in s["parts"] if p["status"] != "removed"} | {(s["file"], c) for s in steps for c in touched[s["file"]]}
    ways = [i for i, f in enumerate(flows) if any((s["file"], s["name"]) in here for s in f["steps"])]
    ways.sort(key=lambda i: (not flows[i]["complete"], -sum((s["file"], s["name"]) in here for s in flows[i]["steps"])))
    code = [s for s in steps if s["layer"] not in ("tests", "docs", "setup")]
    return {
        "summary": _summary(steps, others, news), "steps": steps[:MAX_FILES], "more": [s["file"] for s in steps[MAX_FILES:]], "others": others[:60], "news": news[:20], "flows": ways[:6],
        "totals": {"files": len(steps) + len(others), "added": sum(s["added"] for s in steps), "removed": sum(s["removed"] for s in steps)},
        "untested": bool(code) and bool(before.sources) and not any(s["tests"] for s in code) and not any(s["layer"] == "tests" for s in steps),
        "questions": _questions(old, new, steps, flows, ways, news),
    }  # fmt: skip


def _find_moves(old: Version, new: Version, steps: List[dict]) -> None:
    gone = {p["name"].split(".")[-1]: (s, p) for s in steps for p in s["parts"] if p["status"] == "removed"}
    for step in steps:
        for part in step["parts"]:
            other = gone.get(part["name"].split(".")[-1]) if part["status"] == "added" else None
            if other and other[0] is not step:
                part["said"].insert(0, f"Moved here from `{other[0]['file']}`.")
                other[1]["said"].insert(0, f"Moved to `{step['file']}`.")
                other[1]["moved"] = True


def _left_behind(old: Version, new: Version, touched: dict) -> Dict[str, List[dict]]:
    """Places that still use something this change removed."""
    found: Dict[str, List[dict]] = defaultdict(list)
    for path, names in touched.items():
        for name, (a, b) in names.items():
            last = name.split(".")[-1]
            if a is None or b is not None or new.project.graph.by_name.get(last):
                continue
            for edge in old.project.graph.into.get(a, ()):
                user = old.project.graph.files[edge.target]
                source = new.project.sources.get(user)
                spot = re.search(rf"\b{re.escape(last)}\b", source.bare) if edge.certain and source else None
                if spot and not any(x["file"] == user and x["name"] == name for x in found[path]):
                    found[path].append({"name": name, "file": user, "line": source.line_at(spot.start())})
    return found


def _reading_order(after: Project, steps: List[dict]) -> List[dict]:
    """What others build on comes first, so nothing is used before it was explained."""
    group = {s["file"]: ORDER[s["layer"]] if ORDER[s["layer"]] > 3 else 0 for s in steps}
    needs = {s["file"]: {after.graph.files[e.target] for n in [after.graph.base.get(s["file"], -1), *after.symbols_in(s["file"])] if n >= 0 for e in after.graph.out.get(n, ())} & set(group) - {s["file"]} for s in steps}
    left, done, out = sorted(steps, key=lambda s: (group[s["file"]], ORDER[s["layer"]], s["file"])), set(), []
    while left:
        ready = next((s for s in left if group[s["file"]] == group[left[0]["file"]] and not {n for n in needs[s["file"]] if group[n] == group[s["file"]]} - done), left[0])
        left.remove(ready)
        done.add(ready["file"])
        out.append(ready)
    return out


def _summary(steps: List[dict], others: List[str], news: List[dict]) -> str:
    """The change in a sentence or two, from facts alone."""
    if not steps:
        return f"Changes {len(others)} files that are not code." if others else "Nothing is different."
    parts = [p for s in steps if s["layer"] != "tests" for p in s["parts"] if not p.get("moved")]
    if not any(s["status"] != "added" for s in steps) and len(steps) == 1:
        inside = [p["name"] for p in parts]
        return f"{language_name(steps[0]['file'])} code with {_listed(inside, 3)}." if inside else f"{language_name(steps[0]['file'])} code, {steps[0]['added']} lines."
    counts = [(sum(p["status"] == status for p in parts), word) for status, word in (("added", "new"), ("changed", "changed"), ("removed", "removed"))]
    say = [f"{n} {word}" for n, word in counts if n]
    size = f"{len(steps)} {'file' if len(steps) == 1 else 'files'}"
    one = counts[0][0] + counts[1][0] + counts[2][0] == 1
    text = f"{', '.join(say)} {'function or class' if one else 'functions and classes'}, in {size}" if say else "Edits " + _listed([posixpath.basename(s["file"]) for s in steps], 3)
    fresh = [f"`{n['name']}`" for n in news if n["kind"] in ("address", "data")]
    return text[0].upper() + text[1:] + "." + (f" New for the outside: {', '.join(fresh[:3])}." if fresh else "")


# ---- did it land? ------------------------------------------------------------------------------


def _mixed(right: str, wrong: List[str], seed: str) -> List[str]:
    """The answers in an order that is always the same and gives nothing away."""
    options = [right, *list(dict.fromkeys(w for w in wrong if w and w != right))[:2]]
    return sorted(options, key=lambda o: hashlib.sha1(f"{seed}{o}".encode()).hexdigest())


def _questions(old: Version, new: Version, steps: List[dict], flows: List[dict], ways: List[int], news: List[dict]) -> List[dict]:
    """Questions whose answers are facts of the code, so they are right without a model."""
    graph, found = new.project.graph, []
    names = [graph.label(n).split(" (")[0] for n, s in enumerate(graph.symbols) if s and s.kind in ("function", "method") and not in_tests(graph.files[n])]
    here = [p["name"] for s in steps for p in s["parts"]]
    pool = [n for n in [*here, *names] if n]

    def ask(question: str, right: str, wrong: List[str], why: str, file: str, line: int) -> None:
        options = _mixed(right, wrong, question)
        if len(options) == 3:
            found.append({"question": question, "options": options, "right": options.index(right), "why": why, "file": file, "line": line})

    parts = [(s, p) for s in steps if s["layer"] not in ("tests", "docs", "setup") for p in s["parts"] if p["status"] != "removed"]
    for step, part in parts:
        if part["users"] and len(found) < 1:
            node = _names(new.project, step["file"]).get(part["name"])
            users = {graph.label(e.target).split(" (")[0] for e in graph.into.get(node, ())} | set(part["users"])  # tests too: they are no wrong answer
            wrong = [n for n in pool if n not in users and n != part["name"] and n.split(".")[-1] not in {u.split(".")[-1] for u in users}]
            ask(f"Who calls `{part['name']}`?", part["users"][0], wrong, f"`{part['users'][0]}` does. If `{part['name']}` behaves differently, that is where it shows first.", step["file"], part["line"])
    for index in ways:
        flow = flows[index]
        route = next((s for s in flow["steps"] if s["kind"] == "route"), None)
        if flow["steps"][0]["kind"] == "click" and route:
            wrong = [s["name"] for s in flow["steps"] if s["kind"] == "function"] + pool
            ask(f"Someone clicks “{flow['title']}”. Which function on the server answers?", route["name"], [w for w in wrong if w != route["name"]], f"The click ends in a request, and `{route['name']}` is the function behind that address.", route["file"], route["line"])
            break
    for step, part in parts:
        fails = next((x for x in part["said"] if x.startswith("Can now stop with")), None)
        if fails:
            ask(f"What is new for everyone who calls `{part['name']}`?", "It can now stop with an error they have to expect", ["Nothing, only its inside changed", "It has to be called twice"], fails, step["file"], part["line"])
            break
    for step in steps:
        outside = [r for r in step["reaches"] if not r["changed"]]
        changed = next((p for p in step["parts"] if p["status"] == "changed"), None)
        if outside and changed and len(found) < 4:
            used = {r["file"] for r in step["reaches"]}
            wrong = [p for p in new.project.graph.facts if p not in used and p != step["file"] and not in_tests(p) and not p.startswith(".") and language_name(p) == language_name(outside[0]["file"])]
            ask(f"This change edits `{posixpath.basename(step['file'])}`. Which file was not edited, but should be checked too?", outside[0]["file"], wrong, f"It uses {_listed(outside[0]['names'])} from the edited file.", outside[0]["file"], 1)
            break
    package = next((n for n in news if n["kind"] == "package" and knowledge.describe(n["name"])), None)
    if package and len(found) < 4:
        wrong = [p.what for name, p in knowledge.PACKAGES.items() if p.what != package["what"]][7:200:61]
        ask(f"What is the new package `{package['name']}` for?", package["what"], wrong, f"It is imported in `{package['file']}`.", package["file"], package["line"])
    return found[:4]


# ---- a diff without its repository -----------------------------------------------------------------


def from_diff(text: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """(files before, files after) as far as a pasted diff shows them. Lines it leaves out stay empty, so numbers are right."""
    before: Dict[str, List[str]] = {}
    after: Dict[str, List[str]] = {}
    old, new, at, to, left, right = "", "", 0, 0, 0, 0  # left, right: lines the current piece still owes to each side

    def clean(name: str) -> str:
        name = re.sub(r"^(a|b)/", "", name.split("\t")[0].strip().strip('"'))
        parts = [p for p in name.split("/") if p not in ("", ".", "..")]
        return "/".join(parts)[:300] if name != "/dev/null" else ""

    rows = text.replace("\r\n", "\n").split("\n")
    for number, line in enumerate(rows):
        header = re.match(r"@@+ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if header:
            at, to = int(header[1]), int(header[3])
            left, right = int(header[2] or 1), int(header[4] or 1)
            old, new = (old, new) if old or new else ("snippet.txt", "snippet.txt")
        # Models often count wrong, so a line that looks like content is content, whatever the header promised.
        elif at and (line[:1] in ("+", "-", " ", "\\") or not line and (left > 0 or right > 0)) and not _starts_file(rows, number):
            if line[:1] == "\\":
                continue
            if line[:1] != "+":
                _put(before.setdefault(old or new, []), at, line[1:])
                at, left = at + 1, left - 1
            if line[:1] != "-":
                _put(after.setdefault(new or old, []), to, line[1:])
                to, right = to + 1, right - 1
        elif line.startswith("diff --git "):
            at = 0
            names = re.match(r"diff --git \"?a/(.+?)\"? \"?b/(.+?)\"?$", line)
            old, new = (clean(names[1]), clean(names[2])) if names else ("", "")
        elif line.startswith("--- "):
            old, at = clean(line[4:]), 0
        elif line.startswith("+++ "):
            new = clean(line[4:])
    # A file that is new or gone has only one side.
    join = lambda files: {p: "\n".join(x) + "\n" for p, x in files.items() if p and any(line.strip() for line in x)}  # noqa: E731
    return join(before), join(after)


def _starts_file(rows: List[str], number: int) -> bool:
    return rows[number].startswith("--- ") and number + 1 < len(rows) and rows[number + 1].startswith("+++ ")


def _put(lines: List[str], number: int, text: str) -> None:
    while len(lines) < number:
        lines.append("")
    lines[number - 1] = text


def looks_like_diff(text: str) -> bool:
    return bool(re.search(r"(?m)^@@+ -\d+(,\d+)? \+\d+(,\d+)? @@", text))

