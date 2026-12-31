"""Programs for small boards: which board, which pins and what for, buses, interrupts, and how long one round of the loop takes.

Reads Arduino C++, ESP-IDF, and in a simpler way MicroPython, CircuitPython and Python on a Raspberry Pi. Nothing is compiled or run.
"""

import configparser
import fnmatch
import posixpath
import re
from collections import Counter, defaultdict
from functools import cached_property
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

import yaml

from app.hardware import boards as sheets
from app.hardware.boards import Board
from app.hardware.code import Call, Code, Part, Scope, Value, code_of, match_end, unwrap
from app.insight.project import Project, in_tests
from app.insight.source import Source

_ARDUINO = re.compile(r"\b(pinMode|digitalWrite|digitalRead|analogRead|analogWrite|attachInterrupt|millis|Serial\d?\s*\.\s*begin)\s*\(|#\s*include\s*[<\"]Arduino\.h")
_IDF = re.compile(r"\bgpio_(set|get|config|reset|isr)\w*\s*\(|\bapp_main\s*\(|#\s*include\s*[<\"](driver/\w+|freertos/FreeRTOS|esp_\w+)\.h")
_SMALL_PYTHON = re.compile(r"(?m)^\s*(?:from|import)\s+(machine|board|digitalio|busio|microcontroller|pyb|RPi|gpiozero|smbus2?|pigpio|lgpio|spidev)\b")
_PROCESSING = re.compile(r"(?m)^\s*import\s+[\w.*]+\s*;|\bvoid\s+draw\s*\(")  # drawings on a computer, with the same file ending as old sketches
FOR_BOARDS = re.compile("|".join(p.pattern for p in (_ARDUINO, _IDF, _SMALL_PYTHON)).replace("(?m)^", r"(?<![^\n])"))

# Which arguments of a constructor are pins: `DHT dht(4, DHT22)`.
OBJECTS: Dict[str, Tuple[Tuple[int, ...], str]] = {
    "DHT": ((0,), "temperature and humidity sensor"), "OneWire": ((0,), "one-wire bus"), "NewPing": ((0, 1), "distance sensor"), "Ultrasonic": ((0, 1), "distance sensor"), "LiquidCrystal": (tuple(range(11)), "text display"),
    "SoftwareSerial": ((0, 1), "extra serial port"), "Stepper": ((1, 2, 3, 4), "stepper motor"), "AccelStepper": ((1, 2, 3, 4), "stepper motor"), "Adafruit_NeoPixel": ((1,), "light strip"), "RF24": ((0, 1), "radio"),
    "MFRC522": ((0, 1), "card reader"), "Encoder": ((0, 1), "wheel encoder"), "ESP32Encoder": ((), ""), "IRrecv": ((0,), "infrared receiver"), "IRsend": ((0,), "infrared sender"), "Bounce": ((0,), "button"), "Button": ((0,), "button"), "ezButton": ((0,), "button"), "OneButton": ((0,), "button"),
}  # fmt: skip
SERVO = {"Servo", "ESP32Servo", "PWMServo", "VarSpeedServo", "ServoTimer2"}
_FIELDS = re.compile(r"\.\s*(\w*(?:_io_num|gpio_num|_gpio))\s*=\s*([\w()]+)")
IN, OUT = "input", "output"
_MODES = {"INPUT": IN, "OUTPUT": OUT, "INPUT_PULLUP": "input with pull-up", "INPUT_PULLDOWN": "input with pull-down", "OUTPUT_OPEN_DRAIN": OUT, "OPEN_DRAIN": OUT, "INPUT_ANALOG": IN, "ANALOG": IN}


class Use(NamedTuple):
    """One place where the program does something with a pin."""

    pin: Value  # None when it is only known while running
    names: Tuple[str, ...]  # the constants it went through, first the one written here
    role: str  # mode, write, read, analog read, pwm, interrupt, part or bus
    detail: str  # the mode, or what is connected
    file: str
    line: int
    where: tuple  # under which #if
    call: Optional[Call]


class Interrupt(NamedTuple):
    handler: str
    trigger: str
    file: str
    line: int
    part: Optional[Part]
    code: Code


