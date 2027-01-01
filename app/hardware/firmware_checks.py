"""What goes wrong in firmware, worked out from the code. A check that cannot be sure of a value says nothing."""

import re
from collections import defaultdict
from typing import Dict, Iterator, List, Set, Tuple

from app.hardware import boards as sheets
from app.hardware.code import Call, Code, Value, match_end, unwrap
from app.hardware.firmware import IN, OUT, SERVO, Interrupt, Program, Use
from app.hardware.machine import Machine
from app.hardware.rules import Found

UNO = "The board is not written down. On an Uno, Nano or Mega "
GUESS = " The board is not written down. Its libraries are for an ESP32; this counts for the first and most common one, not for the S2, S3 or C models."
_DRIVES = {"write", "pwm"}


def _words(name: str) -> Set[str]:
    """`MOTOR_LEFT_PIN` and `motorLeftPin` are both motor, left."""
    return {w for w in re.findall(r"[a-z]+|\d+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower())} - {"pin", "gpio", "io", "num", "number", "const", "k"}


def _direction(uses: List[Use]) -> str:
    """input, output, or nothing when it is both or unknown."""
    found = {OUT if u.role in _DRIVES or u.role == "mode" and u.detail == OUT else IN if u.role in ("read", "analog read", "interrupt") or u.role == "mode" and u.detail.startswith(IN) else "" for u in uses} - {""}
    return found.pop() if len(found) == 1 else ""


def _job(uses: List[Use]) -> str:
    part = next((u.detail for u in uses if u.role in ("part", "bus") and u.detail), "")
    return part or {IN: "an input", OUT: "an output"}.get(_direction(uses), "something else")


def _sure(program: Program) -> Tuple[str, str]:
    """(level, severity that replaces a high one) for facts that depend on the board."""
    return ("proven", "") if program.stated else ("likely", "medium" if program.classic else "low")


def _place(use: Use) -> str:
    return f"{use.file.rsplit('/', 1)[-1]}:{use.line}"


# ---- pins ----------------------------------------------------------------------------------------------------------------

_BUS_WORDS = {"sck", "miso", "mosi", "sclk", "clk", "scl", "sda", "cs", "dc", "rst", "reset", "spi", "i2c", "tx", "rx"}


def pin_conflicts(program: Program) -> Iterator[Found]:
    if program.kind == "library":
        return
    by_pin: Dict[Value, Dict[Tuple[str, ...], List[Use]]] = defaultdict(lambda: defaultdict(list))
    for use in program.uses:
        if use.pin is not None:
            by_pin[use.pin][use.names].append(use)
    own = {c.path for c in program.own}
    for pin, groups in by_pin.items():
        # Names that lead to each other mean the same thing, as in `const int lamp = LED_PIN`.
        jobs: List[Tuple[Set[str], List[Use]]] = []
        for names, uses in groups.items():
            same = next((j for j in jobs if j[0] & set(names)), None)
            if same:
                same[0].update(names)
                same[1].extend(uses)
            elif names:
                jobs.append((set(names), list(uses)))
        clashes = []
        for i, (_, uses) in enumerate(jobs):
            for _, more in jobs[i + 1 :]:
                a, b = _first_name(uses), _first_name(more)
                wa, wb = _words(a), _words(b)
                if wa <= wb or wb <= wa or wa & wb & _BUS_WORDS or not _together(program, [*uses, *more], {a, b}):
                    continue
                da, db = _direction(uses), _direction(more)
                fixed = any(u.role in ("part", "bus") for u in (*uses, *more))
                if da and db or fixed:
                    clashes.append((a, uses, b, more, da != db or fixed))
        if not clashes:
            continue
        sure = any(c[4] for c in clashes)
        a, uses, b, more, _ = next(c for c in clashes if c[4] == sure)
        late = max((u for u in (*uses, *more) if u.file in own), key=lambda u: (u in more, -u.line), default=None)
        others = [n for n in dict.fromkeys(n for c in clashes for n in (c[0], c[2])) if n not in (a, b)]
        if late:
            note = f"Pin {pin} is `{a}` ({_job(uses)}, {_place(uses[0])}) and also `{b}` ({_job(more)}, {_place(more[0])})" + (f", and {', '.join(f'`{n}`' for n in others[:6])} as well." if others else ".")
            also = tuple(f"{u.file}:{u.line}" for u in (uses[0], more[0]) if u is not late)
            yield Found("pin-conflict", late.file, late.line, note, f"{pin} {' '.join(sorted((a, b, *others)))}", "proven" if sure else "likely", "" if sure else "medium", also)
    yield from _fixed_wires(program, by_pin, own)


def _first_name(uses: List[Use]) -> str:
    return next((u.names[0] for u in uses if u.names), "")


def _together(program: Program, uses: List[Use], names: Set[str]) -> bool:
    """Are all these lines, and the constants behind them, in the same version of the program?"""
    wheres = [u.where for u in uses] + [c.where for n in names for c in program.scope.known.get(n, ())]
    return len(set(wheres)) == 1


def _fixed_wires(program: Program, by_pin: dict, own: Set[str]) -> Iterator[Found]:
    """Pins that a library takes without naming them: I2C, SPI and the serial port."""
    chip = program.chip
    if not chip:
        return
    wires: List[Tuple[object, str, Code, Call]] = []
    for code, call in program.calls:
        if code.where(call.line) or call.name != "begin":
            continue
        if call.owner == "Wire" and not call.args and chip in sheets.I2C and not program.has(r"\bWire\s*\.\s*(setPins|setSDA)\s*\("):
            wires += [(p, f"the I2C {w} wire, which `Wire.begin()` takes", code, call) for p, w in zip(sheets.I2C[chip], ("data", "clock"))]
        elif call.owner == "Serial" and chip == "atmega328":
            wires += [(p, f"the serial {w} wire to the computer, which `Serial.begin` takes", code, call) for p, w in zip(sheets.SERIAL[chip], ("receive", "send"))]
        elif call.owner == "SPI" and not call.args and chip in sheets.SPI:
            wires += [(p, f"the SPI {w} wire, which `SPI.begin()` takes", code, call) for p, w in zip(sheets.SPI[chip], ("data out", "data in", "clock"))]
    level, severity = _sure(program)
    for pin, what, _, call in wires:
        uses = [u for group in by_pin.get(pin, {}).values() for u in group if u.file in own and not u.where and u.role != "bus" and u.call is not call]
        if uses and _direction(uses) and not any(_words(n) & (_BUS_WORDS | {"ss"}) for u in uses for n in u.names):
            use = uses[0]
            yield Found("pin-conflict", use.file, use.line, f"Pin {pin} is used as {_job(uses)} here. It is also {what} in {call.file.rsplit('/', 1)[-1]}:{call.line}.", f"{pin} {what}", level, severity, (f"{call.file}:{call.line}",))


def pin_modes(program: Program) -> Iterator[Found]:
    if program.kind != "arduino" or not program.whole:
        return
    uses = program.uses
    if any(u.role == "mode" and u.pin is None for u in uses) or program.has(r"\bDDR[A-L]\b|\bgpio_config\s*\(|\bPORT\w*\.DIR|\bpinModeFast\b|\bfastPinMode\b|->\s*MODER\b|\bpinPeripheral\b"):
        return  # some pins are set up in a way that cannot be followed
    ready = {u.pin for u in uses if u.role in ("mode", "part", "bus")}
    own = {c.path for c in program.own}
    done = set()
    for use in uses:
        if use.role not in ("write", "read") or use.detail == "pulse" or use.pin is None or use.pin in ready | done or use.file not in own or use.where or use.call is None:
            continue
        mine = [u for u in uses if u.pin == use.pin]
        reads = any(u.role in ("read", "interrupt") for u in mine)
        writes = any(u.role == "write" for u in mine)
        if writes and reads or not writes and program.chip != "esp32" or not writes and not program.stated:
            continue  # writing first turns on the pull-up of an old Arduino, and there reading needs no set-up
        names = {n for u in mine for n in u.names}
        if any(_mentions(program, n) > sum(n in u.names for u in mine if u.call) + 1 for n in names) or names & {"LED_BUILTIN"}:
            continue  # it also goes somewhere that may set it up
        done.add(use.pin)
        title = f"`{use.names[0]}` (pin {use.pin})" if use.names else f"Pin {use.pin}"
        yield Found("pin-no-mode", use.file, use.line, f"{title} is {'written to' if writes else 'read'} here, and `pinMode` is called for other pins only." if ready else f"{title} is {'written to' if writes else 'read'} here, and `pinMode` is called nowhere.", str(use.names[:1] or use.pin))


def _mentions(program: Program, name: str) -> int:
    return program.words[name]


def pin_limits(program: Program) -> Iterator[Found]:
    """What the pins of this chip cannot do."""
    chip = program.chip
    own = {c.path for c in program.own}
    level, severity = _sure(program)
    said = set()
    guess = "" if program.stated else GUESS
    for use in program.uses:
        if use.file not in own or not isinstance(use.pin, int) or use.where:
            continue
        name = f"`{use.names[0]}` is pin {use.pin}" if use.names else f"This is pin {use.pin}"
        subject = f"{use.names[:1]} {use.pin}"
        if use.pin in sheets.INPUT_ONLY.get(chip, ()):
            if (use.role in _DRIVES or use.role == "mode" and use.detail == OUT or use.role == "part" and use.detail in ("servo motor", "light strip", "stepper motor", "infrared sender")) and (use.pin, OUT) not in said:
                said.add((use.pin, OUT))
                yield Found("pin-input-only", use.file, use.line, f"{name}, used as an output.{guess}", subject + OUT, level, severity)
            elif (use.role == "pull" or use.role == "mode" and "pull" in use.detail) and (use.pin, IN) not in said:
                said.add((use.pin, IN))
                yield Found("pin-input-only", use.file, use.line, f"{name}. It has no pull-up inside, so a button there gives random readings when it is open.{guess}", subject + IN, level, "medium" if level == "proven" else severity)
        if use.pin in sheets.FLASH.get(chip, ()) and (use.pin, "flash") not in said and use.role != "bus":
            said.add((use.pin, "flash"))
            some = use.pin in (9, 10)  # free on a few modules
            yield Found("pin-flash", use.file, use.line, f"{name}.{guess}" + (" A few modules leave 9 and 10 free: check yours." if some else ""), subject, "likely" if some else level, "medium" if some and level == "proven" else severity)
        why = sheets.STRAPPING.get(chip, {}).get(use.pin)
        words = {w for n in use.names for w in _words(n)}
        ordinary = use.pin == 2 and (words & {"led", "builtin", "lamp", "light", "status"} or not use.names) or use.pin == 0 and words & {"boot", "button", "btn", "key", "flash"}
        if why and not ordinary and use.role != "bus" and (use.pin, "strap") not in said:
            said.add((use.pin, "strap"))
            yield Found("pin-strapping", use.file, use.line, f"{name}. It {why}.", subject, level)


def pwm_pins(program: Program) -> Iterator[Found]:
    able = sheets.PWM.get(program.chip)
    if not able and not program.maybe_small:
        return
    own, said = {c.path for c in program.own}, set()
    for use in program.uses:
        call = use.call
        if use.role != "pwm" or not call or call.name != "analogWrite" or use.file not in own or use.where or use.pin in said:
            continue
        if len(call.args) > 1 and unwrap(call.args[1]) in ("0", "255", "LOW", "HIGH"):
            continue
        # Without a board only pins that dim neither on an Uno nor on a Nano or Mega would be sure, and there is none below 14.
        wrong = isinstance(use.pin, int) and (use.pin not in able if able else use.pin in (0, 1, 2, 4, 7, 8, 12))
        if wrong or able and isinstance(use.pin, str) and re.fullmatch(r"A[0-5]", use.pin):
            said.add(use.pin)
            name = f"`{use.names[0]}` is pin {use.pin}." if use.names else f"This is pin {use.pin}."
            yield Found("pwm-no-pin", use.file, use.line, name if able else f"{name} The board is not written down. On an Uno or Nano this pin cannot dim.", f"{use.names[:1]} {use.pin}", "proven" if program.stated else "likely", "" if able else "low")


_WIFI = r"\bWiFi\s*\.\s*(begin|softAP)\s*\(|\besp_wifi_start\s*\(|\besp_now_init\s*\(|\bWiFiManager\b"


def adc_with_wifi(program: Program) -> Iterator[Found]:
    pins = sheets.ADC2.get(program.chip, ())
    if not pins:
        return
    off = r"\bWiFi\s*\.\s*(?:mode\s*\(\s*WIFI_OFF|disconnect\s*\(\s*true)|\besp_wifi_stop\s*\("
    events = [(c, m, c.inside(m.start())) for c in program.codes for m in re.finditer(_WIFI + "|" + off, c.bare) if not c.where(c.line(m.start()))]
    starts = [(c, m) for c, m, _ in events if not re.match(off, m[0])]
    if not starts:
        return
    own, said = {c.path for c in program.own}, set()
    for use in program.uses:
        if use.role == "analog read" and use.pin in pins and use.file in own and not use.where and use.pin not in said and use.call and use.call.name != "touchRead":
            code = next(c for c in program.own if c.path == use.file)
            part = code.inside(use.call.at)
            prior = [(c, m) for c, m, p in events if p == part and c == code and m.start() < use.call.at]
            if not prior and part and part.name == "loop":
                prior = [(c, m) for c, m, p in events if p and p.name == "setup"]
            if prior and re.match(off, prior[-1][1][0]):
                continue
            if not prior and part and part.name == "setup":
                continue
            radio = prior[-1] if prior else starts[0]
            said.add(use.pin)
            name = f"`{use.names[0]}` is pin {use.pin}" if use.names else f"This is pin {use.pin}"
            yield Found("adc2-wifi", use.file, use.line, f"{name}, on the second converter. Check whether WiFi is on here. See {radio[0].path.rsplit('/', 1)[-1]}:{radio[0].line(radio[1].start())}.{'' if program.stated else GUESS}", f"{use.pin}", "likely", "medium")


# ---- interrupts --------------------------------------------------------------------------------------------------------------


def _written(name: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w.>])(?:\+\+|--)\s*{name}\b|(?<![\w.>]){name}\s*(?:\[[^\]]*\]\s*)?(?:=(?!=)|\+\+|--|[-+*/|&^%]=|<<=|>>=)", text))


