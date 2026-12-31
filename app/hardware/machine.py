"""What the machine is: which pins belong to one motor or sensor, and what each function makes it do.

Worked out from how the program uses its pins, and from the names people gave them. Two pins that are never on together, and
often one on and one off, are the two directions of a motor. Which wheel is the left one shows in the names, or in what a
function called `turnLeft` does. Nothing is compiled or run.
"""

import re
from collections import Counter, defaultdict
from functools import cached_property
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from app.hardware.code import Call, Code, Part, Value
from app.hardware.firmware import SERVO, Program, Use

LEFT, RIGHT = "left", "right"
_LEFT = {"left", "l", "lft", "lf", "lb", "lm", "ml", "fl", "bl", "leftmotor", "motorleft", "links", "izq", "izquierda", "izquierdo", "gauche", "esq", "esquerda", "esquerdo"}
_RIGHT = {"right", "r", "rgt", "rt", "rf", "rb", "rm", "mr", "fr", "br", "rightmotor", "motorright", "rechts", "der", "derecha", "derecho", "droite", "dir", "direita", "direito"}
_ENABLE = re.compile(r"(?i)^(en|pwm|speed|spd|vel)|(en|pwm|speed|spd)$|_(en|pwm|speed)_?|^e[ab12]$")
_MOVES = re.compile(r"(?i)motor|wheel|robot|sumo|l298|l293|tb6612|car(?![a-z])|forward|backward|moteur|电机|小车")
_NOT_A_MOTOR = {"led", "leds", "red", "green", "yellow", "blue", "rgb", "lamp", "light", "buzzer", "buzz", "bz", "beep", "speaker", "trig", "trigger", "trigpin", "echo", "relay", "pump", "servo", "horn", "laser", "lcd", "rs", "sda", "scl", "cs", "rst", "clk", "display", "segment", "latch"}
FORWARD_NAMES = re.compile(r"(?i)for?wo?a?rd|^fwd|^adelante|^avant|^vor|straight|^go$|^ahead|^frente|^run$")
BACK_NAMES = re.compile(r"(?i)back|reverse|^atras|^arriere|^tras")
TURNS = re.compile(r"(?i)left|right|gauche|droite|izquierda|derecha|esquerda|direita")

# Words in the name of a pin -> what hangs on it. The first match counts.
_NAMED: Tuple[Tuple[str, Set[str], str], ...] = (
    ("button", {"button", "btn", "switch", "sw", "key", "bouton", "start", "pushbutton"}, "Button"),
    ("led", {"led", "leds", "lamp", "light", "red", "green", "yellow", "blue", "white", "rgb"}, "Light"),
    ("buzzer", {"buzzer", "buzz", "bz", "beep", "speaker", "piezo", "horn", "audio", "buz"}, "Buzzer"),
    ("joystick", {"joy", "joystick", "vrx", "vry"}, "Joystick"),
    ("knob", {"pot", "poti", "potent", "potentiometer", "knob"}, "Knob"),
    ("light", {"ldr", "photo", "photoresistor", "lightsensor"}, "Light sensor"),
    ("soil", {"soil", "moisture", "humidity", "hygro"}, "Soil sensor"),
    ("water", {"water", "rain", "level"}, "Water sensor"),
    ("flame", {"flame", "fire"}, "Flame sensor"),
    ("gas", {"gas", "mq2", "mq135", "smoke", "mq"}, "Gas sensor"),
    ("motion", {"pir", "motion"}, "Motion sensor"),
    ("battery", {"battery", "batery", "batt", "vbat"}, "Battery voltage"),
    ("temperature", {"temp", "temperature", "lm35", "dht", "dht11", "dht22"}, "Temperature sensor"),
    ("relay", {"relay", "pump", "valve", "solenoid", "fan", "motorpump"}, "Relay or pump"),
)
_EYES = {"ir", "irs", "sensor", "sensors", "sens", "ss", "line", "track", "tracker", "s", "qtr", "ls", "rs", "cs", "lsensor", "rsensor", "center", "centre", "middle", "mid", "left", "right", "l", "r", "c", "m", "ml", "mr", "ms", "far", "most", "inner", "outer", "eye"}
_SONAR = {"NewPing", "Ultrasonic", "HCSR04", "UltraSonicDistanceSensor", "SR04"}
_LISTENS = re.compile(r"(?i)bluetooth|\bbt\b|hc-?0[56]|\bble\b|serial\w*\s*\.\s*(read|parse)")


def words(name: str) -> Set[str]:
    """`MOTOR_LEFT_PIN`, `motorLeftPin` and `LeftMotor1` as words."""
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", name))
    return set(re.findall(r"[a-z]+", split.lower())) | {w for w in re.findall(r"(?<![a-z])[a-z]+\d+", split.lower())}


def side_of(name: str) -> str:
    """left, right or nothing. A `dir` next to a speed pin means direction, not the Spanish right."""
    w = words(name)
    a, b = bool(w & _LEFT), bool(w & (_RIGHT - {"dir"}))
    return LEFT if a and not b else RIGHT if b and not a else ""


def _level(call: Call, role: str) -> Optional[int]:
    """1 for on or any speed, 0 for off, None when only the running program knows."""
    text = call.args[1].strip() if len(call.args) > 1 else ""
    if text in ("HIGH", "1", "true"):
        return 1
    if text in ("LOW", "0", "false"):
        return 0
    return 1 if role == "pwm" else None


