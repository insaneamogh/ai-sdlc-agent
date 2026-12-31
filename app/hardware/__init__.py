"""Understands hardware code: firmware, robot models, ROS projects and circuits. Everything is worked out from the files, without a model."""

import re
from typing import List, Optional, Tuple

from app.hardware import circuits, firmware, firmware_checks, machine_checks, robot_checks, robots, ros
from app.hardware.machine import Machine
from app.hardware.rules import as_findings
from app.hardware.story import Story
from app.insight.project import Project
from app.insight.source import Source

MAX_PROGRAMS, MAX_PINS = 60, 400


def look(project: Project) -> Tuple[Optional[dict], List[dict]]:
    """(what the Hardware page shows, or None when there is no hardware here; the findings)."""
    programs = firmware.programs(project)
    models, broken = robots.read(project)
    graph = ros.read(project)
    drawn = circuits.read(project)
    about = _readme(project)
    machines = {id(p): Machine(p, about) for p in programs if p.kind != "library"}
    marks = [m for p in programs for m in firmware_checks.check(p)] + [m for x in machines.values() for m in machine_checks.check(x)] + robot_checks.check(models, broken, project) + (ros.check(graph, project) if graph else [])
    messages = ros.view(graph) if graph else None
    shown = sorted((p for p in programs if p.kind != "library"), key=lambda p: (p.root.count("/"), p.root)) + [p for p in programs if p.kind == "library"]
    kinds = [k for k, there in (("firmware", programs), ("robot", models or broken), ("ros", messages), ("circuit", drawn)) if there]
    if not kinds:
        return None, []
    if len(shown) > MAX_PROGRAMS:  # those that do something with the board come first
        shown.sort(key=lambda p: not (p.interrupts or p.buses or any(u.pin is not None for u in p.uses)))
    rows, boards = [], []
    for p in shown[:MAX_PROGRAMS]:
        rows.append({
            "root": p.root, "kind": p.kind, "files": [c.path for c in p.own][:40], "chip": p.chip, "stated": p.stated, "libraries": p.libraries[:40],
            "serial": [{k: v for k, v in s.items() if k != "where"} for s in p.serial[:8]], "loop": p.loop, "monitor": p.monitor[0] if p.monitor else None,
            "machine": machines[id(p)].view() if id(p) in machines else None, "story": Story(machines[id(p)]).tell() if id(p) in machines else [], "main": next((c.path for c, _ in p.functions.get("loop", ()) if c in p.own), None), "says": _named_board(about) if not p.boards else None,
        })  # fmt: skip
        boards += [{"id": b.id, "name": b.name, "chip": b.chip, "file": b.file, "line": b.line, "stated": b.stated, "program": p.root, "sides": firmware.sheets.SIDES.get(b.chip)} for b in p.boards[:12]]
    pins = [row for p in shown[:MAX_PROGRAMS] for row in firmware.pin_table(p)]
    buses = [b for p in shown[:MAX_PROGRAMS] for b in p.buses]
    interrupts = [{"handler": i.handler, "trigger": i.trigger, "file": i.file, "line": i.line, "program": p.root} for p in shown[:MAX_PROGRAMS] for i in p.interrupts]
    view = {
        "kinds": kinds, "boards": boards, "programs": rows, "more_programs": max(0, len(shown) - MAX_PROGRAMS), "pins": pins[:MAX_PINS], "buses": buses[:80], "interrupts": interrupts[:80],
        "robots": [robots.view(r) for r in sorted(models, key=lambda r: (not r.expanded, -sum(j.moves for j in r.joints), r.file))[:60]], "unreadable": [b._asdict() for b in broken[:20]], "ros": messages, "circuits": drawn, "findings": [],
    }  # fmt: skip
    return view, as_findings(project, marks)


def _readme(project: Project) -> str:
    """The first page of the readme. It only helps to choose words, never decides what the code does."""
    found = sorted((p for p in project.sources if p.rsplit("/", 1)[-1].lower().startswith("readme")), key=lambda p: p.count("/"))
    return project.sources[found[0]].text[:20_000] if found else ""


def _named_board(text: str) -> Optional[str]:
    """The board that the readme names, if it names exactly one."""
    found = {re.sub(r"\s+", " ", m).title().replace("Esp", "ESP") for m in re.findall(r"(?i)\b(?:arduino\s+(?:uno|nano|mega|leonardo|micro|due)|esp32|esp8266|raspberry\s+pi\s+pico)\b", text)}
    return found.pop() if len(found) == 1 else None


def touches(source: Source) -> bool:
    """Is this file about hardware?"""
    return source.name.endswith((".ino", ".pde", ".urdf", ".xacro", ".sdf", ".mjcf")) or bool(firmware.FOR_BOARDS.search(source.code) or ros.USES_ROS.search(source.code))