def _handlers(program: Program) -> List[Interrupt]:
    seen, out = set(), []
    for i in program.interrupts:
        if i.part and (i.part.file, i.part.at) not in seen:
            seen.add((i.part.file, i.part.at))
            out.append(i)
    return out


def _reachable(program: Program, handler: Interrupt):
    pending = [(handler.code, handler.part)]
    seen = set()
    while pending:
        code, part = pending.pop()
        if part in seen:
            continue
        seen.add(part)
        yield code, part
        for call in code.calls:
            if not call.owner and part.at <= call.at < part.until and not code.where(call.line):
                targets = program.functions.get(call.name, ())
                if len(targets) == 1:
                    pending.append(targets[0])


def _protected(text: str, at: int) -> bool:
    for block in re.finditer(r"\bATOMIC_BLOCK\s*\([^()]*\)\s*\{", text[:at]):
        if match_end(text, block.end() - 1) > at:
            return True
    pairs = (
        (r"(?:noInterrupts|cli)\s*\(\s*\)", r"(?:interrupts|sei)\s*\("),
        (r"__disable_irq\s*\(\s*\)", r"__enable_irq\s*\("),
        (r"portENTER_CRITICAL\s*\(\s*(?P<lock>[^();]*?)\s*\)", r"portEXIT_CRITICAL\s*\(\s*(?P=lock)\s*\)"),
        (r"(?:\w+\s+)*(?P<saved>\w+)\s*=\s*SREG\s*;\s*cli\s*\(\s*\)", r"SREG\s*=\s*(?P=saved)\b"),
    )
    for start, end in pairs:
        for pair in re.finditer(rf"(?:^|[;{{}}])\s*{start}\s*;(?P<body>.*?)\b{end}", text, re.S):
            if pair.start("body") <= at < pair.end("body") and not re.search(r"\b(?:SREG\s*=|(?:interrupts|sei)\s*\()", text[pair.start("body") : at]):
                return True
    return False


