"""What goes wrong in a machine that moves, once it is known which pins are its wheels and its eyes."""

import re
from collections import defaultdict
from typing import Iterator, List, Set

from app.hardware.boards import VOLTS
from app.hardware.code import NUMBER, Code, Part, match_end, unwrap
from app.hardware.machine import Machine, words
from app.hardware.rules import Found

_ASSIGNED = re.compile(r"(?:^|[;{})]|\belse\b)\s*(?:(?:static|const|volatile|unsigned|signed)\s+)*(?:(?:int|long|float|double|byte|word|short|auto|u?int\d+_t)\s+)*([A-Za-z_]\w*)\s*=(?!=)\s*([^;]{1,400})(?=;)")


def other_way(machine: Machine) -> Iterator[Found]:
    for move in machine.moves.values():
        if move["odd"]:
            yield Found("turn-other-way", move["file"], move["line"], f"`{move['name']}()`: {move['odd']}", f"{move['name']} {move['text']}", level="likely")


def _echoes(machine: Machine) -> List:
    """The calls that give 0 when no echo comes back."""
    named = {s["name"] for s in machine.sonars if s["name"] and machine.program.made.get(s["name"]) == "NewPing"}
    return [(c, x) for c in machine.program.own if not c.python for x in c.calls if x.name in ("pulseIn", "pulseInLong") and not x.owner or x.owner in named and x.name in ("ping", "ping_cm", "ping_in", "ping_median")]


def _handles_zero(name: str, before: str, test: str = "", handled=frozenset()) -> bool:
    value = rf"\b{re.escape(name)}\b"
    zero = rf"(?:!\s*{value}|{value}\s*(?:[!=]=|>|<=)\s*(?:0|NO_ECHO)\b|(?:0|NO_ECHO)\s*[!=]=\s*{value})"
    if re.search(zero, test) or re.search(rf"(?:^|&&)\s*{value}\s*(?:&&|$)", test):
        return True
    # A new reading needs its own check, unless it is itself a retry on zero.
    guard = rf"\b(?:if|while)\s*\(\s*{zero}\s*\)"
    last = next((m for m in reversed(list(_ASSIGNED.finditer(before))) if m[1] == name), None)
    if last:
        if re.search(r"\bconstrain\s*\(", last[2]) or handled.intersection(re.findall(r"\b(\w+)\s*\(", last[2])):
            return True
        if re.search(guard + r"\s*\{?\s*$", before[:last.start(1)]):
            return True
        before = before[last.end():]
    return bool(re.search(guard, before))


def _positive_bound(machine, code, part, test, near):
    start = test.rfind("||", 0, near.start())
    group = test[start + 2 if start >= 0 else 0:].split("||", 1)[0]
    if "&&" not in group:
        return False
    value = re.escape("".join(test[near.start():near.start(1)].split()))
    for term in group.split("&&"):
        bound = re.fullmatch(rf"{value}>=?([\w.]+)|([\w.]+)<{value}", "".join(unwrap(term).split()))
        if bound and (_number(machine, bound[1] or bound[2], part, code) or 0) > 0:
            return True
    return False


def _else_drives(machine: Machine, code: Code, at: int) -> bool:
    pos = len(code.source.text[:at].encode())
    node = code.source.root.descendant_for_byte_range(pos, pos).parent
    branch = node.child_by_field_name("alternative") if node else None
    if not branch:
        return False
    pins = {p for motor in machine.motors for p in motor.pins.values()}
    writes = {(u.file, u.call.at) for u in machine.program.uses if u.pin in pins and u.role in ("write", "pwm") and u.call and unwrap(u.call.args[-1]) not in ("LOW", "0", "false")}
    helpers = {part.name for c, call in machine.program.calls if (c.path, call.at) in writes and (part := c.inside(call.at))}
    return any(branch.start_byte <= len(code.source.text[:call.at].encode()) < branch.end_byte and
               ((code.path, call.at) in writes or call.name in helpers) for call in code.calls if call.at > at)