class Program:
    """Everything that is compiled into one board."""

    def __init__(self, root: str, kind: str, own: List[Source], borrowed: List[Source], boards: List[Board], whole: bool):
        self.root, self.kind, self.whole = root, kind, whole  # whole: all of the program is here, so what is missing is really missing
        self.own = [code_of(s) for s in own]
        self.scope = Scope([*self.own, *(code_of(s) for s in borrowed)])
        self.boards = boards
        self.makers: Set[str] = set()  # the chip families its library.properties allows
        self.monitor: Optional[Tuple[Optional[int], bool, Source]] = None  # speed in platformio.ini, whether it is the same everywhere, and that file

    @property
    def codes(self) -> List[Code]:
        return self.scope.codes

    @cached_property
    def chip(self) -> str:
        """The one kind of chip it is for, or nothing when there are several or it is not known."""
        chips = {b.chip for b in self.boards}
        return chips.pop() if len(chips) == 1 else ""

    @property
    def stated(self) -> bool:
        return bool(self.chip) and all(b.stated for b in self.boards)

    @cached_property
    def classic(self) -> bool:
        """The first ESP32 for sure: only that one has Bluetooth Classic."""
        return self.stated or self.has(r"\bBluetoothSerial\b")

    @cached_property
    def small(self) -> bool:
        """Runs on an 8-bit processor for sure."""
        return bool(self.boards) and all(b.chip in sheets.AVR for b in self.boards)

    @property
    def maybe_small(self) -> bool:
        """An Arduino program without a word about its board, and with nothing in it that an Uno does not have."""
        return self.kind == "arduino" and not self.boards and not (self.makers and not self.makers & {"avr", "*"}) and not self._large

    @cached_property
    def _large(self) -> bool:
        return any(_NOT_SMALL.search(c.text) for c in self.codes)

    def has(self, pattern: str) -> bool:
        return any(re.search(pattern, c.bare) for c in self.codes)

    @cached_property
    def calls(self) -> List[Tuple[Code, Call]]:
        return [(c, x) for c in self.codes for x in c.calls]

    @cached_property
    def words(self) -> Counter:
        """How often each name occurs."""
        return sum((c.words for c in self.codes), Counter())

    @cached_property
    def functions(self) -> Dict[str, List[Tuple[Code, Part]]]:
        found = defaultdict(list)
        for code in self.codes:
            for part in code.parts:
                found[part.name].append((code, part))
        return found

    def body(self, name: str) -> Optional[Tuple[Code, Part]]:
        return next(((c, p) for c, p in self.functions.get(name, ()) if c in self.own), None)

    @cached_property
    def made(self) -> Dict[str, str]:
        """Objects and what they are: `Servo arm;` gives arm -> Servo."""
        found = {}
        for code in self.codes:
            for c in code.globals:
                kind = re.sub(r"\b(static|const|extern)\b|[*&\s]", "", c.type)
                if kind[:1].isupper() or "::" in kind:
                    found[c.name] = kind
        return found

    # ---- pins ------------------------------------------------------------------------------------------------

    @cached_property
    def uses(self) -> List[Use]:
        found: List[Use] = []
        for code in self.codes:
            found += self._python(code) if code.python else self._c(code)
        return found

    def _pins(self, text: str, code: Code, at: int) -> List[Tuple[Value, Tuple[str, ...]]]:
        """The pins an argument can mean. For `pins[i]`, all entries of the array."""
        part = code.inside(at)
        text = unwrap(text)
        array = re.fullmatch(r"(\w+)\s*\[.*\]", text)
        if array:
            entries = self.scope.listed(array[1]) if not (part and self.scope.local(array[1], part, code)) else None
            return [(self._pin(v), tuple(c.name for c in way)) for v, way in entries] if entries else [(None, (array[1],))]
        value, way = self.scope.resolve(text, part, code)
        return [(self._pin(value), tuple(c.name for c in way) or ((text,) if re.fullmatch(r"[A-Za-z_]\w*", text) and value is None else ()))]

    def _pin(self, value: Value) -> Value:
        if isinstance(value, float) or isinstance(value, int) and not 0 <= value < 200:
            return None
        if value == "LED_BUILTIN" and self.chip in ("atmega328", "atmega2560", "atmega32u4"):
            return 13
        if self.chip == "atmega328" and isinstance(value, int) and 14 <= value <= 19:
            return f"A{value - 14}"
        return value

    def _c(self, code: Code) -> Iterator[Use]:
        def use(text: str, role: str, detail: str, call: Call) -> Iterator[Use]:
            for pin, names in self._pins(text, code, call.at):
                if call.name == "analogRead" and isinstance(pin, int) and pin < 16 and not self.chip.startswith("esp32") and self.chip != "rp2040":
                    pin = f"A{pin}" if self.chip or self.maybe_small else None  # there, 3 means the analogue input 3, not pin 3
                yield Use(pin, names, role, detail, code.path, call.line, code.where(call.line), call)

        for call in code.calls:
            a, name = call.args, call.name
            if not a or call.owner and name in ("pinMode", "digitalWrite", "digitalRead"):  # a pin expander has the same names
                kind = ""
            else:
                kind = {"pinMode": "mode", "digitalWrite": "write", "digitalRead": "read", "analogRead": "analog read", "analogReadMilliVolts": "analog read", "analogWrite": "pwm", "tone": "pwm", "dacWrite": "pwm", "touchRead": "analog read", "pulseIn": "read",
                        "pulseInLong": "read", "ledcAttach": "pwm", "ledcAttachPin": "pwm", "attachInterrupt": "interrupt", "gpio_set_level": "write", "gpio_get_level": "read", "gpio_isr_handler_add": "interrupt"}.get(name, "")  # fmt: skip
            if kind == "mode" and len(a) > 1:
                yield from use(a[0], "mode", _MODES.get(a[1].strip(), ""), call)
            elif kind and not (name == "attachInterrupt" and "digitalPinToInterrupt" not in a[0]):  # otherwise the number is that of the interrupt
                yield from use(a[0], kind, {"tone": "sound", "pulseIn": "pulse"}.get(name, ""), call)
            elif name == "gpio_set_direction" and len(a) > 1:
                yield from use(a[0], "mode", OUT if "OUTPUT" in a[1] else IN, call)
            elif name in ("gpio_pullup_en", "gpio_set_pull_mode") and (name == "gpio_pullup_en" or len(a) > 1 and "PULLUP" in a[1]):
                yield from use(a[0], "pull", "pull-up", call)
            elif name in OBJECTS and self._declares(code, call) or OBJECTS.get(self._type_before(code, call)):
                pins, what = OBJECTS.get(name) or OBJECTS[self._type_before(code, call)]
                for i in pins:
                    if i < len(a):
                        yield from use(a[i], "part", what, call)
            elif name == "attach" and self.made.get(call.owner) in SERVO:
                yield from use(a[0], "part", "servo motor", call)
            elif call.owner == "FastLED" and name == "addLeds" and call.generic.count(",") >= 1:
                yield from use(call.generic.split(",")[1], "part", "light strip", call)
            elif call.owner in ("Wire", "Wire1") and name in ("begin", "setPins") and len(a) >= 2:
                yield from use(a[0], "bus", "I2C data", call)
                yield from use(a[1], "bus", "I2C clock", call)
            elif re.fullmatch(r"Serial\d", call.owner) and name == "begin" and len(a) >= 4:
                yield from use(a[2], "bus", "serial receive", call)
                yield from use(a[3], "bus", "serial send", call)
            elif call.owner == "SPI" and name == "begin" and len(a) >= 3:
                for text, what in zip(a, ("SPI clock", "SPI data in", "SPI data out", "SPI select")):
                    yield from use(text, "bus", what, call)
        if self.kind == "espidf":
            for m in _FIELDS.finditer(code.bare):
                line = code.line(m.start())
                for pin, names in self._pins(code.text[m.start(2) : m.end(2)], code, m.start()):
                    yield Use(pin, names, "bus", m[1].removesuffix("_num").removesuffix("_gpio").replace("_", " "), code.path, line, code.where(line), None)
            for m in re.finditer(r"\bpin_bit_mask\s*=\s*([^;,}]+)", code.bare):
                near = code.bare[max(0, m.start() - 300) : m.end() + 300]
                mode = OUT if "GPIO_MODE_OUTPUT" in near and "GPIO_MODE_INPUT" not in near else IN if "GPIO_MODE_INPUT" in near and "GPIO_MODE_OUTPUT" not in near else ""
                for shifted in re.findall(r"<<\s*\(?\s*(\w+)", m[1]):
                    for pin, names in self._pins(shifted, code, m.start()):
                        yield Use(pin, names, "mode", mode, code.path, code.line(m.start()), code.where(code.line(m.start())), None)

    def _type_before(self, code: Code, call: Call) -> str:
        """`DHT` for `DHT sensor(4, DHT22)`."""
        if call.owner:
            return ""
        m = re.search(r"\b([A-Za-z_]\w*)\s+$", code.bare[max(0, call.at - 60) : call.at])
        return m[1] if m else ""

    def _declares(self, code: Code, call: Call) -> bool:
        """`new DHT(4)` or `DHT sensor = DHT(4)`, not a function of the same name."""
        return bool(re.search(r"(?:=|\bnew)\s*$", code.bare[max(0, call.at - 12) : call.at]))

    def _python(self, code: Code) -> Iterator[Use]:
        def use(text: str, role: str, detail: str, call: Call, given: str = "") -> Iterator[Use]:
            for pin, names in self._pins(text, code, call.at):
                yield Use(pin, names or ((given,) if given else ()), role, detail, code.path, call.line, (), call)

        pi = bool(re.search(r"(?m)^\s*(from|import)\s+(RPi|gpiozero|pigpio|lgpio)\b", code.bare))
        zero = {m for x in re.findall(r"(?m)^\s*from\s+gpiozero\s+import\s+([^\n]+)", code.bare) for m in re.findall(r"\w+", x)}
        for call in code.calls:
            a, name = [x for x in call.args if not re.match(r"\w+\s*=(?!=)", x)], call.name
            named = {m[1]: m[2] for x in call.args if (m := re.match(r"(\w+)\s*=\s*(.+)", x, re.S))}
            before = re.search(r"(?m)^\s*(?:self\.)?(\w+)\s*=\s*(?:[\w.]+\()?$", code.bare[max(0, call.at - 80) : call.at].rsplit("\n", 1)[-1].removesuffix(f"{call.owner}."))
            given = before[1] if before else ""
            if name == "Pin" and a and not pi:
                rest = " ".join(call.args[1:])
                mode = OUT if re.search(r"\bOUT\b|OPEN_DRAIN", rest) else ("input with pull-up" if "PULL_UP" in rest else IN) if re.search(r"\bIN\b", rest) else ""
                holder = re.search(r"\b(PWM|ADC|I2C|SPI|SoftI2C|SoftSPI|UART|NeoPixel|DHT\d+|TouchPad)\s*\([^()]*(?:\w+\s*=\s*)?(?:machine\s*\.\s*)?$", code.bare[max(0, call.at - 160) : call.at])
                role = {"PWM": "pwm", "ADC": "analog read"}.get(holder[1], "bus" if holder[1] in ("I2C", "SPI", "SoftI2C", "SoftSPI", "UART") else "part") if holder else "mode"
                if role == "bus":
                    wire = re.search(r"(\w+)\s*=\s*(?:machine\s*\.\s*)?$", code.bare[max(0, call.at - 40) : call.at])
                    mode = f"{holder[1]} {wire[1] if wire else ''}".strip()
                yield from use(a[0], role, holder[1] if role == "part" else mode, call, given)
            elif name == "DigitalInOut" and a and "board." in a[0]:
                yield from use(a[0], "mode", "", call, given)
            elif pi and call.owner == "GPIO" and name in ("setup", "output", "input", "PWM", "add_event_detect") and a:
                role = {"setup": "mode", "output": "write", "input": "read", "PWM": "pwm", "add_event_detect": "interrupt"}[name]
                mode = (OUT if "OUT" in " ".join(call.args[1:]) else "input with pull-up" if "PUD_UP" in " ".join(call.args) else IN) if name == "setup" else ""
                yield from use(a[0], role, mode, call)
            elif name in zero and name[:1].isupper():
                what = {"Button": "button", "LED": "lamp", "PWMLED": "lamp", "Servo": "servo motor", "AngularServo": "servo motor", "Motor": "motor", "DistanceSensor": "distance sensor", "MotionSensor": "motion sensor", "Buzzer": "buzzer"}.get(name)
                for text in [*a[: 2 if name in ("Motor", "DistanceSensor") else 1], *(named[k] for k in ("pin", "echo", "trigger", "forward", "backward") if k in named)] if what else ():
                    yield from use(text, "part", what, call, given)

    # ---- everything else --------------------------------------------------------------------------------------

    @cached_property
    def interrupts(self) -> List[Interrupt]:
        found = []
        for code, call in self.calls:
            a, handler, trigger = call.args, "", ""
            if call.name in ("attachInterrupt", "attachInterruptArg") and len(a) > 1 and not call.owner:
                handler, trigger = a[1], f"pin {unwrap(a[0])}, on {a[-1].lower()}"
            elif call.name == "attachInterrupt" and len(a) == 1 and re.match(r"Timer\d", call.owner):
                handler, trigger = a[0], call.owner
            elif call.name == "timerAttachInterrupt" and len(a) > 1:
                handler, trigger = a[1], "a timer"
            elif call.name == "gpio_isr_handler_add" and len(a) > 1:
                handler, trigger = a[1], f"pin {unwrap(a[0])}"
            elif call.name == "irq" and code.python:
                handler = next((re.sub(r"^handler\s*=\s*", "", x) for x in a if x.startswith("handler")), "")
                trigger = f"`{call.owner}`"
            elif call.name == "add_event_detect" and code.python:
                handler = next((re.sub(r"^callback\s*=\s*", "", x) for x in a if x.startswith("callback")), "")
                trigger = f"pin {a[0]}" if a else ""
            elif call.name in ("ISR", "SIGNAL") and not call.owner and len(a) >= 1 and re.match(r"\w+_vect$", a[0]):
                opening = re.match(r"\s*\{", code.bare[call.end + 1 :])
                if opening:
                    at = call.end + opening.end()
                    until = match_end(code.bare, at)
                    if until > 0:
                        part = Part(a[0], code.path, call.line, code.line(until), at, until)
                        found.append(Interrupt(a[0], a[0].removesuffix("_vect").replace("_", " ").lower(), code.path, call.line, part, code))
                continue
            if not handler:
                continue
            name = re.sub(r"^\(.*?\)\s*|^&|\(\)$", "", handler.strip()).split("::")[-1].split(".")[-1]
            where = next(iter(self.functions.get(name, ())), None) if re.fullmatch(r"\w+", name) else None
            if handler.lstrip().startswith("["):
                name = "written in place"
            found.append(Interrupt(name[:60], " ".join(trigger.split())[:60], code.path, call.line, where[1] if where else None, where[0] if where else code))
        return found

    @cached_property
    def buses(self) -> List[dict]:
        found: Dict[str, dict] = {}

        def bus(kind: str, what: str, file: str, line: int) -> dict:
            return found.setdefault(kind, {"kind": kind, "what": what, "file": file, "line": line, "program": self.root, "devices": []})

        for code, call in self.calls:
            wire = call.owner in ("Wire", "Wire1", "Wire2")
            address = None
            if wire or call.owner in ("i2c", "bus") and code.python:
                if wire or re.search(r"\bI2C\b|smbus", code.bare):
                    entry = bus("I2C", "Two wires, data and clock, shared by many devices. Each device has an address.", code.path, call.line)
                    if call.name in ("beginTransmission", "requestFrom", "writeto", "writeto_mem", "readfrom", "readfrom_mem", "write_byte_data", "read_byte_data", "read_i2c_block_data") and call.args:
                        address = (call.args[0], entry)
            elif call.owner == "SPI" and call.name in ("begin", "beginTransaction", "transfer"):
                bus("SPI", "Three shared wires and one select wire per device. Faster than I2C.", code.path, call.line)
            elif call.name in ("begin", "LiquidCrystal_I2C", "Adafruit_PWMServoDriver") or self._type_before(code, call) in ("LiquidCrystal_I2C", "Adafruit_PWMServoDriver"):
                hexed = next((x for x in call.args if re.fullmatch(r"0[xX][0-7][0-9a-fA-F]|\w*(ADDR|ADDRESS)\w*", x)), None)
                if hexed and re.search(r"Wire|I2C", code.text):
                    address = (hexed, bus("I2C", "Two wires, data and clock, shared by many devices. Each device has an address.", code.path, call.line))
            if address:
                value, _ = self.scope.resolve(address[0], code.inside(call.at), code)
                if isinstance(value, int) and 0x03 <= value <= 0x77 and all(d["address"] != f"0x{value:02X}" for d in address[1]["devices"]):
                    address[1]["devices"].append({"address": f"0x{value:02X}", "often": sheets.ADDRESSES.get(value, ""), "file": code.path, "line": call.line})
        return list(found.values())

    @cached_property
    def serial(self) -> List[dict]:
        out = []
        for code, call in self.calls:
            if re.fullmatch(r"Serial\w*", call.owner) and call.name == "begin" and call.args and not code.python:
                value, _ = self.scope.resolve(call.args[0], code.inside(call.at), code)
                out.append({"port": call.owner, "baud": value if isinstance(value, int) else None, "file": code.path, "line": call.line, "program": self.root, "where": code.where(call.line)})
        return out

    @cached_property
    def loop(self) -> Optional[dict]:
        """How long one round of the main loop stands still, as far as fixed pauses say."""
        found = self.body("loop")
        if not found:
            return None
        code, part = found
        delays, base = [], code.bare
        for call in code.calls:
            if part.at <= call.at < part.until and call.name in ("delay", "delayMicroseconds", "vTaskDelay") and not call.owner and call.args:
                value, _ = self.scope.resolve(call.args[0], part, code)
                if isinstance(value, (int, float)):
                    ms = value / 1000 if call.name == "delayMicroseconds" else value
                    delays.append({"ms": ms, "line": call.line, "always": base.count("{", part.at, call.at) - base.count("}", part.at, call.at) == 1 and not re.search(r"\b(if|else|for|while)\b[^;{}]*$", base[part.at : call.at])})
        return {"program": self.root, "file": code.path, "line": part.start, "delays": delays[:12], "pause": round(sum(d["ms"] for d in delays if d["always"]), 3), "clock": bool(re.search(r"\b(millis|micros)\s*\(", base[part.at : part.until]))}

    @cached_property
    def libraries(self) -> List[dict]:
        seen: Dict[str, dict] = {}
        for code in self.own:
            pattern = r"(?m)^\s*(?:from|import)\s+(\w+)" if code.python else r"(?m)^\s*#\s*include\s*<([\w./-]+)>"
            for m in re.finditer(pattern, code.text):
                seen.setdefault(m[1], {"name": m[1], "file": code.path, "line": code.line(m.start(1))})
        return list(seen.values())