def shared_variables(program: Program) -> Iterator[Found]:
    """Variables that an interrupt changes and the main program reads."""
    handlers = _handlers(program)
    if not handlers or any(c.python for c in program.own):
        return
    paths = [(i, c, p) for i in handlers for c, p in _reachable(program, i)]
    inside = {(p.file, p.at) for _, _, p in paths}
    own = {c.path for c in program.own}
    callers = defaultdict(list)
    for code in program.own:
        for call in code.calls:
            if not call.owner and call.name in program.functions and (part := code.inside(call.at)):
                callers[call.name].append(part.name == "ATOMIC_BLOCK" or _protected(code.bare[part.at : part.until], call.at - part.at))
    guarded = {name for name, sites in callers.items() if name not in ("loop", "setup") and len(program.functions[name]) == 1 and all(sites)}
    for i, writer, function in paths:
        body = writer.bare[function.at : function.until]
        words = set(re.findall(r"\w+", body))
        for g in {c.name: c for n in words & set(program.scope.known) for c in program.scope.known[n] if c.kind in ("variable", "array")}.values():
            kinds = {c.type for c in program.scope.known[g.name] if c.kind != "define"}
            if g.file not in own or len(kinds) != 1 or not _written(g.name, body) or program.scope.local(g.name, function, writer) or g.where:
                continue
            simple = re.fullmatch(r"(?:(?:static|volatile|unsigned|signed|IRAM_ATTR|DRAM_ATTR|RTC_DATA_ATTR)\s+)*(?:int|unsigned|long|short|char|bool|boolean|byte|word|float|double|size_t|(?:long\s+)+(?:int)?|u?int\d+_t)(?:\s+(?:int|long))*", g.type)
            readers = []
            for code in program.codes:
                for part in code.parts if g.name in code.words else ():
                    text = code.bare[part.at : part.until]
                    if part.name != "ATOMIC_BLOCK" and (part.file, part.at) not in inside and code.path in own and not program.scope.local(g.name, part, code):
                        for m in re.finditer(rf"(?<![\w.>]){g.name}\b(?!\s*=(?!=))", text):
                            if "volatile" not in g.type or not (_protected(text, m.start()) or part.name in guarded):
                                readers.append((code, part, code.line(part.at + m.start())))
                                break
            if not simple or not readers:
                continue
            code, part, line = readers[0]
            level = "likely" if function != i.part or part.name != "loop" or code.where(line) else "proven"
            if "volatile" not in g.type:
                yield Found("isr-not-volatile", g.file, g.line, f"`{g.name}` is changed in the interrupt handler `{i.handler}` ({i.part.file.rsplit('/', 1)[-1]}:{i.part.start}) and read in `{part.name}` (line {line}).", g.name, level, also=(f"{code.path}:{line}",))
            elif not re.search(r"\b(char|byte|bool|boolean|u?int8_t)\b", g.type) and (program.small or program.maybe_small) and g.kind == "variable":
                kind = re.sub(r"\b(volatile|static)\s+", "", g.type)
                said = f"`{g.name}` is a `{kind}`. The handler `{i.handler}` can change it. Check that interrupts are off for this read."
                yield Found("isr-torn-read", code.path, line, said if program.small else f"{said} This applies to an Uno, Nano or Mega.", g.name, "likely", "" if program.small else "low")