def echo_zero(machine: Machine) -> Iterator[Found]:
    """Follow echo readings through assignments and helpers into distance comparisons."""
    program = machine.program
    own = [c for c in program.own if not c.python]
    calls = _echoes(machine)
    if not calls:
        return
    measured: Set[str] = set()  # functions whose result is the distance
    names: Set[str] = set()  # variables that hold it
    sources = r"\bpulseIn(?:Long)?\s*\(|" + "|".join(rf"\b{re.escape(x.owner)}\s*\.\s*{x.name}\s*\(" for _, x in calls if x.owner) if any(x.owner for _, x in calls) else r"\bpulseIn(?:Long)?\s*\("
    converted = re.compile(r"(?:/\s*58(?:\.\d+)?\b|\*\s*0?\.034\d*\s*[fF]?\s*/\s*2\b|\*\s*0?\.017\d*\b)")
    cm = set()

    def centimetres(expr):
        return converted.search(expr) or cm.intersection(re.findall(r"\w+", expr))

    for _ in range(4):
        before = len(measured) + len(names) + len(cm)
        holds = re.compile("|".join([sources, *(rf"\b{n}\s*\(" for n in measured), *(rf"\b{n}\b(?!\s*\()" for n in names)]))
        for code in own:
            for m in _ASSIGNED.finditer(code.bare):
                if holds.search(m[2]) and not re.search(r"[?]", m[2]):
                    names.add(m[1])
                    if centimetres(m[2]):
                        cm.add(m[1])
            for part in code.parts:
                for expr in re.findall(r"\breturn\s+([^;]+);", code.bare[part.at : part.until]):
                    if holds.search(expr):
                        measured.add(part.name)
                        if centimetres(expr):
                            cm.add(part.name)
        if len(measured) + len(names) + len(cm) == before:
            break
    subject = "|".join([sources, *(rf"\b{n}\s*\([^()]*\)" for n in measured), *(rf"\b{n}\b(?!\s*\()" for n in names)])
    timeout = None
    if len(calls) == 1:
        source, pulse = calls[0]
        if not pulse.owner and len(pulse.args) == 3:
            timeout = program.scope.resolve(pulse.args[2], source.inside(pulse.at), source)[0]
    handled = set()
    for code in own:
        for part in code.parts:
            if part.name not in measured:
                continue
            body = code.bare[part.at : part.until]
            for result in re.finditer(r"\breturn\s+([^;]+);", body):
                expr = result[1]
                if re.search(r"\bconstrain\s*\(", expr) or any(_handles_zero(n, body[:result.start()]) for n in names.intersection(re.findall(r"\w+", expr))):
                    handled.add(part.name)

    def variable(name, code, part):
        if part and program.scope.local(name, part, code):
            return name, code.path, part.at
        return name

    readings = defaultdict(list)
    if handled:
        # The reading at the end of loop can be the first one tested next time.
        for code in own:
            for m in _ASSIGNED.finditer(code.bare):
                if m[1] not in names:
                    continue
                expr = unwrap(m[2])
                if NUMBER.match(expr) or re.fullmatch(r"\d*\.\d+[fF]?", expr):
                    continue
                key = variable(m[1], code, code.inside(m.start(1)))
                call = re.fullmatch(r"(\w+)\s*\([^()]*\)", expr)
                readings[key].append(bool(call and call[1] in handled))
    safe = {key for key, checks in readings.items() if all(checks)}

    findings = {}
    for code in own:
        for m in re.finditer(r"\b(?:if|while)\s*\(", code.bare):
            end = match_end(code.bare, m.end() - 1)
            test = code.bare[m.end() : end] if end > 0 else ""
            near = next((x for x in re.finditer(rf"(?:{subject})\s*([<>]=?)\s*([\w.]+(?:\s*[-+*]\s*\w+)?)", test) if x[2] != "0"), None)
            if not near:
                continue
            part = code.inside(m.start())
            limit = _number(machine, near[2], part, code)
            if limit is None or limit <= 0:
                continue
            line = code.line(m.start())
            what = unwrap(re.match(r"\s*[\w.]+", near[0])[0]).strip()
            if what in cm and isinstance(timeout, (int, float)) and timeout < 58 * limit:
                yield Found("echo-timeout", code.path, line, f"At {limit:g} cm the echo needs about {58 * limit:g} µs. The wait is {timeout:g} µs.", what, level="likely")
            if not machine.motors or limit <= 3:
                continue
            before = code.bare[part.at : m.start()] if part else ""
            if what in handled or (safe and variable(what, code, part) in safe) or _handles_zero(what, before, test, handled):
                continue
            if _positive_bound(machine, code, part, test, near):
                continue
            if near[1].startswith(">") and not _else_drives(machine, code, m.start()):
                continue
            if what in findings:
                first = findings[what]
                findings[what] = first._replace(also=(*first.also, f"{code.path}:{line}"))
            else:
                findings[what] = Found("echo-zero", code.path, line, f"Check what happens when no echo comes back before comparing `{what}` with {limit:g}.", f"{what} {near[1]} {limit:g}", level="likely")
    yield from findings.values()


