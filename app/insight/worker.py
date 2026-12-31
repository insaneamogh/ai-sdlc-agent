"""The analysis itself, as its own process: a strange repository can make it slow, but never the server, and it can be ended."""

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List

from app import hardware
from app.codegraph.graph import FactsCache
from app.insight import map as project_map
from app.insight import change as changes
from app.insight import proof, running, standards
from app.insight.concepts import CONCEPTS
from app.insight.project import Project, in_tests
from app.insight.review import review
from app.insight.wiring import Wiring
from app.utils.logger import logger

VERSION = 2
KINDS = ["call", "inherit", "use"]


def _steady(text: str) -> None:
    print(json.dumps({"step": text}), flush=True)


def concepts(project: Project, device: bool = False) -> List[dict]:
    """The ideas a reader of this project meets, with the places where they appear."""
    found = []
    ordinary = [s for s in project.sources.values() if not in_tests(s.path) and not s.name.lower().endswith((".md", ".rst", ".txt")) or s.name == "requirements.txt"]
    for concept in CONCEPTS if device else (c for c in CONCEPTS if c.group != "Hardware"):
        places = [{"file": s.path, "line": 1} for s in (project.sources.values() if concept.id == "tests" else ordinary) if concept.files and re.search(concept.files, s.path)]
        if concept.code:
            for source in ordinary:
                m = source.seen(concept.code, texts=True) if len(places) < 40 else None
                if m and not any(p["file"] == source.path for p in places):
                    places.append({"file": source.path, "line": source.line_at(m.start())})
        if places:
            found.append({"id": concept.id, "title": concept.title, "group": concept.group, "what": concept.what, "why": concept.why, "machine": concept.machine, "places": places[:6], "count": len(places)})
    return found


_HARDWARE = {"firmware": "firmware for a small board", "ros": "a ROS project", "robot": "a robot model", "circuit": "a circuit"}


def _hardware(project: Project) -> tuple:
    """(the Hardware page or None, its findings). Most projects have no hardware, and none of them may fail because of this part."""
    try:
        return hardware.look(project)
    except Exception:  # noqa: BLE001
        logger.exception("Reading the hardware failed")
        return None, []


def _computed_are_new(findings: List[dict], old: Project, wiring: Wiring) -> None:
    """A computed finding belongs to the change unless the old code had it too."""
    boards = {(f["rule"], f["file"], f["subject"]) for f in _hardware(old)[1]} if any("subject" in f for f in findings) else set()
    was = {(w["title"], w["steps"][-1]["file"], w["function"]) for w in proof.outside_data(old, wiring)}
    for f in findings:
        if f["rule"] in ("breaks-input", "misfit-call", "lost-address", "lost-field", "fails-on-input"):
            f["new"] = True
        elif f["rule"] == "outside-data":
            place = (f["title"], f["file"])
            f["new"] = not any(w[:2] == place for w in was)
        elif "subject" in f:
            f["new"] = (f["rule"], f["file"], f["subject"]) not in boards


def index(project: Project) -> dict:
    """The code graph in a form that can be read quickly for questions about one symbol or file."""
    graph = project.graph
    symbols = []
    for node, symbol in enumerate(graph.symbols):
        if symbol:
            parent = graph.parent(node)
            symbols.append([graph.files[node], symbol.name, symbol.kind, symbol.start, symbol.end, parent if parent is not None else -1, symbol.signature, project.about(node)])
        else:
            symbols.append([graph.files[node], "", "file", 1, len(project.sources[graph.files[node]].lines), -1, "", ""])
    imports = {}
    for path, items in graph.imports.items():
        imports[path] = [[item.module, item.line, *project_map.origin(project, path, item.module, files), files[:5], [n for n in item.names if n != "*"][:12]] for item, files in items]
    return {
        "symbols": symbols, "edges": [[a, e.target, KINDS.index(e.kind), int(e.certain), e.line] for a, edges in graph.out.items() for e in edges],
        "unresolved": {k: v[:40] for k, v in graph.unresolved.items() if len(v) <= 40}, "imports": imports, "tests": [p for p in project.sources if in_tests(p)],
    }  # fmt: skip