_SLOW = [
    (r"(?<![\w.>])delay\s*\(", "`delay()` waits", "high"), (r"\bSerial\d?\s*\.\s*(print\w*|write|flush)\s*\(", "`Serial` is written to", "medium"), (r"(?<![\w.>])(malloc|calloc|realloc|free)\s*\(|\bnew\s+\w", "memory is asked for", "medium"),
    (r"\bString\s*\(|\bString\s+\w+\s*[=;]", "a `String` is built, which asks for memory", "medium"), (r"\bWire\d?\s*\.\s*(endTransmission|requestFrom)\s*\(", "the I2C bus is used", "high"), (r"(?<![\w.>])pulseIn(?:Long)?\s*\(", "The pulse measurement waits", "high"),
]  # fmt: skip


def slow_handlers(program: Program) -> Iterator[Found]:
    own = {c.path for c in program.own}
    for i in _handlers(program):
        if i.part.file not in own:
            continue
        if i.code.python:
            m = re.search(r"\b(?:u?time\s*\.\s*)?sleep(_ms)?\s*\(", i.code.bare[i.part.at : i.part.until])
            if m and program.kind == "micropython":
                line = i.code.line(i.part.at + m.start())
                yield Found("isr-slow", i.part.file, line, f"The handler `{i.part.name}` sleeps.", i.part.name, "proven", "medium")
            continue
        for code, part in _reachable(program, i):
            through = part.name if part != i.part else ""
            for pattern, what, severity in _SLOW:
                m = next((m for m in re.finditer(pattern, code.bare[part.at : part.until]) if not code.where(code.line(part.at + m.start()))), None)
                if m and not (severity != "high" and re.search(r"\bvoid\s+\w*(panic|fault|crash)", code.bare[code.offset(part.start) : part.at])):
                    line = code.line(part.at + m.start())
                    yield Found("isr-slow", part.file, line, f"{what[0].upper()}{what[1:]} in the interrupt handler `{i.handler}`{f', through `{through}`' if through else ''}.", f"{i.handler} {what}", "likely" if through else "proven", severity)