class Situation(NamedTuple):
    """What is on and off after some lines that always run together."""

    code: Code
    part: Part
    line: int
    levels: Dict[Value, int]
    order: Tuple[Value, ...]
    speeds: Dict[Value, str]  # as written, such as `speed / 2`
    label: str  # the name of the function, or the note above the lines


class Motor:
    def __init__(self, id: str, name: str, how: str, pins: Dict[str, Value], file: str, line: int):
        self.id, self.name, self.how, self.pins, self.file, self.line = id, name, how, pins, file, line
        self.side, self.why = "", ""  # and how we know
        self.back = False  # HIGH on the direction pin means backward

    def way(self, levels: Dict[Value, int]) -> Optional[int]:
        """1 forward, -1 back, 0 stands still, None when these lines do not say."""
        if self.how in ("port", "servo"):
            return levels.get(self.id)
        a, b, speed, brake = (levels.get(self.pins.get(k, "-")) for k in ("a", "b", "speed", "brake"))
        if speed == 0 or brake:
            return 0
        if self.how == "speed":
            return speed
        if self.how == "direction":
            return None if a is None or speed is None and brake is None else 1 if bool(a) != self.back else -1
        if a is None and b is None:
            return None
        return (a or 0) - (b or 0)

    @property
    def throttle(self) -> Value:
        """What its speed is written to: a pin, or the motor itself on a motor board."""
        return self.id if self.how == "port" else self.pins.get("speed")

    def flip(self) -> None:
        self.pins["a"], self.pins["b"] = self.pins["b"], self.pins["a"]

    def view(self) -> dict:
        return {"kind": "motor", "id": self.id, "name": self.name, "side": self.side, "how": self.how, "back": self.back, "pins": self.pins, "why": self.why, "file": self.file, "line": self.line}