def analyse(root: Path, paths: List[str], cache: Path = None, past: tuple = None, history: dict = None, say=lambda text: None, before: tuple = None) -> tuple:
    """(everything the pages show, the index for later questions)."""
    say("Reading the files")
    facts = FactsCache(cache) if cache else None
    project = Project(root, paths, facts)
    say(f"Following the connections between {len(project.sources)} files")
    wiring = Wiring(project)
    drawn = project_map.build(project, wiring)
    say("Reviewing the code")
    findings = review(project, wiring)
    then_project = then_wiring = checks = None
    if before:
        say("Running the old and the new version side by side")
        then_project = Project(*before, facts)
        then_wiring = Wiring(then_project)
        checks = proof.behaviour(then_project, project)
    say("Following outside data through the code")
    computed = proof.mark(project, wiring, checks) + proof.across(then_project, project, wiring, then_wiring)
    device, wrong = _hardware(project)
    findings = proof.merge(findings, computed + wrong)
    say("Working out how it runs")
    around, settings, how, held = running.containers(project), running.variables(project), running.transports(project, wiring), running.state(project, wiring)
    now = standards.numbers(project)
    slop = lambda found, lines: round(1000 * sum(f["kind"] == "slop" and not in_tests(f["file"]) for f in found) / lines, 1)  # noqa: E731
    now["slop"] = slop(findings, now["lines"])
    change = None
    if past:
        say("Comparing with the code before AI assistants")
        old = Project(*past, facts)
        if any(True for _ in old.code):
            then = standards.numbers(old)
            then["slop"] = slop(review(old, Wiring(old)), then["lines"])
            change = standards.compare(then, now)
    flows, edited, told_slices = wiring.flows(), None, {}
    if before:
        say("Comparing before and after")
        edited = changes.explain(changes.Version(then_project, then_wiring), changes.Version(project, wiring), findings, flows)
        edited["checks"] = checks
        _computed_are_new(findings, then_project, then_wiring)
        told_slices = {"slices": proof.slices(then_project, project), "whole": proof.whole_files(then_project, project)}
    for finding in findings:
        if finding.pop("subject", None) is not None:
            device["findings"].append(finding["id"])
    languages = Counter()
    for source in project.code:
        languages[project_map.language_name(source.path)] += len(source.lines)
    code = [f for f in drawn["files"] if f["layer"] not in ("docs", "tests")]
    kind = running.kind_of(project, wiring, how)
    if device and kind in ("a collection of code", "a library or program", "a command-line program"):
        kind = next(text for name, text in _HARDWARE.items() if name in device["kinds"])
    result = {
        "version": VERSION, "kind": kind, "about": _about(project), "languages": [{"name": n, "lines": k} for n, k in languages.most_common(12)],
        "totals": {"files": len(project.paths), "read": len(project.sources), "lines": sum(len(s.lines) for s in project.sources.values()), "symbols": project.graph.stats()["symbols"], "links": len(drawn["links"])},
        "map": drawn, "change": edited, "story": None, "flows": flows, "findings": findings, "concepts": concepts(project, bool(device)), "hardware": device,
        "start_here": [f["path"] for f in sorted(code, key=lambda f: (-(f["in"] + f["out"]), f["path"]))[:8]],
        "run": {"commands": running.commands(project), "ports": running.ports(project), "settings": settings, "transports": how, "state": held, "costs": running.costs(project, wiring), **around},
        "checks": [c._asdict() for c in running.checks(project, wiring, around, settings, findings, held)],
        "standards": {"habits": [h._asdict() for h in standards.habits(project)], "numbers": now, "labels": standards.LABELS, "change": change, "history": history, "examples": standards.examples(project)},
    }  # fmt: skip
    told = index(project)
    told.update(told_slices)
    if facts:
        facts.close()
    return result, told


def _about(project: Project) -> str:
    """The first plain paragraph of the README."""
    readme = next((s for p, s in sorted(project.sources.items()) if p.lower() in ("readme.md", "readme.rst", "readme")), None)
    for block in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->|<[^>]+>", " ", readme.text, flags=re.S)) if readme else ():
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[!\[[^\n]*", "", block).strip()
        if len(text) > 40 and not re.match(r"[#=|>*\-`\[+.:]|\d+\.", text):
            text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", " ".join(text.split()))
            return re.sub(r"[*_`]{1,3}", "", text)[:600]
    return ""


def _limit() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
        resource.setrlimit(resource.RLIMIT_CPU, (300, 310))


def main(job_file: str) -> None:
    _limit()
    job: Dict = json.loads(Path(job_file).read_text("utf-8"))
    past = (Path(job["past"]["root"]), job["past"]["paths"]) if job.get("past") else None
    result, told = analyse(Path(job["root"]), job["paths"], Path(job["cache"]) if job.get("cache") else None, past, job.get("history"), _steady,
                           (Path(job["before"]["root"]), job["before"]["paths"]) if job.get("before") else None)  # fmt: skip
    out = Path(job["out"])
    for name, data in (("insight.json", result), ("index.json", told)):
        # Half of a character pair can be in the source of a file, and cannot be written as UTF-8.
        (out / name).write_text(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