# ---- time ------------------------------------------------------------------------------------------------------------------------


def long_pauses(program: Program) -> Iterator[Found]:
    found, loop = program.body("loop"), program.loop
    if program.kind != "arduino" or not found or not loop:
        return
    code, part = found
    longest = max((d for d in loop["delays"] if d["always"]), key=lambda d: d["ms"], default=None)
    if not longest or longest["ms"] < 500:
        return
    for use in program.uses:
        if use.role == "read" and use.detail != "pulse" and use.call and use.file == code.path and part.at <= use.call.at < part.until:
            name = f"`{use.names[0]}`" if use.names else f"pin {use.pin}" if use.pin is not None else "a pin"
            yield Found("long-delay", code.path, longest["line"], f"The loop stands still for {longest['ms']:g} ms here and looks at {name} once per round, in line {use.line}.", f"{name}", "proven", also=(f"{code.path}:{use.line}",))
            return


def clock(program: Program) -> Iterator[Found]:
    small = program.small
    ints = {c.name for x in program.own if not x.python for c in x.globals if re.fullmatch(r"(?:static\s+|volatile\s+|signed\s+)*(int|short|int16_t)", c.type)}
    for code in program.own:
        if code.python or "millis" not in code.bare and "micros" not in code.bare:
            continue
        for m in re.finditer(r"(?:\b(int|short|int16_t)\s+)?(?<![\w.>])(\w+)\s*=\s*(?:millis|micros)\s*\(\s*\)\s*;", code.bare):
            part = code.inside(m.start())
            before = code.bare[max(0, m.start() - 12) : m.start()]
            if (m[1] and not re.search(r"\b(unsigned|long)\s*$", before) or not m[1] and m[2] in ints and not (part and program.scope.local(m[2], part, code))) and (small or program.maybe_small):
                line = code.line(m.start(2))
                yield Found("millis-int", code.path, line, f"`{m[2]}` is an `{m[1] or 'int'}`." if small else f"`{m[2]}` is an `{m[1] or 'int'}`. {UNO}it ends at 32,767.", m[2], "proven" if program.stated else "likely", "" if small else "medium")
        side = r"[A-Za-z_][\w.]*(?:\[\w+\])?\s*\+\s*[A-Za-z_\d][\w.]*(?:\[\w+\])?(?:\s*\*\s*\w+)?"
        for m in re.finditer(rf"\bmillis\s*\(\s*\)\s*>=?\s*\(?\s*({side})\s*(?=\)|&&|\|\||;)|[(&|]\s*\(?\s*({side})\s*\)?\s*<=?\s*millis\s*\(\s*\)\s*(?=\)|&&|\|\||;)", code.bare):
            line = code.line(m.start())
            text = " ".join((m[1] or m[2]).split())
            yield Found("millis-compare", code.path, line, f"`{text}` is compared with the clock itself.", text)


def waits(program: Program) -> Iterator[Found]:
    until = re.compile(r"!\s*[\w.\[\]]+(?:\.|->)(?:available|connected|isConnected)\s*\(\s*\)|(?:\.|->)available\s*\(\s*\)\s*(?:==\s*0|<\s*\w+|<=\s*0)|\bWiFi\s*\.\s*status\s*\(\s*\)\s*!=\s*WL_CONNECTED|\bWiFi\s*\.\s*waitForConnectResult|!\s*digitalRead\s*\([^()]*\)|\bdigitalRead\s*\([^()]*\)\s*[!=]=\s*\w+|!\s*[\w.]+\.begin\s*\(")
    for code in program.own:
        if code.python:
            for m in re.finditer(r"(?m)^([ \t]*)while\s+not\s+([\w.]+\.(?:isconnected|is_connected|connected))\(\)\s*:[ \t]*([^\n]*)((?:\n\1[ \t]+[^\n]*)*)", code.bare):
                if not re.search(r"\b(break|return|raise|timeout|ticks_\w+|reset|\w+\s*[+-]=)\b", m[3] + m[4]):
                    yield Found("endless-wait", code.path, code.line(m.start() + len(m[1])), f"It waits for `{m[2]}()`.", m[2], "likely")
            continue
        for m in re.finditer(r"\bwhile\s*\(", code.bare):
            end = match_end(code.bare, m.end() - 1)
            condition = code.bare[m.end() : end] if end > 0 else ""
            if not until.search(condition) or re.search(r"&&|millis|micros|--|\+\+|timeout|retr|tries|count", condition, re.I):
                continue
            after = re.match(r"\s*", code.bare[end + 1 :])
            start = end + 1 + after.end()
            stop = match_end(code.bare, start) if code.bare[start : start + 1] == "{" else code.bare.find(";", start)
            body = code.bare[start : stop + 1]
            left = re.sub(r"\b(?:delay|delayMicroseconds|vTaskDelay|yield|digitalWrite|Serial\w*\s*\.\s*print\w*|\w+\s*\.\s*print\w*|F|pdMS_TO_TICKS)\s*(?=\()|\s|[(){};]|\"[^\"]*\"|'[^']*'|\w+|[!,./%*+-]", "", body)
            busy = re.search(r"\b(break|return|goto|restart|reset|millis|micros|timeout|if|for)\b|\+\+|--|[-+]=|(?<![=!<>])=(?!=)", body)
            others = set(re.findall(r"\b(\w+)\s*\(", body)) - {"delay", "delayMicroseconds", "vTaskDelay", "yield", "digitalWrite", "print", "println", "printf", "F", "pdMS_TO_TICKS", "wdt_reset", "esp_task_wdt_reset", "wdtFeed", "feed"}
            if not busy and not others and not left:
                yield Found("endless-wait", code.path, code.line(m.start()), f"It waits as long as `{' '.join(code.text[m.end() : end].split())[:80]}`.", " ".join(condition.split())[:80], "likely")