# ---- finding the programs --------------------------------------------------------------------------------------------


def _platformio(project: Project, source: Source) -> Tuple[List[Board], Optional[int], bool, List[str]]:
    """(boards, speed of the monitor, whether that speed is the same everywhere, the folders with the code)."""
    parser = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True, comment_prefixes=("#", ";"), inline_comment_prefixes=(";",))
    try:
        parser.read_string(source.text)
        folder = posixpath.dirname(source.path)
        for pattern in (parser.get("platformio", "extra_configs", fallback="") or "").split():
            for path in fnmatch.filter(project.sources, posixpath.join(folder, pattern)):
                parser.read_string(project.sources[path].text)
    except configparser.Error:
        return [], None, False, []
    common = dict(parser["env"]) if parser.has_section("env") else {}
    boards, speeds = [], set()
    for section in parser.sections():
        if not section.startswith("env:"):
            continue
        values = {**common, **parser[section]}
        above = values.get("extends")
        for name in re.split(r"[,\s]+", above) if above else ():
            values = {**(dict(parser[name]) if parser.has_section(name) else {}), **values}
        written = values.get("board")
        if written:
            line = next((i for i, x in enumerate(source.lines, 1) if re.match(rf"\s*board\s*=\s*{re.escape(written)}\b", x)), 1)
            boards.append(sheets.board(written, source.path, line))
        elif values.get("platform") != "native":
            boards.append(Board(section[4:], section[4:], "", source.path, 1))
        speeds.add(values.get("monitor_speed"))
    speed = speeds.pop() if len(speeds) == 1 else None
    homes = [parser.get("platformio", f"{k}_dir", fallback=None) or k for k in ("src", "include", "lib")]
    return boards, int(speed) if speed and speed.isdigit() else None, not speeds, [posixpath.normpath(posixpath.join(folder, h.split()[0])) for h in homes]