class Machine:
    def __init__(self, program: Program, about: str = ""):
        self.program, self.about = program, about  # about: the readme, which only helps to choose words

    # ---- what is switched together ---------------------------------------------------------------------------

    @cached_property
    def shields(self) -> Dict[str, Tuple[int, str, int]]:
        """Motors on an Adafruit motor board: name -> (socket, file, line)."""
        found = {}
        for code in self.program.own:
            for m in re.finditer(r"\bAF_DCMotor\s+(\w+)\s*(?:=\s*AF_DCMotor\s*)?\(\s*(\w+)", code.bare):
                value, _ = self.program.scope.resolve(m[2])
                if isinstance(value, int):
                    found[m[1]] = (value, code.path, code.line(m.start()))
        return found

    @cached_property
    def helpers(self) -> Dict[str, List[Tuple[int, Optional[int], str]]]:
        """Functions that get their pins as inputs, such as `spin(int a, int b)`: which input is switched, and how."""
        found: Dict[str, List[Tuple[int, Optional[int], str]]] = {}
        for code in self.program.own:
            for part in code.parts if not code.python else ():
                takes = _takes(code, part)
                for call in code.calls:
                    if part.at <= call.at < part.until and call.name in ("digitalWrite", "analogWrite") and len(call.args) > 1 and call.args[0].strip() in takes:
                        role = "pwm" if call.name == "analogWrite" else "write"
                        found.setdefault(part.name, []).append((takes.index(call.args[0].strip()), _level(call, role), role))
        # Written twice means that it depends: `if (speed > 0) ... else ...`
        return {name: [w for w in all_ if [x[0] for x in all_].count(w[0]) == 1] for name, all_ in found.items()}

    @cached_property
    def situations(self) -> List[Situation]:
        by_call = {}
        for u in self.program.uses:
            if u.call and u.role in ("write", "pwm") and u.pin is not None and u.call.name != "tone":
                by_call[(u.file, u.call.at)] = (u.pin, _level(u.call, u.role))
        found: List[Situation] = []
        for code in self.program.own:
            if code.python:
                continue
            blocks = _blocks(code.bare)
            open_: Dict[tuple, Tuple[Dict[Value, int], List[Value], Dict[Value, str], int, Part]] = {}

            def close(key: tuple) -> None:
                levels, order, speeds, line, part = open_.pop(key)
                found.append(Situation(code, part, line, levels, tuple(order), speeds, self._label(code, part, line)))  # noqa: B023

            for call in code.calls:
                part = code.inside(call.at)
                if not part:
                    continue
                key = (part.at, blocks(call.at))
                if call.name in ("delay", "return") and key in open_:
                    close(key)
                    continue
                if call.owner in self.shields and call.name == "setSpeed" and call.args:
                    open_.setdefault(key, ({}, [], {}, call.line, part))[2][call.owner] = call.args[0].strip()
                    continue
                if call.name in self.helpers and not call.owner:
                    told = [(p, level) for at, level, _ in self.helpers[call.name] if level is not None and at < len(call.args) and (p := self.program._pin(self.program.scope.resolve(call.args[at], part, code)[0])) is not None]
                elif call.owner in self.shields and call.name == "run" and call.args:
                    pin, level = call.owner, {"FORWARD": 1, "BACKWARD": -1, "RELEASE": 0, "BRAKE": 0}.get(call.args[0].strip())
                    told = [(pin, level)]
                else:
                    told = [by_call.get((code.path, call.at), (None, None))]
                for pin, level in told:
                    if pin is None or level is None:
                        continue
                    if key in open_ and pin in open_[key][0] and open_[key][0][pin] != level and pin not in self._speeds:
                        close(key)
                    levels, order, speeds, *_ = open_.setdefault(key, ({}, [], {}, call.line, part))
                    levels[pin] = level
                    order.append(pin)
                    if call.name == "analogWrite":
                        speeds[pin] = call.args[1].strip()
            for key in list(open_):
                close(key)
        return found

    def _label(self, code: Code, part: Part, line: int) -> str:
        if part.name not in ("loop", "setup"):
            return part.name
        near = [c.text for c in code.source.comments if line - 4 <= c.start <= line and len(c.text) < 60]
        return near[-1] if near else ""

    @cached_property
    def _speeds(self) -> Set[Value]:
        """Pins that only ever get a speed."""
        roles = defaultdict(set)
        for u in self.program.uses:
            if u.pin is not None and u.role in ("write", "pwm") and u.call and u.call.name != "tone":
                roles[u.pin].add(u.role)
        return {p for p, r in roles.items() if r == {"pwm"} or "pwm" in r and _ENABLE.search(self.names.get(p, ""))}

    @cached_property
    def names(self) -> Dict[Value, str]:
        found: Dict[Value, str] = {}
        for u in self.program.uses:
            if u.pin is not None and u.names:
                found.setdefault(u.pin, u.names[0])
        return found

    @cached_property
    def notes(self) -> Dict[Value, str]:
        """What people wrote beside a pin: `const int ENA = 5;  // right motor`."""
        found: Dict[Value, str] = {}
        for pin, name in self.names.items():
            constant = self.program.scope.constant(name)
            if constant and (code := next((c for c in self.program.codes if c.path == constant.file), None)):
                line = code.source.lines[constant.line - 1] if constant.line <= len(code.source.lines) else ""
                found[pin] = (re.search(r"(?://|/\*)\s*(.*)$", line) or ["", ""])[1]
        return found

    def _called(self, pin: Value) -> str:
        """left or right, from the name of a pin or from the note beside it."""
        return side_of(self.names.get(pin, "")) or side_of(self.notes.get(pin, ""))

    def _first(self, pin: Value) -> Use:
        known = next((u for u in self.program.uses if u.pin == pin), None)
        if known:
            return known
        s = next(s for s in self.situations if pin in s.order)  # only ever given to a function: `drive(2, 3)`
        return Use(pin, (), "write", "", s.code.path, s.line, (), None)

    # ---- motors ------------------------------------------------------------------------------------------------

    @cached_property
    def motors(self) -> List[Motor]:
        if self.program.kind not in ("arduino", "espidf"):
            return []
        found = [Motor(name, name, "port", {"port": port}, file, line) for name, (port, file, line) in self.shields.items()] or self._turning_servos
        if not found and (any(_MOVES.search(f"{c.path} {c.source.text}") for c in self.program.own) or _MOVES.search(self.about[:3000])):
            found = self._official() or self._bridges()
        self._sides(found)
        return found

    @cached_property
    def _turning_servos(self) -> List[Motor]:
        """Servos without a stop, used as wheels: 90 stands still. They are named after wheels, one left and one right."""
        named = [s for s in self._attached if side_of(s["name"]) and words(s["name"]) & {"motor", "wheel", "drive", "servo"}]
        if len(named) != 2 or {side_of(s["name"]) for s in named} != {LEFT, RIGHT} or not any(words(s["name"]) & {"motor", "wheel", "drive"} for s in named):
            return []
        return [Motor(s["name"], s["name"], "servo", dict(s["pins"]), s["file"], s["line"]) for s in named]

    def _official(self) -> List[Motor]:
        """The motor board of Arduino has fixed pins: direction 12 and 13, speed 3 and 11, brake 9 and 8."""
        used = {p for s in self.situations for p in s.order}
        if not {12, 13, 3, 11} <= used or not {3, 11} <= self._speeds or {12, 13} & self._speeds or any(self.names.get(p) for p in (12, 13)) and not used & {8, 9}:
            return []
        if any(BACK_NAMES.search(s.label) and (s.levels.get(8) or s.levels.get(9)) for s in self.situations):
            return []  # then 8 and 9 are a direction, not a brake: some other driver on the same pins
        use = self._first(12)
        return [Motor(f"motor{c}", f"motor {c} of the motor board", "direction", {"a": a, "speed": speed, **({"brake": brake} if brake in used else {})}, use.file, use.line) for c, a, speed, brake in (("A", 12, 3, 9), ("B", 13, 11, 8))]

    def _bridges(self) -> List[Motor]:
        pins = [p for p in dict.fromkeys(p for s in self.situations for p in s.order) if not words(self.names.get(p, "")) & _NOT_A_MOTOR and p not in ("LED_BUILTIN",)]
        together, against, near = Counter(), Counter(), Counter()
        for s in self.situations:
            here = [p for p in dict.fromkeys(s.order) if p in pins]
            for i, a in enumerate(here):
                for j in range(i + 1, len(here)):
                    b = here[j]
                    pair = frozenset((a, b))
                    if s.levels[a] and s.levels[b]:
                        together[pair] += 1
                    elif s.levels[a] != s.levels[b]:
                        against[pair] += 1
                    near[pair] += j - i == 1
        alike = lambda a, b: _alike(self.names.get(a, ""), self.names.get(b, ""))  # noqa: E731
        outputs = [u.pin for u in self.program.uses if u.role == "mode" and u.detail == "output"]
        for i, a in enumerate(pins):  # a robot that never drives backward has the pins for it all the same
            for b in [*pins[i + 1 :], *(p for p in dict.fromkeys(outputs) if p not in pins)]:
                if alike(a, b) and words(self.names[a]) & {"forward", "fwd", "f"} | words(self.names[b]) & {"forward", "fwd", "f"}:
                    against[frozenset((a, b))] += 1
        pins += [p for p in dict.fromkeys(outputs) if p not in pins and any(p in pair for pair in against)]
        rank = sorted((p for p in against if not together[p]), key=lambda p: (-(against[p] + near[p] + 3 * alike(*p)), min(map(pins.index, p))))
        plain = sum(not _ENABLE.search(self.names.get(p, "")) for p in pins)
        used: Set[Value] = set()
        pairs: List[Tuple[Value, Value]] = []
        for pair in rank:
            a, b = sorted(pair, key=pins.index)
            speeds = [(p in self._speeds or plain >= 4) and bool(_ENABLE.search(self.names.get(p, ""))) for p in (a, b)]
            if not pair & used and not any(speeds):
                pairs.append((a, b))
                used |= pair
        if any(self.names.get(p) for pair in pairs for p in pair):
            pairs = [pair for pair in pairs if any(self.names.get(p) for p in pair)]
        pairs.sort(key=lambda p: min(self._first(x).line for x in p))
        left = [p for p in pins if p not in used]
        speeds = [p for p in left if p in self._speeds or pairs and _ENABLE.search(self.names.get(p, "")) or pairs and re.search(r"(?i)\b(speed|pwm|enable)\b", self.notes.get(p, ""))]
        found = []
        if {"g", "b"} <= {w for p in pins for w in words(self.names.get(p, ""))}:  # three pins of a coloured lamp
            speeds = [p for p in speeds if not words(self.names.get(p, "")) & {"r", "g", "b"}]
        for n, (a, b) in enumerate(pairs):
            use = self._first(a)
            found.append(Motor(f"motor{n + 1}", f"{self.names.get(a, a)} and {self.names.get(b, b)}", "bridge", {"a": a, "b": b}, use.file, use.line))
        if found:
            for motor, speed in self._matched(found, speeds):
                motor.pins["speed"] = speed
            return found
        written = [u.pin for u in self.program.uses if u.role == "write" and u.pin is not None and not words(self.names.get(u.pin, "")) & (_NOT_A_MOTOR - {"rs"})]
        single = [p for p in dict.fromkeys([*left, *written]) if p not in self._speeds]
        for n, speed in enumerate(speeds):  # a direction pin and a speed pin, or a speed pin alone
            name = self.names.get(speed, "")
            partner = max(single, key=lambda p: _shared(self.names.get(p, ""), name), default=None)
            use = self._first(speed)
            if partner is not None and _shared(self.names.get(partner, ""), name) >= 3:
                single.remove(partner)
                found.append(Motor(f"motor{n + 1}", f"{self.names.get(partner, partner)} and {name}", "direction", {"a": partner, "speed": speed}, use.file, use.line))
            elif words(name) & {"motor", "wheel", "left", "right", "pwm", "ena", "enb"}:
                found.append(Motor(f"motor{n + 1}", name, "speed", {"speed": speed}, use.file, use.line))
        return found

    def _matched(self, motors: List[Motor], speeds: List[Value]) -> Iterator[Tuple[Motor, Value]]:
        """Which speed pin belongs to which two direction pins."""
        beside: Dict[Value, Motor] = {}
        for s in self.situations:  # `speed, in1, in2, speed, in3, in4` says it by the order, but only if every speed has its own neighbours
            order = list(dict.fromkeys(s.order))
            near = {p: [m for m in motors for k in ("a", "b") if m.pins[k] in order and abs(order.index(m.pins[k]) - order.index(p)) == 1] for p in speeds if p in order}
            if len(near) > 1 and all(len(set(x)) == 1 for x in near.values()) and len({x[0].id for x in near.values()}) == len(near):
                beside.update({p: x[0] for p, x in near.items()})

        def fit(motor: Motor, speed: Value) -> float:
            name, score = self.names.get(speed, ""), 0.0
            mine = [self.names.get(motor.pins[k], "") for k in ("a", "b")]
            side = self._called(speed)
            score += 6 * (bool(side) and side == (self._called(motor.pins["a"]) or self._called(motor.pins["b"])))
            letter, digits = re.search(r"(?i)(?:en|pwm|speed)_?([ab12])\b", name), re.findall(r"\d+", mine[0])
            if letter and digits:
                score += 4 * ((letter[1].lower() in "a1") == (int(digits[-1]) <= 2))
            elif letter:
                score += 4 * any(letter[1].lower() in words(m) or re.search(rf"(?i){letter[1]}\d", m) for m in mine)
            return score + 3 * (beside.get(speed) is motor) + 0.1

        free, open_ = list(speeds), list(motors)
        while free and open_:
            motor, speed = max(((m, s) for m in open_ for s in free), key=lambda x: (fit(*x), -motors.index(x[0]) - speeds.index(x[1])))
            if fit(motor, speed) <= 0:
                break
            open_.remove(motor)
            free.remove(speed)
            yield motor, speed

    def _sides(self, motors: List[Motor]) -> None:
        def named(pattern: re.Pattern, without: Optional[re.Pattern] = None) -> List[Situation]:
            return [s for s in self.situations if pattern.search(s.label) and not (without and without.search(s.label))]

        for motor in motors:  # forward is what the function called forward does
            if motor.how == "bridge":
                ways = [w for s in named(FORWARD_NAMES, TURNS) if (w := motor.way(s.levels))] or [-w for s in named(BACK_NAMES, TURNS) if (w := motor.way(s.levels))]
                if ways and sum(ways) < 0:
                    motor.flip()
            elif motor.how == "direction":  # HIGH may be either way. Ahead is what the robot does most
                ways = [w for s in named(FORWARD_NAMES, TURNS) if (w := motor.way(s.levels))] or [w for s in self.situations if (w := motor.way(s.levels))]
                if ways and sum(ways) < 0:
                    motor.back = True
        for motor in motors:
            sides = {side for p in motor.pins.values() if (side := side_of(self.names.get(p, "")))} | ({side_of(motor.name)} - {""})
            noted = {side for p in motor.pins.values() if (side := side_of(self.notes.get(p, "")))} if not sides else set()
            if len(sides or noted) == 1:
                motor.why = "by its name" if sides else "by the note beside it"
                motor.side = (sides or noted).pop()
        if len({m.side for m in motors}) == 2 and all(m.side for m in motors):
            return
        for motor in motors:  # the inner wheel of a turn is slower than the outer one
            if motor.side:
                continue
            votes = Counter()
            for s in named(TURNS):
                mine = motor.way(s.levels)
                others = [w for m in motors if m is not motor and (w := m.way(s.levels)) is not None and w != mine]
                turn = side_of(s.label)
                if mine is None or not others or not turn:
                    continue
                inner = mine < sum(others) / len(others)
                votes[turn if inner else RIGHT if turn == LEFT else LEFT] += 1
            if votes and votes.most_common(1)[0][1] > sum(votes.values()) / 2:
                motor.side, motor.why = votes.most_common(1)[0][0], "by what it does in a turn"
        if len(motors) == 2 and len({m.side for m in motors}) == 1 and motors[0].side:  # the votes contradict each other
            motors[1].side = motors[1].why = ""
        if len(motors) > 2 and not any(m.side for m in motors):  # wheels on one side always turn the same way
            same = defaultdict(list)
            for motor in motors:
                same[tuple(motor.way(s.levels) for s in self.situations)].append(motor)
            if len(same) == 2:
                for side, group in zip((LEFT, RIGHT), same.values()):
                    for motor in group:
                        motor.side, motor.why = side, "assumed: the first ones named"
        known = {m.side for m in motors if m.side}
        rest = [m for m in motors if not m.side]
        if len(motors) == 2 and rest:
            for motor in rest:
                motor.side = (RIGHT if known == {LEFT} else LEFT if known == {RIGHT} else LEFT if motor is motors[0] else RIGHT)
                motor.why = "because the other one is taken" if known else "assumed: the first one named"
                known = {motor.side} if not known else known

    # ---- what a function does with the wheels ----------------------------------------------------------------------

    def wheels(self, s: Situation) -> Dict[str, int]:
        """left and right: 1 forward, 0 still, -1 back."""
        out = {}
        for side in (LEFT, RIGHT):
            ways = {w for m in self.motors if m.side == side and (w := m.way(s.levels)) is not None}
            if len(ways) == 1:
                out[side] = ways.pop()
        return out

    @cached_property
    def moves(self) -> Dict[str, dict]:
        """Functions that do one thing with the wheels, and what."""
        found = {}
        by_part = defaultdict(list)
        for s in self.situations:
            by_part[s.part.file, s.part.name, s.part.start].append(s)
        for (file, name, start), group in by_part.items():
            group = [s for s in group if len(self.wheels(s)) == 2]
            seen = [self.wheels(s) for s in group]
            if seen and name not in ("setup", "loop") and all(w == seen[0] for w in seen):
                slow = {self._slower(s) for s in group}
                text = tell(seen[0]) + (f", the {slower} wheel slower" if seen[0][LEFT] == seen[0][RIGHT] != 0 and len(slow) == 1 and (slower := slow.pop()) else "")
                found[name] = {"name": name, "file": file, "line": start, **seen[0], "text": text, "takes": _takes(group[0].code, group[0].part), "speeds": {m.side: s.speeds[m.throttle] for s in group for m in self.motors if m.side and m.throttle in s.speeds}, "odd": self._odd(name, seen[0], group)}
        return found

    def _slower(self, s: Situation) -> str:
        """The side that gets less speed, as far as the text of the two speeds says."""
        given = {}
        for motor in self.motors:
            if motor.throttle in s.speeds:
                given[motor.side] = s.speeds[motor.throttle]
        return self.slower(given.get(LEFT, ""), given.get(RIGHT, ""), s.part, s.code)

    def slower(self, a: str, b: str, part: Part, code: Code) -> str:
        """Which of two speeds is the smaller one, left or right, as far as the text shows."""
        if not a or not b or a == b:
            return ""
        x, y = (self.program.scope.resolve(t, part, code)[0] for t in (a, b))
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            return LEFT if x < y else RIGHT if y < x else ""
        less = lambda t, whole: bool(re.match(rf"\(*{re.escape(whole)}\s*(/|-|\*\s*0?\.)", t))  # noqa: E731
        return LEFT if less(a, b) else RIGHT if less(b, a) else ""

    def _odd(self, name: str, w: Dict[str, int], group: List[Situation]) -> str:
        """It is called left and does something else. Said only where the program itself shows what is left and what is forward."""
        says = side_of(name)
        if not says or BACK_NAMES.search(name) or FORWARD_NAMES.search(name) or name.startswith("_"):
            return ""
        if w[LEFT] == w[RIGHT]:
            throttles = {m.throttle for m in self.motors} - {None}  # with speeds that are set elsewhere, nobody knows
            same = not throttles or all(throttles <= set(s.speeds) and len({s.speeds[t] for t in throttles}) == 1 for s in group)
            known = any(FORWARD_NAMES.search(s.label) and not TURNS.search(s.label) and set(self.wheels(s).values()) == {1} for s in self.situations)
            return f"It is named after a turn, but both wheels go {'forward' if w[LEFT] > 0 else 'backward'}, so the robot does not turn." if w[LEFT] and same and known and len(self.motors) in (2, 4) else ""
        if any(m.why not in ("by its name", "by the note beside it") for m in self.motors):
            return ""
        does = LEFT if w[LEFT] < w[RIGHT] else RIGHT
        return "" if does == says else f"It is named after a turn to the {says}, but the {does} wheel is the slower one, so the robot turns {does}."

    # ---- everything else that is connected --------------------------------------------------------------------------

    @cached_property
    def sonars(self) -> List[dict]:
        found = []
        for u in self.program.uses:
            if u.role == "part" and u.detail == "distance sensor" and u.call:
                known = next((s for s in found if s["at"] == (u.file, u.call.at)), None)
                if known:
                    known["pins"].setdefault("echo", u.pin)
                else:
                    before = re.search(r"(\w+)\s*(?:=\s*(?:new\s+)?)?$", self._code(u.file).bare[max(0, u.call.at - 40) : u.call.at])
                    name = u.call.name if u.call.name not in _SONAR else before[1] if before and before[1] not in _SONAR else ""
                    found.append({"kind": "sonar", "at": (u.file, u.call.at), "name": name, "pins": {"trig": u.pin}, "file": u.file, "line": u.line})
        for code in self.program.own if not found else ():
            for call in code.calls:
                if call.name not in ("pulseIn", "pulseInLong") or not call.args:
                    continue
                part = code.inside(call.at)
                before = [c for c in code.calls if c.name == "digitalWrite" and c.args and part and part.at <= c.at < call.at]
                echo, trig = call.args[0].strip(), before[-1].args[0].strip() if before else ""
                sets = [(echo, trig)]
                head = code.bare[code.offset(part.start) : part.at] if part else ""
                given = [re.findall(r"\b(\w+)\s*$", x.strip())[-1:] for x in (re.search(r"\((.*)\)", head, re.S) or ["", ""])[1].split(",") if x.strip()]
                given = [g[0] for g in given if g]
                if part and echo in given:  # `distance(trigPin, echoPin)` is called for each sensor
                    at = given.index(echo), given.index(trig) if trig in given else -1
                    sets = [(c.args[at[0]].strip(), c.args[at[1]].strip() if at[1] >= 0 else trig) for k in self.program.own for c in k.calls if c.name == part.name and len(c.args) == len(given) and k.inside(c.at)]
                for e, t in dict.fromkeys(sets):
                    pins = [self.program._pin(self.program.scope.resolve(x)[0]) if x else None for x in (t, e)]
                    if pins[0] is None and re.search(r"(?i)echo", e):  # the two belong together by their names
                        same = re.sub(r"(?i)echo", "", e).lower()
                        pins[0] = next((p for p, n in self.names.items() if re.search(r"(?i)trig", n) and re.sub(r"(?i)trig(ger)?", "", n).lower() == same), None)
                    if pins[1] is not None and pins[0] is not None and all(s["pins"] != {"trig": pins[0], "echo": pins[1]} for s in found):
                        found.append({"kind": "sonar", "name": "", "pins": {"trig": pins[0], "echo": pins[1]}, "named": f"{t} {e}", "file": code.path, "line": call.line})
        turned = [s for s in self.servos if words(s["name"]) & {"sonar", "head", "scan", "radar", "neck", "look", "us", "ultrasonic", "eye", "my", "myservo", "servo", "servomotor"}]
        for s in found:
            s.pop("at", None)
            text = f"{s.pop('named', '')} {s['name']} {' '.join(self.names.get(p, '') for p in s['pins'].values())}"
            s["side"] = side_of(text) or ("turned" if len(self.servos) == 1 and turned and self.motors and len(found) == 1 else "front")
        return found[:6]

    @property
    def servos(self) -> List[dict]:
        wheels = {m.id for m in self._turning_servos}
        return [s for s in self._attached if s["name"] not in wheels]

    @cached_property
    def _attached(self) -> List[dict]:
        found = []
        for u in self.program.uses:
            if u.role == "part" and u.detail == "servo motor" and u.call and all(s["name"] != u.call.owner or s["pins"]["signal"] != u.pin for s in found):
                found.append({"kind": "servo", "name": u.call.owner or (u.names or ("",))[0], "pins": {"signal": u.pin}, "file": u.file, "line": u.line})
        return found[:12]

    def _code(self, path: str) -> Code:
        return next(c for c in self.program.codes if c.path == path)

    @cached_property
    def _said(self) -> str:
        return " ".join([self.about, *(c.source.text for c in self.program.own)])

    @cached_property
    def lines(self) -> List[dict]:
        """Sensors that look at the floor, from left to right."""
        for code in self.program.own:  # a library gets them all at once: `QTRSensors qtr((unsigned char[]) {A0, A1, A2}, 3)`
            for call in code.calls:
                inside = next((m[1] for a in call.args if (m := re.search(r"\{([^{}]+)\}", a))), "")
                if inside and re.search(r"(?i)qtr|line|sensor", f"{call.owner} {call.name} {self.program.made.get(call.owner, '')}"):
                    pins = [self.program._pin(self.program.scope.resolve(x)[0]) for x in inside.split(",")]
                    if 2 <= len(pins) <= 16 and None not in pins:
                        return [{"pin": p, "name": f"sensor {i + 1}", "analog": isinstance(p, str), "file": code.path, "line": call.line} for i, p in enumerate(pins)]
        taken = {p for s in self.sonars for p in s["pins"].values()}
        rows = []
        modes = {u.pin: u.detail for u in self.program.uses if u.role == "mode"}
        for pin in dict.fromkeys(u.pin for u in self.program.uses if u.role in ("read", "analog read") and u.pin is not None):
            name = self.names.get(pin, "")
            w = words(name)
            if pin in taken or modes.get(pin, "").endswith("pull-up") or any(w & k for kind, k, _ in _NAMED if kind != "light") or w and not w & _EYES and not re.search(r"(?i)sens|^ir|ir$|line", name):
                continue
            use = next(u for u in self.program.uses if u.pin == pin and u.role in ("read", "analog read"))
            rows.append({"pin": pin, "name": name, "analog": use.role == "analog read", "file": use.file, "line": use.line})
        fire = len(re.findall(r"(?i)\b(fire|flame)", self._said))
        if not self.motors or len(rows) < 1 or len(rows) > 10 or fire > 2 and not re.search(r"(?i)line[ _-]?follow", self._said):
            return []
        place = lambda r: _across(r["name"])  # noqa: E731
        if all(place(r) is not None for r in rows) and len({place(r) for r in rows}) == len(rows):
            rows.sort(key=place)
        return rows

    @cached_property
    def follows(self) -> str:
        """What those sensors look for: a line, an edge or things in the way."""
        if not self.lines:
            return ""
        text = " ".join([self._said, *(c.path for c in self.program.own)])
        score = {
            "line": 3 * len(re.findall(r"(?i)line[ _-]?follow|follow\w*[ _-]the[ _-]line|line[ _-]?track|black[ _-]line|white[ _-]line|suiveur|seguidor", text)) + len(re.findall(r"(?i)\b(black|white|line)\b", text)),
            "edge": 3 * len(re.findall(r"(?i)\b(edge|cliff|table|sumo|ring)\b", text)), "things": 2 * len(re.findall(r"(?i)obstacle|wall|object|human", text)),
        }
        best = max(score, key=lambda k: score[k])
        return best if score[best] else "line" if len(self.lines) >= (3 if self.sonars else 2) else ""

    @cached_property
    def others(self) -> List[dict]:
        taken = {p for m in self.motors for p in m.pins.values()} | {p for s in (*self.sonars, *self.servos) for p in s["pins"].values()} | {r["pin"] for r in self.lines}
        found: Dict[Value, dict] = {}
        for u in self.program.uses:
            if u.pin is None or u.pin in taken or u.role == "bus" or u.file not in {c.path for c in self.program.own}:
                continue
            if u.role == "part":
                row = found.setdefault(u.call.at if u.call else u.pin, {"kind": "library", "what": u.detail[:1].upper() + u.detail[1:], "name": "", "pins": {}, "file": u.file, "line": u.line})
                if u.detail == "button":
                    row.update(kind="button", pins={"signal": u.pin})
                    continue
                row["pins"][(u.names or (str(u.pin),))[0]] = u.pin
                continue
            if any(u.pin in f["pins"].values() for f in found.values()):
                continue
            name = self.names.get(u.pin, "")
            kind, what = next(((k, t) for k, w, t in _NAMED if words(name) & w), ("", ""))
            if not kind and u.pin == "LED_BUILTIN":
                kind, what = "led", "Light on the board"
            analog = any(x.role == "analog read" for x in self.program.uses if x.pin == u.pin)
            sends = any(x.role in ("write", "pwm") or x.detail == "output" for x in self.program.uses if x.pin == u.pin)
            if kind in ("led", "relay", "buzzer") and not sends:
                kind, what = "", ""
            found[u.pin] = {"kind": kind or ("analog" if analog else "output" if sends else "input"), "what": what or ("A voltage is measured" if analog else "Something is switched" if sends else "Something is read"), "name": name, "pins": {"signal": u.pin}, "file": u.file, "line": u.line}
        return list(found.values())[:24]

    # ---- in one sentence ----------------------------------------------------------------------------------------------

    @cached_property
    def listens(self) -> bool:
        return any(re.search(r"\.\s*(read|parseInt|readString\w*)\s*\(", c.bare) and _LISTENS.search(c.source.text) for c in self.program.own)

    @property
    def form(self) -> str:
        """rover, arm or board: which model of the lab fits."""
        if {LEFT, RIGHT} <= {m.side for m in self.motors}:
            return "rover"
        return "arm" if len(self.servos) >= 3 else "board"

    @property
    def title(self) -> str:
        sides = "Four-wheeled" if len(self.motors) >= 4 else "Two-wheeled" if len(self.motors) == 2 else ""
        if self.form == "rover":
            does = []
            if self.follows == "line":
                does.append("follows a line")
            if self.sonars or self.follows == "things":
                does.append("measures what is ahead" if self.follows == "line" or self.listens else "steers around what is in the way")
            if self.follows == "edge":
                does.append("stays inside an edge")
            if any(o["kind"] == "flame" for o in self.others) or len(re.findall(r"(?i)\b(fire|flame)", self._said)) > 2:
                does.append("looks for fire")
            if self.listens:
                does.append("is steered from a phone or computer")
            return f"{sides or 'A'} robot that {' and '.join(does)}" if does else f"{sides or 'A'} robot that drives a fixed route"
        if self.form == "arm":
            by = "a joystick" if any(o["kind"] == "joystick" for o in self.others) else "knobs" if any(o["kind"] in ("knob", "analog") for o in self.others) else ""
            return f"A robot arm with {len(self.servos)} servos{f', moved with {by}' if by else ''}"
        have = list(dict.fromkeys(o["what"][:1].lower() + o["what"][1:] for o in (*self.others, *({"what": "distance sensor"} for _ in self.sonars), *({"what": "servo motor"} for _ in self.servos), *({"what": "motor"} for _ in self.motors)) if o.get("kind") not in ("analog", "output", "input")))
        return f"A board with {_listed([f'{_an(x)} {x}' for x in have[:4]])}" if have else ""

    def view(self) -> dict:
        lines = [{"kind": "eye", "side": side_of(r["name"]) or ("middle" if _across(r["name"]) == 0 else ""), "far": abs(_across(r["name"]) or 0) == 2, "name": r["name"], "pins": {"signal": r["pin"]}, "analog": r["analog"], "file": r["file"], "line": r["line"]} for r in self.lines]
        parts = [*(m.view() for m in sorted(self.motors, key=lambda m: m.side or "x")), *self.sonars, *lines, *self.servos, *self.others]
        return {"form": self.form, "title": self.title, "parts": parts, "follows": self.follows, "listens": self.listens, "moves": [{k: m[k] for k in ("name", "file", "line", LEFT, RIGHT, "text", "odd")} for m in self.moves.values()]}