def echoes(program: Program) -> Iterator[Found]:
    for code in program.own:
        for call in code.calls:
            if call.name in ("pulseIn", "pulseInLong") and len(call.args) == 2 and not call.owner and not code.python:
                yield Found("pulse-no-timeout", code.path, call.line, f"`{call.name}({', '.join(call.args)})` has no third value.", ", ".join(call.args))


# ---- numbers -----------------------------------------------------------------------------------------------------------------------


def numbers(program: Program) -> Iterator[Found]:
    for code in program.own:
        if code.python:
            continue
        for m in re.finditer(r"(?<![\w.])(\d+)\s*/\s*(\d+)(?![\w.])", code.bare):
            before = code.bare[: m.start()].rstrip()[-1:]
            line = code.line(m.start())
            if 0 < int(m[1]) < int(m[2]) and before not in ("*", "/", "%", ".", ")") and not re.match(r"\s*#\s*(if|elif|include)", code.source.lines[line - 1]):
                yield Found("integer-division", code.path, line, f"`{m[0]}` is 0 in C, not {int(m[1]) / int(m[2]):.3g}.", m[0])
        for m in re.finditer(r"\banalogRead\s*\([^()]*\)\s*/\s*(1023|1024|4095|4096)(?![\w.])", code.bare):
            before = code.bare[: m.start()].rstrip()
            if before[-1:] not in ("*", "/", ")", "."):
                shown = code.text[m.start() : m.end()]
                yield Found("integer-division", code.path, code.line(m.start()), f"`{shown}` is 0 for almost every reading, because the reading is smaller than the number it is divided by.", shown)
        if not (program.small or program.maybe_small):
            continue
        for m in re.finditer(r"(?<![\w.*/)])(?<![*/)]\s)(\d+[uUlL]*(?:\s*\*\s*\d+[uUlL]*(?![\w.]))+)", code.bare):
            total, broke = 1, False
            for k, piece in enumerate(re.split(r"\s*\*\s*", m[1])):
                digits, suffix = re.match(r"(\d+)(\w*)", piece).groups()
                if suffix or int(digits) > 32767:
                    break  # from here on the rest is worked out with 32 bits
                total *= int(digits)
                if k and total > 32767:
                    broke = True
                    break
            follows = code.bare[m.end() : m.end() + 2]
            line = code.line(m.start())
            if broke and not re.match(r"\s*\.", follows) and not code.where(line):
                wrapped = (total + 32768) % 65536 - 32768
                yield Found("int-overflow", code.path, line, f"`{m[1]}` is {total:,}, and comes out as {wrapped:,}." if program.small else f"`{m[1]}` is {total:,}. {UNO}it comes out as {wrapped:,}.", m[1], "proven" if program.stated else "likely", "" if program.small else "medium")


# ---- the serial port ----------------------------------------------------------------------------------------------------------------------


def serial(program: Program) -> Iterator[Found]:
    if program.kind != "arduino" or not program.whole:
        return
    opened = [s for s in program.serial if s["port"] == "Serial"]
    if not program.body("setup"):
        return
    if not opened and not program.has(r"\bSerial\s*\.\s*(begin|end)\b|\bdefine\s+Serial\b|&\s*Serial\b|\bSerial\s*[,)]"):
        for code in program.own:
            first = next((c for c in code.calls if c.owner == "Serial" and c.name in ("print", "println", "printf", "write", "read", "parseInt") and not code.where(c.line)), None)
            if first:
                known = program.chip in sheets.REAL_UART
                yield Found("serial-no-begin", code.path, first.line, "`Serial` is used here, and `Serial.begin` is called nowhere.", "Serial", "proven" if known else "likely", "" if known or not program.boards else "low")
                break
    if program.monitor and program.chip in sheets.REAL_UART and opened:
        speed, same, source = program.monitor
        speeds = {s["baud"] for s in opened}
        if same and len(speeds) == 1 and None not in speeds and not opened[0]["where"]:
            baud = speeds.pop()
            if speed and speed != baud:
                line = next((i for i, x in enumerate(source.lines, 1) if re.match(r"\s*monitor_speed\b", x)), 1)
                yield Found("serial-baud", source.path, line, f"The monitor listens at {speed}, and the program sends at {baud} ({opened[0]['file'].rsplit('/', 1)[-1]}:{opened[0]['line']}).", "monitor_speed", also=(f"{opened[0]['file']}:{opened[0]['line']}",))
            elif not speed and baud != 9600:
                yield Found("serial-baud", opened[0]["file"], opened[0]["line"], f"The program sends at {baud}. platformio.ini has no `monitor_speed`, so `pio device monitor` listens at 9600.", "monitor_speed", severity="low")