def _written_board(project: Project, folder: str) -> List[Board]:
    """The board of a sketch, where the tools of Arduino write it down."""
    inside = lambda name: project.sources.get(posixpath.join(folder, name))  # noqa: E731
    for name in ("sketch.yaml", "sketch.yml", ".vscode/arduino.json", "Makefile", "makefile"):
        source = inside(name)
        found = re.findall(r"(?m)(?:\bfqbn|FQBN|\"board\")[\"\s]*[:=?]+\s*\"?([\w-]+:[\w-]+:[\w-]+)", source.text) if source else ()
        if found:
            return [sheets.board(b, source.path, next(i for i, x in enumerate(source.lines, 1) if b in x)) for b in dict.fromkeys(found)]
    return []


# A library that exists for one family of chips only.
_ONLY_FOR = [
    ("esp8266", r"#\s*include\s*<(ESP8266\w+|user_interface)\.h>"), ("avr", r"#\s*include\s*<(avr/(interrupt|io|wdt|sleep|power)|util/(delay|atomic)|TimerOne|MsTimer2)\.h>"),
    ("esp32", r"#\s*include\s*<(esp32-hal\w*|driver/(ledc|adc|dac|rtc_io|i2s|pcnt)|esp_(camera|wifi|now|sleep|timer)|BluetoothSerial|ESP32Servo|esp_task_wdt|soc/rtc\w*)\.h>|\bledc(Setup|Attach\w*)\s*\("),
]  # fmt: skip