def _number(machine: Machine, text: str, part: Part, code: Code):
    value, _ = machine.program.scope.resolve(text, part, code)
    if value is None:  # a limit that is changed while running still starts with a number
        known = machine.program.scope.known.get(text.strip(), ())
        value = machine.program.scope.resolve(known[0].value)[0] if len(known) == 1 else None
    return value if isinstance(value, (int, float)) else None


def wiring(machine: Machine) -> Iterator[Found]:
    program = machine.program
    text = "\n".join([machine.about, *(c.source.text for c in program.own)])
    divider = r"(?i)level[ _-]*(?:shift|convert)|voltage divider|echo[^\n]{0,50}divider|divider[^\n]{0,50}echo|HC[- ]?SR04P"
    if program.chip and VOLTS.get(program.chip, 3.3) == 3.3 and not re.search(divider, text):
        for sensor in machine.sonars:
            pin = sensor["pins"].get("echo")
            if pin is not None:
                yield Found("echo-voltage", sensor["file"], sensor["line"], f"Check the echo wire on pin {pin}. Is it connected to a 5 V HC-SR04?", str(pin), "opinion")

    driver = r"(?i)motor[ _-]*(driver|shield)|h[ _-]*bridge|L29[38]|TB6612|DRV88|MOSFET|transistor|BTS7960|ULN2003|AFMotor"
    if not re.search(driver, text):
        driven = {p for m in machine.motors if m.how != "speed" for p in m.pins.values()}
        driven.update(u.pin for u in program.uses if u.detail == "servo motor")
        for code, call in program.calls:
            if call.name == "attach" and call.args and program.made.get(call.owner) == "ESC":
                driven.update(pin for pin, _ in program._pins(call.args[0], code, call.at))
        controls = {"enable", "en", "ena", "enb", "direction", "dir", "in1", "in2", "bridge", "servo", "esc"}
        groups = defaultdict(set)
        for u in program.uses:
            if u.pin is None or u.role not in ("write", "pwm"):
                continue
            for name in u.names:
                parts = words(name)
                if parts & controls:
                    driven.add(u.pin)
                if "motor" in parts:
                    stem = re.sub(r"(?i)_?(?:[12]|pwm|enable|en|dir|direction|in[12]|forward|backward)$", "", name)
                    groups[stem.lower()].add(u.pin)
        for pins in groups.values():
            if len(pins) > 1:
                driven.update(pins)
        for u in program.uses:
            if u.pin is None or u.pin in driven or u.role not in ("write", "pwm") or not u.call or u.call.name not in ("analogWrite", "digitalWrite", "ledcWrite"):
                continue
            if any("motor" in words(n) for n in u.names):
                yield Found("motor-driver", u.file, u.line, f"Pin {u.pin} looks like a motor output. Check what is between the pin and the motor.", str(u.pin), "opinion")
                driven.add(u.pin)

    if re.search(r"(?i)TCA954|PCA954|multiplexer|tcaselect|mux|setAddress\s*\(", text):
        return
    devices = {}
    for code, call in program.calls:
        if not call.args or code.where(call.line):
            continue
        if call.owner and call.name == "begin" and not re.fullmatch(r"Wire\d*|Serial\w*|SPI", call.owner):
            device = call.owner
            if not re.search(r"Wire|I2C|VL53|Adafruit", text):
                continue
        elif program._type_before(code, call) in ("LiquidCrystal_I2C", "Adafruit_PWMServoDriver"):
            device = call.name
        else:
            continue
        bus = next((x.strip("& *") for x in call.args if re.fullmatch(r"&\s*\w+|Wire\d*", x)), "Wire")
        address = program.scope.resolve(call.args[0], code.inside(call.at), code)[0]
        if isinstance(address, int) and 3 <= address <= 0x77:
            other = devices.setdefault((bus, address), device)
            if device != other:
                yield Found("i2c-address", code.path, call.line, f"`{other}` and `{device}` both use 0x{address:02X} on `{bus}`.", f"{bus} {address}", "opinion")


def check(machine: Machine) -> List[Found]:
    return [*other_way(machine), *echo_zero(machine), *wiring(machine)]