_FAKE = re.compile(r"(?i)your|ssid|pass|wi-?fi|network|key|secret|test|demo|default|enter|insert|change|user|here|name|example|sample|placeholder|xxx|\*\*|\.\.\.|<|1234|0000|abc|esp32|arduino|foo|bar\b|dummy|none|null|token|config|1a2b|\$\{|%s|^[0-9a-f]{16,}$")


def passwords(program: Program) -> Iterator[Found]:
    """A WiFi password that looks real. Eight characters are the least WPA allows."""
    for code in program.own:
        found = [(m.start(), m[2]) for m in re.finditer(r"(?i)\b(?:\w*(?:pass(?:word|wd|phrase)?|psk)\w*)\s*(?:\[\w*\])?\s*(=|\s)\s*[bu]?\"([^\"\n]{8,64})\"", code.text)]
        found += [(c.at, c.args[1].strip('"')) for c in code.calls if c.owner in ("WiFi", "wlan", "sta") and c.name in ("begin", "connect") and len(c.args) > 1 and re.fullmatch(r"\"[^\"]{8,64}\"", c.args[1])]
        for at, value in found:
            if not _FAKE.search(value) and not re.search(r"[\s:/]", value) and len(set(value)) > 4:
                line = code.line(at)
                named = code.source.lines[line - 1].split("=")[0].strip()[:60] if "=" in code.source.lines[line - 1] else "password"
                if not re.search(r"(?i)hex|hash|sha|md5|ident", named):
                    yield Found("wifi-password", code.path, line, "It is not shown here again.", named, "likely", "low" if re.search(r"(^|/)examples?/", code.path) else "", hide=True)


# ---- things that move --------------------------------------------------------------------------------------------------------------------------

_MOTOR = {"motor", "mot", "esc", "drive", "wheel", "propeller", "thruster"}
_HEARS = r"\b(?:Serial\w*|SerialBT|BTSerial|bluetooth|bt|client|udp|Udp|radio)\s*\.\s*(?:read\w*|parse\w*|available)\s*\(|\bonReceive\s*\(|\besp_now_register_recv_cb\s*\(|\bonWsEvent\b|\bserver\s*\.\s*(?:on|handleClient)\s*\("


def _off(call: Call) -> bool:
    return bool(call.args and unwrap(call.args[-1]) in ("0", "LOW", "false", "RELEASE"))


def _statement(code: Code, call: Call):
    at = len(code.source.text[:call.at].encode())
    node = code.source.root.descendant_for_byte_range(at, at)
    while node and node.type != "expression_statement":
        node = node.parent
    return node


def _timeout_pins(program: Program, motor_pins=None) -> Set[Value]:
    """Follow unconditional calls from loop, keeping the writes for each timeout together."""
    off = {}
    for u in program.uses:
        if not u.call or u.role not in _DRIVES or not _off(u.call):
            continue
        if motor_pins is None:
            if u.pin is None:
                continue
        elif u.pin not in motor_pins and not any(_words(n) & _MOTOR for n in u.names):
            continue
        off[u.file, u.call.at] = u.pin
    clock = r"\b(?:millis|micros|esp_timer_get_time|xTaskGetTickCount)\s*\(\s*\)"
    pending = [("loop", None)]
    seen, stops = set(), defaultdict(set)
    while pending:
        name, timeout = pending.pop()
        functions = program.functions.get(name, ())
        if (name, timeout) in seen or len(functions) != 1:
            continue
        seen.add((name, timeout))
        code, part = functions[0]
        for call in code.calls:
            if not part.at < call.at < part.until or (call.owner and motor_pins is None):
                continue
            if (code.path, call.at) not in off and call.name not in program.functions:
                continue
            before = code.bare[part.at : call.at]
            if re.search(r"\b(?:return|goto)\b", before):
                continue
            node = _statement(code, call)
            if not node or not node.named_children or node.named_children[0].type != "call_expression":
                continue
            block = node.parent
            if block.type == "compound_statement":
                block = block.parent
            key = timeout
            if block.type == "if_statement" and block.parent.parent.type == "function_definition" and not timeout:
                condition = code.source.of(block.child_by_field_name("condition"))
                times = re.findall(rf"\b(\w+)\s*=\s*{clock}\s*;", before)
                sources = "|".join([clock, *(rf"\b{x}\b" for x in times)])
                if not re.search(rf"(?:{sources})\s*\)?\s*-\s*\w+\s*\)?\s*>", condition) or re.search(_HEARS, condition):
                    continue
                key = (code.path, block.start_byte)
            elif block.type != "function_definition":
                continue
            if key and (code.path, call.at) in off:
                stops[key].add(off[code.path, call.at])
            elif call.name in program.functions:
                pending.append((call.name, key))
    pins = set().union(*stops.values())
    if pins and motor_pins is None:
        for motor in Machine(program).motors:
            if motor.how not in ("bridge", "direction"):
                continue
            pair = {motor.pins.get("a"), motor.pins.get("b")}
            if motor.throttle in pins or any(pair <= group for group in stops.values()):
                pins.update(motor.pins.values())
    return pins