# Libraries and calls that no 8-bit Arduino has.
_NOT_SMALL = re.compile(
    r"#\s*include\s*<(WiFi\w*|WebServer|HTTPClient|Zigbee\w*|Matter\w*|BLE\w*|NimBLE\w*|ArduinoBLE|SD_MMC|LittleFS|SPIFFS|Preferences|Update|ESP\w*|esp_\w+|freertos/\w+|hardware/\w+|pico/\w+|nrf\w*|bluefruit|Teensy\w*|functional|vector|string|map|memory|algorithm|array|atomic|cstd\w+)(\.h)?>"
    r"|\bSerial\d?\s*\.\s*printf\s*\(|\bledc\w+\s*\(|\bxTaskCreate\w*\s*\(|\bstd::")


def _guessed_board(codes: List[Source]) -> List[Board]:
    """From libraries that stand under no #if, because the others may be for other boards."""
    found: Dict[str, Board] = {}
    for source in codes:
        code = code_of(source)
        for chip, pattern in _ONLY_FOR:
            for m in re.finditer(pattern, code.text):
                line = code.line(m.start())
                if not code.where(line):
                    found.setdefault(chip, Board("", {"esp32": "ESP32", "esp8266": "ESP8266", "avr": "AVR board"}[chip], chip, source.path, line, False))
    return list(found.values()) if len(found) == 1 else []