def _takes(code: Code, part: Part) -> List[str]:
    """The names of the parameters of a function."""
    head = re.search(r"\(([^()]*)\)[^()]*$", code.bare[code.offset(part.start) : part.at])
    return [m[1] for x in (head[1].split(",") if head else ()) if (m := re.search(r"\b(\w+)\s*$", x))]


def tell(w: Dict[str, int]) -> str:
    a, b = w[LEFT], w[RIGHT]
    if a == b:
        return {1: "drives forward", -1: "drives backward", 0: "stops"}[a]
    side = LEFT if a < b else RIGHT
    return f"turns {side} on the spot" if a * b < 0 else f"curves {side}" if a + b > 0 else f"turns {side} while backing up"


def _an(word: str) -> str:
    return "an" if word[:1] in "aeio" else "a"


def _listed(items: List[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _alike(a: str, b: str) -> bool:
    """in1 and in2, leftForward and leftBackward, motorA_1 and motorA_2."""
    if not a or not b:
        return False
    x, y = (re.sub(r"(?i)(forward|backward|back|fwd|bwd|rev|positive|negative|pos|neg|plus|minus|cw|ccw|[fbpn12](?=pin$|_pin$|$))", "#", t) for t in (a, b))
    if "#" in x and x == y:
        return True
    n = [re.fullmatch(r"(\D*)(\d+)(\D*)", t) for t in (a, b)]
    return bool(n[0] and n[1] and n[0][1] == n[1][1] and n[0][3] == n[1][3] and (int(n[0][2]) + 1) // 2 == (int(n[1][2]) + 1) // 2)


def _shared(a: str, b: str) -> int:
    """How many letters two names begin with, or the same letter behind different words, as in dirA and pwmA."""
    a, b = a.lower(), b.lower()
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return max(n, 3 if a[-1:] and a[-1:] == b[-1:] else 0, 4 if side_of(a) and side_of(a) == side_of(b) else 0)


def _across(name: str) -> Optional[float]:
    """Where a sensor sits: negative is left."""
    w, side = words(name), side_of(name)
    if side:
        far = 2 if w & {"most", "far", "outer", "extreme", "ll", "rr"} or re.search(r"(?i)most|far|out", name) else 1
        return -far if side == LEFT else far
    if w & {"center", "centre", "middle", "mid", "c", "m", "front"}:
        return 0
    digits = re.findall(r"\d+", name)
    return None if not digits else 10 + int(digits[-1])


def _blocks(bare: str):
    """offset -> where the innermost `{` around it stands."""
    marks, stack = [(0, -1)], [-1]
    for m in re.finditer(r"[{}]", bare):
        if m[0] == "{":
            stack.append(m.start())
        elif len(stack) > 1:
            stack.pop()
        marks.append((m.start(), stack[-1]))
    from bisect import bisect_right

    starts = [a for a, _ in marks]
    return lambda at: marks[bisect_right(starts, at) - 1][1]


def is_servo(program: Program, owner: str) -> bool:
    return program.made.get(owner) in SERVO
