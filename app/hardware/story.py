"""What one round of the loop does, in order and in plain words: what is measured, what is decided, and what moves.

Follows the syntax tree of `loop` and of the functions it calls. Lines that touch nothing real, such as sums, are left out.
"""

import re
from typing import Dict, List, Optional, Set, Tuple

from app.hardware.code import Code, Part
from app.hardware.machine import Machine

MOST, DEEP = 60, 5
_SAYS = {">": "is more than", "<": "is less than", ">=": "is at least", "<=": "is at most", "==": "is", "!=": "is not"}
_WAITS = {"delay": 1.0, "delayMicroseconds": 0.001, "vTaskDelay": 1.0}
_LISTEN = re.compile(r"^(read|parseInt|parseFloat|readString\w*)$")
_PINGS = {"ping", "ping_cm", "ping_in", "ping_median", "read", "Ranging", "distanceRead", "dist", "measureDistanceCm"}


def spaced(name: str) -> str:
    """`compareDistance` as people say it."""
    return re.sub(r"[_\s]+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)).strip().lower()


class Story:
    def __init__(self, machine: Machine):
        self.m, self.program, self.count = machine, machine.program, 0
        self.functions: Dict[str, Tuple[Code, Part, object]] = {}
        for code in self.program.own:
            if not code.python:
                for f in code.source.functions:
                    part = next((p for p in code.parts if p.start == f.start and p.name == f.name.split("::")[-1].strip("*&")), None)
                    if part:
                        self.functions.setdefault(part.name, (code, part, f.body))
        self.sonars = {s["name"] for s in machine.sonars if s["name"]}
        self.servos = {s["name"] for s in machine.servos}
        self._touches: Dict[str, bool] = {}
        self._measures: Dict[str, bool] = {}

    def tell(self) -> List[dict]:
        found = self.functions.get("loop")
        return self._block(found[2], found[0], found[1], ("loop",)) if found else []

    # ---- what a function has to do with the real world ------------------------------------------------------

    def _calls(self, name: str) -> List:
        code, part, _ = self.functions[name]
        return [c for c in code.calls if part.at <= c.at < part.until]

    def measures(self, name: str) -> bool:
        """Its result is a distance."""
        if name not in self._measures:
            self._measures[name] = False
            if name in self.functions and name not in self.m.moves:
                code, part, _ = self.functions[name]
                body = code.bare[part.at : part.until]
                self._measures[name] = bool(re.search(r"\breturn\s+[^;\s]", body)) and any(c.name in ("pulseIn", "pulseInLong") or c.owner in self.sonars and c.name in _PINGS or not c.owner and c.name != name and self.measures(c.name) for c in self._calls(name))
        return self._measures[name]

    def touches(self, name: str) -> bool:
        if name not in self._touches:
            self._touches[name] = False
            self._touches[name] = name in self.functions and any(self._real(c) for c in self._calls(name))
        return self._touches[name]

    def _real(self, c) -> bool:
        return (c.name in ("digitalWrite", "analogWrite", "digitalRead", "analogRead", "pulseIn", "tone", "noTone", *_WAITS) or c.owner in self.sonars | self.servos | set(self.m.shields)
                or c.owner.startswith("Serial") and bool(_LISTEN.match(c.name)) or not c.owner and self.touches(c.name))  # fmt: skip

    # ---- statements ---------------------------------------------------------------------------------------------

    def _block(self, node, code: Code, part: Part, way: Tuple[str, ...]) -> List[dict]:
        out: List[dict] = []
        for child in node.named_children if node.type in ("compound_statement", "case_statement") else [node]:
            if self.count > MOST:
                break
            for step in self._statement(child, code, part, way):
                last = out[-1] if out else None
                if last and step["kind"] == last["kind"] and step["kind"] in ("say", "wait") and step["text"] == last["text"]:
                    continue
                self.count += 1
                out.append(step)
        return self._joined(out)

    def _joined(self, steps: List[dict]) -> List[dict]:
        """Several pins that are switched one after the other are one movement."""
        out: List[dict] = []
        for step in steps:
            if step["kind"] == "pins" and out and out[-1]["kind"] == "pins":
                out[-1]["levels"].update(step["levels"])
                continue
            if step["kind"] == "sense" and out and out[-1]["kind"] == "sense" and all(x["text"].startswith("reads ") for x in (step, out[-1])):
                out[-1]["text"] += f", {step['text'][6:]}"
                continue
            out.append(step)
        for step in out:
            if step["kind"] == "pins":
                step.update(self._pins(step.pop("levels")))
        return [s for s in out if s.get("text")]

    def _pins(self, levels: Dict) -> dict:
        from app.hardware.machine import LEFT, RIGHT, tell

        wheels = {}
        for side in (LEFT, RIGHT):
            ways = {w for m in self.m.motors if m.side == side and (w := m.way({k: v for k, v in levels.items() if v is not None})) is not None}
            if len(ways) == 1:
                wheels[side] = ways.pop()
        if len(wheels) == 2:
            return {"kind": "move", "text": tell(wheels)}
        motor = {p for m in self.m.motors for p in m.pins.values()}
        said = [f"{'switches on' if v else 'switches off' if v == 0 else 'sets'} {self.m.names.get(p) or f'pin {p}'}" for p, v in levels.items() if p not in motor]
        if not said and levels:
            return {"kind": "move", "text": "sets the motors"}
        return {"kind": "act", "text": ", ".join(said[:3]) + (f" and {len(said) - 3} more" if len(said) > 3 else "")}

    def _statement(self, node, code: Code, part: Part, way: Tuple[str, ...]) -> List[dict]:
        kind, line = node.type, node.start_point[0] + 1
        place = {"file": code.path, "line": line}
        if kind == "compound_statement":
            return self._block(node, code, part, way)
        if kind == "if_statement":
            options = []
            while node is not None and node.type == "if_statement" and len(options) < 14:
                condition, yes = node.child_by_field_name("condition"), node.child_by_field_name("consequence")
                options.append({"when": self.condition(code.source.of(condition), code, part), "line": node.start_point[0] + 1, "do": self._block(yes, code, part, way) if yes else [], "ask": self._expression(condition, code, part, way)})
                other = node.child_by_field_name("alternative")
                node = next((c for c in other.named_children if "comment" not in c.type), None) if other else None
            if node is not None and node.type != "if_statement":
                options.append({"when": "", "line": node.start_point[0] + 1, "do": self._block(node, code, part, way), "ask": []})
            asked = [s for o in options for s in o.pop("ask")]
            return [*asked, {"kind": "choice", "text": "decides", "options": options, **place}] if any(o["do"] for o in options) else asked
        if kind == "switch_statement":
            value = code.source.of(node.child_by_field_name("condition")).strip("() ")
            options, waiting = [], []
            for case in node.child_by_field_name("body").named_children:
                if case.type != "case_statement":
                    continue
                given = case.child_by_field_name("value")
                waiting.append(self.value(code.source.of(given), code, part) if given else "")
                inside = [c for c in case.named_children if c != given and c.type != "break_statement"]
                do = self._joined([s for c in inside for s in self._statement(c, code, part, way)])
                if inside or not options:
                    names = " or ".join(w for w in waiting if w)
                    options.append({"when": f"{value} is {names}" if names else "", "line": case.start_point[0] + 1, "do": do})
                    waiting = []
            return [{"kind": "choice", "text": "decides", "options": options[:14], **place}] if any(o["do"] for o in options) else []
        if kind in ("while_statement", "for_statement", "do_statement", "for_range_loop"):
            body, condition = node.child_by_field_name("body"), node.child_by_field_name("condition")
            inside = self._block(body, code, part, way) if body else []
            asked = self._expression(condition, code, part, way) if condition else []
            if not inside:
                return asked
            text = self.condition(code.source.of(condition), code, part) if condition else ""
            return [{"kind": "repeat", "text": f"again and again while {text}" if kind != "for_statement" else "several times", "do": inside, **place}]
        if kind in ("expression_statement", "declaration", "return_statement"):
            return self._expression(node, code, part, way)
        return []

    def _expression(self, node, code: Code, part: Part, way: Tuple[str, ...]) -> List[dict]:
        """The calls in a statement, inner ones first."""
        if node is None:
            return []
        start, end = (len(code.source.raw[:x].decode("utf-8", "replace")) for x in (node.start_byte, node.end_byte))
        out: List[dict] = []
        text = code.bare[start:end]
        target = re.match(r"\s*(?:[\w:<>]+[\s*&]+)*?([A-Za-z_]\w*(?:\[[^\]]*\])?)\s*(?:[-+*/]?=)(?!=)", text)
        for c in sorted((c for c in code.calls if start <= c.at < end), key=lambda c: c.end):
            step = self._call(c, code, part, way, target[1] if target else "")
            if step:
                out.append({"file": code.path, "line": c.line, **step})
        return out

    def _call(self, c, code: Code, part: Part, way: Tuple[str, ...], target: str) -> Optional[dict]:
        name, owner, into = c.name, c.owner, f" ({target})" if target else ""
        if name in _WAITS and not owner and c.args:
            value, _ = self.program.scope.resolve(c.args[0], part, code)
            ms = value * _WAITS[name] if isinstance(value, (int, float)) else None
            return None if ms is not None and ms < 1 else {"kind": "wait", "text": f"waits {c.args[0].strip()} ms" if ms is None else f"waits {ms / 1000:g} s" if ms >= 1000 else f"waits {ms:g} ms"}
        if name in ("digitalWrite", "analogWrite") and not owner and len(c.args) > 1:
            pin = self.program._pins(c.args[0], code, c.at)
            found = [p for p, _ in pin if p is not None]
            if any(p in s["pins"].values() for p in found for s in self.m.sonars):
                return None
            from app.hardware.machine import _level

            level = _level(c, "pwm" if name == "analogWrite" else "write")
            return {"kind": "pins", "text": "x", "levels": {p: level for p in found}} if found else {"kind": "act", "text": f"switches {c.args[0].strip()}"}
        if name in ("digitalRead", "analogRead") and not owner and c.args:
            return {"kind": "sense", "text": f"reads {c.args[0].strip()}{into if target.lower() not in c.args[0].lower() else ''}"}
        if owner in self.m.shields:
            if name == "run" and c.args:
                level = {"FORWARD": 1, "BACKWARD": -1, "RELEASE": 0, "BRAKE": 0}.get(c.args[0].strip())
                return {"kind": "pins", "text": "x", "levels": {owner: level}}
            return None
        if owner in self.servos and name in ("write", "writeMicroseconds") and c.args:
            to = self.value(c.args[0], code, part)
            return {"kind": "act", "text": f"turns {owner} to {to}{('°' if name == 'write' else ' µs') if re.fullmatch(r'-?[0-9.]+', to) else ''}"}
        if name in ("pulseIn", "pulseInLong") or owner in self.sonars and name in _PINGS:
            return {"kind": "sense", "text": f"measures the distance{into}"}
        if name == "tone":
            return {"kind": "act", "text": "makes a sound"}
        if name == "noTone":
            return {"kind": "act", "text": "is silent"}
        if _LISTEN.match(name) and (owner.startswith("Serial") or re.search(r"(?i)serial|bt|blue|ble", owner)):
            return {"kind": "sense", "text": f"receives a command{into}"}
        if name in ("print", "println", "printf") and owner:
            return {"kind": "say", "text": "reports to the computer" if owner.startswith("Serial") else f"writes to {owner}"}
        if owner or name not in self.functions:
            return None
        if name in self.m.moves:
            move = self.m.moves[name]
            return {"kind": "move", "text": self._given(c, move, code, part), "name": name, **({"odd": move["odd"]} if move["odd"] else {})}
        if self.measures(name):
            return {"kind": "sense", "text": f"measures the distance{into}", "name": name}
        if name in way or not self.touches(name):
            return None
        inner_code, inner_part, body = self.functions[name]
        inside = self._block(body, inner_code, inner_part, (*way, name)) if len(way) < DEEP else []
        return {"kind": "call", "text": spaced(name), "name": name, "do": inside}

    def _given(self, c, move: dict, code: Code, part: Part) -> str:
        """`forward(speed, speed * 0.5)` is a curve: the speeds come with the call."""
        sides = move["speeds"]
        if set(sides.values()) <= set(move["takes"]) and len(sides) == 2 and len(c.args) == len(move["takes"]):
            side = self.m.slower(*(re.sub(r"^\(\s*(int|float|byte|uint8_t)\s*\)\s*", "", c.args[move["takes"].index(sides[k])].strip()) for k in ("left", "right")), part, code)
            if side and move["left"] == move["right"] == 1:
                return f"curves {side}"
        return move["text"]

    # ---- conditions ---------------------------------------------------------------------------------------------------

    def value(self, text: str, code: Code, part: Part) -> str:
        text = " ".join(text.split())
        if re.fullmatch(r"[A-Za-z_]\w*(\s*[-+*/]\s*\w+)?", text) and text not in ("HIGH", "LOW", *self.m.names.values()):
            value, _ = self.program.scope.resolve(text, part, code)
            if isinstance(value, (int, float)):
                return f"{value:g}"
        return text

    def condition(self, text: str, code: Code, part: Part) -> str:
        text = " ".join(re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.S).split())
        while text.startswith("(") and _closes(text) == len(text) - 1:
            text = text[1:-1].strip()
        if len(text) > 160:
            return f"{text[:157]}..."
        pieces = re.split(r"\s*(&&|\|\|)\s*", text)
        if any(p.count("(") != p.count(")") for p in pieces[::2]):
            return text
        return "".join({"&&": " and ", "||": " or "}.get(p) or self._simple(p, code, part) for p in pieces)

    def _simple(self, text: str, code: Code, part: Part) -> str:
        while text.startswith("(") and _closes(text) == len(text) - 1:
            text = text[1:-1].strip()
        m = re.fullmatch(r"(.+?)\s*(>=|<=|==|!=|(?<![<>])[<>](?![<>=]))\s*(.+)", text)
        if m and not re.search(r"[<>=]", m[3]):
            left = re.sub(r"\b(?:digital|analog)Read\(\s*(\w+)\s*\)", r"\1", m[1])
            if re.fullmatch(r"\w+(\w*\.)?available\(\)", left.replace(".", "")) or left.endswith(".available()"):
                return "a command has arrived" if m[2] in (">", ">=", "!=") else "nothing has arrived"
            return f"{self.value(left, code, part)} {_SAYS[m[2]]} {self.value(m[3], code, part)}"
        if text.endswith(".available()"):
            return "a command has arrived" if not text.startswith("!") else "nothing has arrived"
        return f"not {text[1:].strip()}" if text.startswith("!") else text


def _closes(text: str) -> int:
    depth = 0
    for i, char in enumerate(text):
        depth += (char == "(") - (char == ")")
        if not depth:
            return i
    return -1


def names_in(steps: List[dict]) -> Set[str]:
    return {s["name"] for s in steps if s.get("name")} | {n for s in steps for o in (s, *s.get("options", ())) for n in names_in(o.get("do", []))}