def programs(project: Project) -> List[Program]:
    """Every program for a board in this project. Each sketch is one of its own."""
    code = {p: s for p, s in project.sources.items() if s.language in ("c", "cpp") and not (p.endswith(".pde") and _PROCESSING.search(s.code))}
    taken: Set[str] = set()
    out: List[Program] = []

    def under(folder: str) -> List[Source]:
        return [s for p, s in code.items() if p not in taken and (not folder or p.startswith(folder + "/"))]

    def borrow(own: List[Source]) -> List[Source]:
        """What the program includes from elsewhere in the project."""
        have, queue, found = {s.path for s in own}, [s.path for s in own], []
        while queue and len(found) < 40:
            for _, files in project.graph.imports.get(queue.pop(), ()):
                for path in files if len(files) <= 4 else ():
                    if path in code and path not in have:
                        have.add(path)
                        queue.append(path)
                        found.append(code[path])
        return found

    def add(folder: str, kind: str, own: List[Source], boards: List[Board], whole: bool = True) -> None:
        taken.update(s.path for s in own)
        known = _ARDUINO if kind == "arduino" else _IDF
        if any(s.name.endswith((".ino", ".pde")) or known.search(s.code) or _ARDUINO.search(s.code) for s in own):
            others = borrow(own)
            made = Program(folder, kind, own, others, boards or _guessed_board([*own, *others]), whole)
            made.makers = next((makers[f] for f in sorted(makers, key=len, reverse=True) if not f or folder == f or folder.startswith(f + "/")), set())
            out.append(made)

    sketches = sorted({posixpath.dirname(p) for p in code if p.endswith((".ino", ".pde"))}, key=lambda f: -f.count("/"))
    homes = sorted((p for p in project.sources if posixpath.basename(p) == "platformio.ini"), key=lambda p: -p.count("/"))
    makers = {posixpath.dirname(p): {a.strip().lower() for a in m[1].split(",")} for p, s in project.sources.items() if posixpath.basename(p) == "library.properties" and (m := re.search(r"(?m)^architectures\s*=\s*(.+)$", s.text))}
    configs = {posixpath.dirname(p): s for p, s in project.sources.items() if re.match(r"sdkconfig(\.defaults(\.\w+)?)?$", posixpath.basename(p))}
    for path in homes:
        folder = posixpath.dirname(path)
        boards, speed, same, places = _platformio(project, project.sources[path])
        every = [s for s in under(folder) if not re.search(r"(^|/)(examples?|test|tests|\.pio|libdeps)/", s.path[len(folder) :])]
        own = [s for s in every if any(s.path.startswith(p + "/") or p == "." for p in places)] or every
        add(folder, "espidf" if re.search(r"(?m)^framework\s*=\s*espidf\s*$", project.sources[path].text) else "arduino", own, boards)
        if out and out[-1].root == folder and own:
            out[-1].monitor = (speed, same, project.sources[path])
    for folder in sketches:
        own = [s for s in under(folder) if posixpath.dirname(s.path) == folder or s.path[len(folder) + 1 if folder else 0 :].startswith("src/")]
        starts = [s for s in own if s.name.endswith((".ino", ".pde")) and re.search(r"\bvoid\s+setup\s*\(", s.code)]
        if len(starts) > 1:  # several versions side by side, each a program of its own
            rest = [s for s in own if not s.name.endswith((".ino", ".pde"))]
            for start in starts:
                add(start.path, "arduino", [start, *rest], _written_board(project, folder))
            taken.update(s.path for s in own)
        elif own:
            add(folder, "arduino", own, _written_board(project, folder))
    for path in sorted((p for p, s in project.sources.items() if posixpath.basename(p) == "CMakeLists.txt" and "IDF_PATH" in s.text), key=lambda p: -p.count("/")):
        folder = posixpath.dirname(path)
        targets = {m[1] for f, s in configs.items() if f == folder for m in re.finditer(r"(?m)^CONFIG_IDF_TARGET=\"(\w+)\"", s.text)}
        spot = configs.get(folder)
        add(folder, "espidf", under(folder), [sheets.board(t, spot.path, 1) for t in targets])
    for path, source in code.items():  # drivers and libraries: pieces without a program around them
        if path not in taken and not in_tests(path) and _ARDUINO.search(source.code):
            out.append(Program(path, "library", [source], [], [], False))
    for path, source in project.sources.items():
        m = _SMALL_PYTHON.search(source.code) if source.language == "python" else None
        if m:
            kind = "raspberrypi" if m[1] in ("RPi", "gpiozero", "smbus", "smbus2", "pigpio", "lgpio", "spidev") else "circuitpython" if m[1] in ("board", "digitalio", "busio", "microcontroller") else "micropython"
            esp = kind == "micropython" and re.search(r"(?m)^\s*(import|from)\s+(esp32|esp)\b", source.code)
            boards = [Board("", "ESP32", "esp32", path, source.line_at(esp.start()), False)] if esp and esp[2] == "esp32" else [Board("", "Raspberry Pi", "", path, 1, False)] if kind == "raspberrypi" else []
            out.append(Program(path, kind, [source], [], boards, not in_tests(path)))
    return out


