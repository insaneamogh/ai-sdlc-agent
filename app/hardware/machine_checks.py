"""What goes wrong in a machine that moves, once it is known which pins are its wheels and its eyes."""

import re
from typing import Iterator, List, Set

from app.hardware.code import Code, Part, match_end, unwrap
from app.hardware.machine import Machine
from app.hardware.rules import Found

_ASSIGNED = re.compile(r"(?:^|[;{})]|\belse\b)\s*(?:(?:static|const|volatile|unsigned|signed)\s+)*(?:(?:int|long|float|double|byte|word|short|auto|u?int\d+_t)\s+)*([A-Za-z_]\w*)\s*=(?!=)\s*([^;]{1,400})(?=;)")


def other_way(machine: Machine) -> Iterator[Found]:
    for move in machine.moves.values():
        if move["odd"]:
            yield Found("turn-other-way", move["file"], move["line"], f"`{move['name']}()`: {move['odd']}", f"{move['name']} {move['text']}", level="likely")


def _echoes(machine: Machine) -> List:
    """The calls that give 0 when no echo comes back. Without a time limit, `pulseIn` sees the long pulse that an HC-SR04 sends then."""
    named = {s["name"] for s in machine.sonars if s["name"] and machine.program.made.get(s["name"]) == "NewPing"}
    return [(c, x) for c in machine.program.own if not c.python for x in c.calls if x.name in ("pulseIn", "pulseInLong") and len(x.args) > 2 or x.owner in named and x.name in ("ping", "ping_cm", "ping_in", "ping_median")]


def echo_zero(machine: Machine) -> Iterator[Found]:
    """Follows a measured time into the variables made from it, through one function that returns it, and looks for `< limit`."""
    program = machine.program
    own = [c for c in program.own if not c.python]
    calls = _echoes(machine)
    if not calls or not machine.motors:
        return
    measured: Set[str] = set()  # functions whose result is the distance
    names: Set[str] = set()  # variables that hold it
    sources = r"\bpulseIn(?:Long)?\s*\(|" + "|".join(rf"\b{re.escape(x.owner)}\s*\.\s*{x.name}\s*\(" for _, x in calls if x.owner) if any(x.owner for _, x in calls) else r"\bpulseIn(?:Long)?\s*\("
    for _ in range(4):
        before = len(measured) + len(names)
        holds = re.compile("|".join([sources, *(rf"\b{n}\s*\(" for n in measured), *(rf"\b{n}\b(?!\s*\()" for n in names)]))
        for code in own:
            for m in _ASSIGNED.finditer(code.bare):
                if holds.search(m[2]) and not re.search(r"[?]", m[2]):
                    names.add(m[1])
            for part in code.parts:
                if part.name not in measured and any(holds.search(x) for x in re.findall(r"\breturn\s+([^;]+);", code.bare[part.at : part.until])):
                    measured.add(part.name)
        if len(measured) + len(names) == before:
            break
    subject = "|".join([sources, *(rf"\b{n}\s*\([^()]*\)" for n in measured), *(rf"\b{n}\b(?!\s*\()" for n in names)])
    # Somebody thought of it: a comparison with 0 or another very small number, or a test such as `if (!duration)`.
    small = rf"(?:{subject})[^;{{}}&|<>=!]{{0,60}}(?:==|!=|>=|<=|>)\s*(?:0|1|2|3|0\.0|NO_ECHO)\b|\b(?:0|1|2|NO_ECHO)\s*(?:==|!=|<|<=)\s*(?:{subject})|!\s*(?:{subject})|(?:{subject})\s*&&|&&\s*(?:{subject})\s*[)&|]"
    if any(re.search(small, code.bare) for code in own) or any(re.search(r"\bconstrain\s*\(\s*(?:" + subject + ")", code.bare) for code in own):
        return
    for code in own:
        for m in re.finditer(r"\b(?:if|while)\s*\(", code.bare):
            end = match_end(code.bare, m.end() - 1)
            test = code.bare[m.end() : end] if end > 0 else ""
            near = re.search(rf"(?:{subject})\s*(<=?)\s*([\w.]+(?:\s*[-+*]\s*\w+)?)", test)
            if not near or re.search(rf"(?:{subject})\s*>", test):
                continue
            part = code.inside(m.start())
            limit = _number(machine, near[2], part, code)
            if limit is None or limit <= 3:
                continue
            line = code.line(m.start())
            what = unwrap(re.match(r"\s*[\w.]+", near[0])[0]).strip()
            yield Found("echo-zero", code.path, line, f"`{what}` is 0 when no echo comes back, and 0 is less than {limit:g}.", f"{what} < {limit:g}", level="likely")
            return


def _number(machine: Machine, text: str, part: Part, code: Code):
    value, _ = machine.program.scope.resolve(re.split(r"\s*[-+*]", text)[0], part, code)
    if value is None:  # a limit that is changed while running still starts with a number
        known = machine.program.scope.known.get(text.strip(), ())
        value = machine.program.scope.resolve(known[0].value)[0] if len(known) == 1 else None
    return value if isinstance(value, (int, float)) else None


def check(machine: Machine) -> List[Found]:
    return [*other_way(machine), *echo_zero(machine)]