def _stops(program: Program, drive: Use) -> bool:
    if drive.pin is None or drive.role == "mode":
        return False
    code = next(c for c in program.own if c.path == drive.file)
    part = code.inside(drive.call.at)
    start = _statement(code, drive.call)
    if not part or not start:
        return False
    blocks = set()
    while start:
        if start.type == "compound_statement":
            blocks.add(start)
        start = start.parent
    stops = {(u.file, u.call.at) for u in program.uses if u.call and u.pin == drive.pin and u.role == drive.role and _off(u.call)}
    for call in code.calls:
        if not drive.call.at < call.at < part.until:
            continue
        if (code.path, call.at) not in stops:
            helpers = program.functions.get(call.name, ())
            if call.owner or len(helpers) != 1:
                continue
            helper, body = helpers[0]
            if not any(body.at <= x.at < body.until and (helper.path, x.at) in stops and (stmt := _statement(helper, x)) and stmt.parent.parent.type == "function_definition" for x in helper.calls):
                continue
        end = _statement(code, call)
        if not end or re.search(r"\b(return|break|continue|goto)\b", code.bare[drive.call.end : call.at]):
            continue
        if end.parent in blocks:
            return True
    return False


def moving(program: Program) -> Iterator[Found]:
    if program.kind != "arduino" or not program.whole:
        return
    own = {c.path for c in program.own}
    pins = {u.pin for u in program.uses if u.pin is not None and u.file in own and any(_words(n) & _MOTOR for n in u.names)}
    drives = [u for u in program.uses if u.role in _DRIVES and u.call and u.pin in pins and u.file in own and not _off(u.call)]
    if not drives and any(u.role == "pwm" and u.pin is None and u.call and not _off(u.call) for u in program.uses):
        drives = [u for u in program.uses if u.role == "mode" and u.detail == OUT and u.pin in pins and u.file in own]
    if not drives:
        kinds = {n for n, k in program.made.items() if k in ("AF_DCMotor", "AccelStepper", "Adafruit_DCMotor", "L298N", "DRV8833", "ESP32MotorControl")}
        drives = [Use(None, (), "pwm", "", c.path, x.line, (), x) for c in program.own for x in c.calls if x.owner in kinds and x.name in ("run", "setSpeed", "forward", "runSpeed") and not _off(x)]
    hears = next(((c, m) for c in program.own for m in re.finditer(_HEARS, c.bare)), None)
    stopped = _timeout_pins(program) if hears and drives else set()
    drive = next((u for u in drives if u.pin not in stopped and not _stops(program, u)), None) if hears else None
    if not drive:
        # Constructor arguments can leave the motor pin names known but their numbers unknown.
        unknown = next((u for u in program.uses if u.pin is None and u.file in own and u.role in _DRIVES
                        and u.call and not _off(u.call) and any(_words(n) & _MOTOR for n in u.names)), None)
        if unknown and not hears:
            ports = [re.escape(n) for n, kind in program.made.items() if kind == "SoftwareSerial"]
            if ports:
                serial = rf"\b(?:{'|'.join(ports)})\s*\.\s*(?:read\w*|parse\w*|available)\s*\("
                hears = next(((c, m) for c in program.own for m in re.finditer(serial, c.bare)), None)
        if unknown and hears and not _timeout_pins(program, pins):
            drive = unknown
    if drive:
        code, m = hears
        yield Found("motor-no-stop", drive.file, drive.line, f"Commands come in at {code.path.rsplit('/', 1)[-1]}:{code.line(m.start())}. Check that this motor stops if they stop arriving.", "motor", "opinion", also=(f"{code.path}:{code.line(m.start())}",))
    for code in program.own:
        for call in code.calls:
            servo = program.made.get(call.owner) in SERVO and call.name in ("write", "writeMicroseconds")
            motor = call.name in ("analogWrite", "ledcWrite") and len(call.args) > 1 and any(w & _MOTOR for w in [_words(call.args[0])])
            if not (servo and call.args or motor):
                continue
            text = unwrap(call.args[-1])
            part = code.inside(call.at)
            body = code.bare[part.at : call.at] if part else ""
            raw = r"\b\w+\s*\.\s*(?:parseInt|parseFloat|toInt|toFloat)\s*\(|\bato[if]\s*\("
            straight = re.match(raw, text) or re.fullmatch(r"\w+", text) and re.search(rf"\b{re.escape(text)}\s*=\s*(?:{raw})", body)
            taken = re.search(r"\b(\w+)\s*\.\s*to(?:Int|Float)\s*\(", text if straight is None or "(" in text else body[body.rfind(text) :]) if straight else None
            if taken and re.search(rf"\b{taken[1]}\s*[!=]=", body):
                continue  # only certain answers get this far
            if straight and not re.search(r"\b(constrain|map|min|max|clamp)\s*\(|\b" + re.escape(text if re.fullmatch(r"\w+", text) else "#") + r"\s*[<>]", body.replace("\n", " ") + text):
                yield Found("motor-no-limit", code.path, call.line, f"`{text}` comes from outside and is not limited before `{call.owner + '.' if call.owner else ''}{call.name}`.", text, "opinion")


CHECKS = [pin_conflicts, pin_modes, pin_limits, pwm_pins, adc_with_wifi, shared_variables, slow_handlers, long_pauses, clock, waits, echoes, numbers, serial, passwords, moving]


def check(program: Program) -> List[Found]:
    return [mark for look in CHECKS for mark in look(program)]