# ---- the table for the page -------------------------------------------------------------------------------------------


def _name(use: Use, program: Program) -> str:
    return next((n for n in use.names if n not in ("LED_BUILTIN",)), "") or (str(use.pin) if isinstance(use.pin, str) else "")


def pin_table(program: Program) -> List[dict]:
    rows: Dict[object, dict] = {}
    own = {c.path for c in program.own}
    for use in sorted(program.uses, key=lambda u: (u.role != "mode", u.file, u.line)):
        if use.pin is None or use.file not in own and program.kind == "library":
            continue
        row = rows.setdefault(use.pin, {"pin": use.pin, "name": "", "direction": "", "uses": [], "file": use.file, "line": use.line, "program": program.root, "special": sheets.lines_of(program.chip, use.pin)})
        row["name"] = row["name"] or _name(use, program)
        direction = use.detail if use.role == "mode" else {"write": OUT, "pwm": OUT, "read": IN, "analog read": IN, "interrupt": IN}.get(use.role, "")
        row["direction"] = row["direction"] or direction
        what = {"mode": "set up", "write": "switched on and off", "read": "read", "analog read": "voltage measured", "pwm": use.detail or "dimmed or speed set", "interrupt": "interrupt", "pull": "pull-up"}.get(use.role, use.detail)
        if all(u["what"] != what for u in row["uses"]) and len(row["uses"]) < 8:
            row["uses"].append({"what": what, "file": use.file, "line": use.line})
    named = {row["name"]: row for row in rows.values() if row["name"]}
    for code in program.own:  # `setMotor(LEFT_PIN, speed)`
        for call in code.calls if named else ():
            for name in set(call.args) & set(named) if call.name in program.functions else ():
                uses, what = named[name]["uses"], f"given to {call.name}"
                if all(u["what"] != what for u in uses) and len(uses) < 8:
                    uses.append({"what": what, "file": code.path, "line": call.line})
    return sorted(rows.values(), key=lambda r: (isinstance(r["pin"], str), r["pin"] if isinstance(r["pin"], int) else 0, str(r["pin"])))
