"""Runs the old and the new version of a function side by side on the same inputs and shows the first input they disagree on."""

import copy
import random
import re
import sys
import time
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from app.proof import library
from app.proof.ir import Function, Module, Param, walk
from app.proof.machine import CRASHES, Machine, Outcome
from app.proof.values import LANGUAGES_WITH_CHARS, Bag, Char, Closure, Map, Native, Opaque, Shared, Struct, World, brief, key_of, same, show, uses_unknown

TRIES = 240
SECONDS = 2.5  # for one function
_NUMBER = re.compile(r"\b(int|integer|long|short|number|bigint|i8|i16|i32|i64|i128|isize|u8|u16|u32|u64|usize|u128|uint\d*|int\d+|size_t|unsigned|Int|Integer|Long|byte)\b")
_REAL = re.compile(r"\b(float|double|f32|f64|float32|float64|decimal|Decimal|Double|Float|BigDecimal)\b")
_TEXT = re.compile(r"\b(str|string|String|char\s*\*|AnyStr|Text|CharSequence)\b|&str")
_BOOL = re.compile(r"\b(bool|boolean|Boolean|Bool)\b")
_ONE_CHAR = re.compile(r"^(char|Character|rune|Char)$")
_LIST = re.compile(r"^(&\s*)?(mut\s+)?(const\s+)?(std::)?(List|list|Sequence|Iterable|Collection|Array|ArrayList|MutableList|Vec|vector|IEnumerable|IList|Iterator|tuple|Tuple|Deque|Queue|ReadonlyArray)\b\s*[<\[]|\[\]|^\[|^(list|List|Array|tuple|array)$")
_SET = re.compile(r"^(&\s*)?(const\s+)?(std::)?(Set|set|HashSet|BTreeSet|TreeSet|frozenset|unordered_set)\b")
_MAP = re.compile(r"^(&\s*)?(const\s+)?(std::)?(Dict|dict|Map|HashMap|BTreeMap|Mapping|Record|map|unordered_map|TreeMap|Dictionary|IDictionary)\b")
_MAYBE = re.compile(r"\bOptional\b|\bNone\b|\bnull\b|\bundefined\b|\?$|^Option<|\bnil\b")
WORDS = ["", "a", "b", "ab", "abc", "A", "Hello", "hello world", " ", "x y", "0", "1", "12", "-3", "3.5", "aba", "a,b", "a.b", "user@example.com", "é", "aa", "()", "[a]", "a_b", "A b C", "(()())", "03-11-2000", "2024-02-30", "12:30", "1/2", "6/3", "file.txt", "notes.dll", "10.0.0.1", "-1", "1,5", "zero one", "AbCd", "racecar", "\ta  b\n", "ß", "²3", "ÉA"]


class Tried(NamedTuple):
    args: list
    this: Any
    seed: int


class Verdict(NamedTuple):
    kind: str  # same, crash, endless, answer, effect, asks or unclear
    level: str  # proven, likely or none
    tried: int
    before: str = ""
    after: str = ""
    given: str = ""
    error: str = ""
    line: int = 0
    assumed: Tuple[str, ...] = ()
    reached: Tuple[int, ...] = ()
    why: str = ""


def _constants(functions: List[Function]) -> Tuple[List[int], List[str], List[float]]:
    whole, texts, real = [], [], []
    for f in functions:
        for x in walk(f.body):
            if x[0] == "const":
                v = x[2]
                if type(v) is int and abs(v) < 10**7:
                    whole += [v, v - 1, v + 1]
                elif type(v) is float:
                    real += [v, v - 0.5, v + 0.5]
                elif isinstance(v, str) and 0 < len(v) < 40:
                    texts.append(v)
            elif x[0] == "char" and x[2] < 0x110000:
                texts.append(chr(x[2]))
    return whole or [0], texts, real


class Inputs:
    """Makes arguments that suit the declared types, the way the code uses them, and the numbers and texts it mentions."""

    def __init__(self, functions: List[Function], language: str, seed: int = 5):
        self.random = random.Random(seed)
        self.language = language
        self.whole, self.texts, self.real = _constants(functions)
        self.uses = _uses(functions)

    def number(self) -> int:
        r = self.random
        return r.choice(self.whole) if r.random() < 0.55 else r.choice((0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 12, 15, 16, 25, 27, 30, 49, 60, 64, 100, 101, 125, 256, 1000, -1, -2, -5, -8, -10, -27, -45))

    def text(self) -> str:
        r, roll = self.random, self.random.random()
        if self.texts and roll < 0.35:
            return r.choice(self.texts)
        if self.texts and roll < 0.6:
            return "".join(r.choice(self.texts + ["a", "b", "1", " "]) for _ in range(r.randint(2, 6)))
        if roll < 0.85:
            return r.choice(WORDS)
        return "".join(r.choice("aabcAZ019 ._-") for _ in range(r.randint(1, 9)))

    def items(self, make, most: int = 6) -> list:
        size = self.random.choice((0, 1, 2, 2, 3, 3, 4, 5, most))
        near = [n for n in self.whole if 5 < n <= 300]
        if near and self.random.random() < 0.12:  # the code speaks of such a number, and it may mean a length
            size = self.random.choice(near)
        out = [make() for _ in range(size)]
        if size > 2 and self.random.random() < 0.3:
            out[-1] = copy.deepcopy(out[0])  # repeated values matter to many functions
        if size > 1 and self.random.random() < 0.25 and (all(type(x) in (int, float) for x in out) or all(type(x) is str for x in out)):
            out.sort()
        return out

    def of(self, kind: str, name: str, world: World, depth: int = 0) -> Any:
        kind = kind.strip().removeprefix("const ").strip()
        if _MAYBE.search(kind) and self.random.random() < 0.15:
            return None
        kind = re.sub(r"^Optional\[(.*)\]$|^Option<(.*)>$|^(.*?)\s*\|\s*(None|null|undefined)$|^(.*)\?$", lambda m: next(g for g in m.groups() if g is not None), kind)
        kind = re.sub(r"^&\s*('\w+\s+)?(mut\s+)?|\s*&$", "", kind)
        if depth > 3:
            return Opaque(name, world)
        if _MAP.search(kind):
            inner = _split(kind)
            key, value = (inner + ["str", "int"])[:2] if len(inner) == 2 else ("str", "int")
            if kind.startswith("map["):
                key, value = re.match(r"map\[([^\]]*)\](.*)", kind).groups()
            return Map({library.hashable(self.of(key, "key", world, depth + 1)): self.of(value, f"{name}.value", world, depth + 1) for _ in range(self.random.choice((0, 1, 2, 3)))})
        if _SET.search(kind):
            return Bag.of(self.items(lambda: self.of((_split(kind) or ["int"])[0], f"{name}[i]", world, depth + 1), 4))
        if _LIST.search(kind) or kind.endswith("[]") and not kind.startswith("char*"):
            inner = _split(kind)
            one = re.sub(r"^\[\w*\]|\[\]$", "", kind) if "[]" in kind or re.match(r"\[\w*\]", kind) else (inner or [""])[0]
            if kind.lower().startswith("tuple") and len(inner) > 1 and inner[-1] != "...":
                return tuple(self.of(k, f"{name}[{i}]", world, depth + 1) for i, k in enumerate(inner))
            made = self.items(lambda: self.of(one, f"{name}[{self.random.randint(0, 3)}]", world, depth + 1) if one else self.guess("item", world))
            return tuple(made) if kind.lower().startswith("tuple") else made
        if _ONE_CHAR.search(kind) and self.language in LANGUAGES_WITH_CHARS:
            return Char(ord((self.text() or "a")[0]))
        if _REAL.search(kind):
            return float(self.random.choice(self.real)) if self.real and self.random.random() < 0.4 else self.random.choice((0.0, 0.5, 1.0, 1.5, 2.25, 10.0, -1.0, -2.5, 99.9, 100.0)) + (self.number() if self.random.random() < 0.3 else 0)
        if _BOOL.search(kind):
            return self.random.random() < 0.5
        if _TEXT.search(kind):
            return self.text()
        if _NUMBER.search(kind):
            value = self.number()
            return abs(value) if re.match(r"u(int|\d|size)|size_t|unsigned", kind) else value
        if kind in ("", "any", "Any", "object", "Object", "interface{}", "unknown", "auto", "var") or re.fullmatch(r"[A-Z]", kind):
            return self.guess(name, world) if kind in ("", "any", "Any", "auto", "var") or re.fullmatch(r"[A-Z]", kind) else Opaque(name, world)
        return Opaque(name, world)

    def guess(self, name: str, world: World) -> Any:
        """No type is written down, so what the code does with it decides."""
        uses, r = self.uses.get(name, set()), self.random
        if "field" in uses and r.random() < 0.9:
            return Opaque(name, world)
        if re.fullmatch(r"(db|session|client|conn(ection)?|repo(sitory)?|service|request|req|res|response|ctx|context|store|cache|user|self|manager|api|logger|cursor|engine|app|config|settings)", name):
            return Opaque(name, world)
        options = []
        if "list" in uses or "walk" in uses or "index" in uses:
            options += ["numbers", "numbers", "words", "text"] if "list" not in uses else ["numbers", "numbers", "words", "nested"]
        if "text" in uses:
            options += ["text"] * 4
        if "number" in uses:
            options += ["number"] * 4
        if "map" in uses:
            options += ["map"] * 3
        if "call" in uses:
            return Opaque(name, world)
        if not options:
            options = ["number", "text", "unknown", "unknown"] if name != "item" else ["number", "number", "text"]
        pick = r.choice(options) if r.random() < 0.85 or name == "item" else "unknown"
        if pick == "number":
            return self.number() if r.random() < 0.8 or not self.real else r.choice(self.real)
        if pick == "text":
            return self.text()
        if pick == "numbers":
            return self.items(self.number)
        if pick == "words":
            return self.items(self.text)
        if pick == "nested":
            return self.items(lambda: self.items(self.number, 4), 3)
        if pick == "map":
            return Map({self.text(): self.number() for _ in range(r.randint(0, 3))})
        return Opaque(name, world)


def _split(kind: str) -> List[str]:
    """What is between the outer brackets of a type: `Dict[str, List[int]]` gives `str` and `List[int]`."""
    m = re.search(r"[<\[(](.*)[>\])]", kind, re.S)
    if not m:
        return []
    parts, depth, item = [], 0, ""
    for c in m[1]:
        depth += (c in "<[(") - (c in ">])")
        if c == "," and not depth:
            parts.append(item.strip())
            item = ""
        else:
            item += c
    return [p for p in [*parts, item.strip()] if p]


_TEXT_METHODS = {"lower", "upper", "strip", "split", "startswith", "endswith", "trim", "toLowerCase", "toUpperCase", "charAt", "charCodeAt", "replace", "startsWith", "endsWith", "padStart", "encode", "isdigit", "isalpha", "splitlines", "lstrip", "rstrip", "downcase", "upcase", "chars", "match", "substring"}
_LIST_METHODS = {"append", "extend", "sort", "push", "pop", "map", "filter", "reduce", "forEach", "slice", "concat", "every", "some", "shift", "unshift", "splice", "insert", "sum", "each"}
_MAP_METHODS = {"items", "keys", "values", "setdefault", "update"}


def _uses(functions: List[Function]) -> Dict[str, set]:
    found: Dict[str, set] = {}

    def note(x: Any, use: str) -> None:
        if isinstance(x, tuple) and x and x[0] == "var":
            found.setdefault(x[2], set()).add(use)

    for f in functions:
        for x in walk(f.body):
            kind = x[0]
            if kind == "bin":
                if x[2] in ("-", "*", "/", "%", "//", "**", "<", ">", "<=", ">=", "&", "|", "<<", ">>"):
                    note(x[3], "number"), note(x[4], "number")
                elif x[2] in ("in", "notin"):
                    note(x[4], "walk")
                elif x[2] in ("+", "==", "!="):
                    for a, b in ((x[3], x[4]), (x[4], x[3])):
                        if b[0] == "const" and b[2] is not None and not isinstance(b[2], bool):
                            note(a, "text" if isinstance(b[2], str) else "number")
            elif kind == "attr" and x[3] not in _TEXT_METHODS | _LIST_METHODS | _MAP_METHODS | {"length", "size", "get", "includes", "indexOf", "index", "count", "join", "contains", "toString", "find", "remove", "add", "copy"}:
                note(x[2], "field")
            elif kind == "attr":
                note(x[2], "text" if x[3] in _TEXT_METHODS else "list" if x[3] in _LIST_METHODS else "map" if x[3] in _MAP_METHODS else "walk")
            elif kind == "index":
                note(x[2], "map" if x[3][0] == "const" and isinstance(x[3][2], str) else "index")
                note(x[3], "number")
            elif kind == "slice":
                note(x[2], "index")
            elif kind == "for":
                note(x[3], "walk")
            elif kind == "comp":
                for c in x[4]:
                    if c[0] == "for":
                        note(c[2], "walk")
            elif kind == "call" and x[2][0] == "var":
                note(x[2], "call")
                for a in x[3]:
                    if x[2][2] in ("len", "sum", "sorted", "min", "max", "enumerate", "set", "list", "zip", "reversed", "any", "all", "tuple"):
                        note(a, "walk")
                    elif x[2][2] in ("range", "abs", "round", "chr", "bin", "sqrt"):
                        note(a, "number")
    return found


def _fresh(value: Any, world: World) -> Any:
    """The same input again, untouched by an earlier run."""
    if isinstance(value, Opaque):
        return Opaque(value.key, world)
    if isinstance(value, Bag):
        return type(value)({k: _fresh(v, world) for k, v in value.items()})
    if isinstance(value, dict):
        return Map({k: _fresh(v, world) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return type(value)(_fresh(x, world) for x in value)
    return copy.copy(value)


def _run(module: Module, function: Function, tried: Tried, shared: Shared, steps: int = 20_000, until: float = 0.0) -> Outcome:
    world = World(tried.seed, shared)
    args = [_fresh(a, world) for a in tried.args]
    this = _this(module, function, world) if function.receiver else None
    machine = Machine(module, world, steps)
    machine.until = until
    if function.receiver:
        out = machine.run(function, args, this)
        out.args = [*args, this]
        return out
    return machine.run(function, args)


def _this(module: Module, function: Function, world: World) -> Opaque:
    return Opaque(function.receiver if function.receiver != "this" else "this", world)


def _other_kind(a: Any, b: Any, depth: int = 0) -> bool:
    """5 and 5.0, or a list and a tuple: equal to each other, and not the same to a program or on a screen."""
    if depth > 4:
        return False
    if {type(a), type(b)} == {int, float} or {type(a), type(b)} == {list, tuple}:
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return any(_other_kind(v, b[k], depth + 1) for k, v in a.items() if k in b)
    return isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and any(_other_kind(x, y, depth + 1) for x, y in zip(a, b))


def _differ(a: Outcome, b: Outcome, compare_args: bool) -> str:
    """What the outside would notice: crash, endless, answer or effect. Nothing when both behave the same."""
    if "beyond" in (a.kind, b.kind):
        return ""
    if b.kind == "slow":
        return "endless" if a.kind != "slow" else ""
    if a.kind == "slow":
        return ""
    meant = b.kind == "raises" and isinstance(b.value, Struct)  # the program raises it itself, so it is an answer and no accident
    if a.kind != b.kind:
        return "crash" if b.kind == "raises" and b.error in CRASHES and not meant else "raises" if b.kind == "raises" else "answer"
    if a.kind == "raises":
        if a.error == b.error:
            said = isinstance(a.value, Struct) and isinstance(b.value, Struct) and not same(a.value, b.value)
            return "answer" if said and a.error not in CRASHES else ""
        return "crash" if b.error in CRASHES and a.error not in CRASHES and not meant else "raises"
    if not same(a.value, b.value) or _other_kind(a.value, b.value):
        return "answer"
    if a.events != b.events:
        return "effect"
    if compare_args and not all(same(x, y) for x, y in zip(a.args, b.args)):
        return "effect"
    return ""


def _otherwise(a: Outcome, b: Outcome, language: str) -> str:
    """Something that looks the same here and may not be the same for whoever goes on with it."""
    if a.kind != "gives" or b.kind != "gives":
        return ""
    if isinstance(a.value, (Closure, Native)) or isinstance(b.value, (Closure, Native)) or isinstance(b.value, list) and any(isinstance(x, Closure) for x in b.value):
        return "it gives back a function, and what that does later was not compared"
    mine = lambda o: [i for i, x in enumerate(o.args) if x is o.value and isinstance(x, (list, dict, Struct))]  # noqa: E731
    if mine(a) != mine(b):
        return "it gives back the very thing it was given, not a copy, or the other way round"
    names = lambda o: {n.rsplit(".", 1)[-1] for n, _ in o.asked}  # noqa: E731
    if names(a) != names(b):
        less, more = names(a) - names(b), names(b) - names(a)
        return " and ".join(p for p in (f"it no longer calls {', '.join(sorted(less))[:80]}" if less else "", f"it also calls {', '.join(sorted(more))[:80]}" if more else "") if p)
    return ""


HIDDEN = "what changed is reached only through something unknown"
NOT_REACHED = "no input that was tried gets to some of the lines that changed"


def watch(old: Module, new: Module) -> None:
    """Tells both versions which names the change touches, so that nobody calls them the same without having looked inside."""
    if old.watched is not None and new.watched is not None and old.watched == new.watched:
        return
    names = {f.name for key, f in {**old.functions, **new.functions}.items() if (old.functions.get(key) and old.functions[key].text) != (new.functions.get(key) and new.functions[key].text)}
    names |= {k for k in {**old.constants, **new.constants} if _bare(old.constants.get(k)) != _bare(new.constants.get(k))}
    names |= {k for owner in {**old.fields, **new.fields} for k in {**old.fields.get(owner, {}), **new.fields.get(owner, {})} if _bare(old.fields.get(owner, {}).get(k)) != _bare(new.fields.get(owner, {}).get(k))}
    old.watched = new.watched = frozenset(names)


def _changed_lines(old: Module, new: Module) -> set:
    """The lines of the smallest pieces of code that are different in the new version."""
    out: set = set()
    for key, f in new.functions.items():
        before = old.functions.get(key)
        if before is None or before.text == f.text:
            continue
        was = {repr(_bare(x)) for x in walk(before.body)}

        def look(x: Any) -> bool:
            """Whether a changed piece is in here."""
            if not isinstance(x, tuple):
                return False
            found = any([look(y) for y in x])
            if x and isinstance(x[0], str) and len(x) > 1 and type(x[1]) is int and not found and repr(_bare(x)) not in was:
                out.add(x[1])
                return True
            return found

        look(f.body)
    return out


def _pair(old: Function, new: Function) -> bool:
    """Whether the same inputs fit both versions."""
    needed = [p for p in new.params[len(old.params) :] if p.default is None and not p.kind]
    return [p.kind for p in old.params] == [p.kind for p in new.params[: len(old.params)]] and not needed and len(new.params) >= len(old.params)


def compare(old_module: Module, new_module: Module, old: Function, new: Function, tries: int = TRIES, seconds: float = SECONDS, extra: Tuple[Tried, ...] = (), shared: Optional[Shared] = None, only_extra: bool = False) -> Verdict:
    if sys.getrecursionlimit() < 15_000:
        sys.setrecursionlimit(15_000)  # the machine calls itself for every step inside a step
    if old.text == new.text and old.marks == new.marks and not _outside_changed(old_module, new_module, new):
        return Verdict("same", "none", 0, why="not changed")
    if not _pair(old, new):
        return Verdict("unclear", "none", 0, why="it takes different things now")
    if old.text != new.text and _overlooked(old) != _overlooked(new):
        return Verdict("unclear", "none", 0, why="a part of it is written in a way that is not understood here")
    watch(old_module, new_module)
    hidden, wanted, gone = False, _changed_lines(old_module, new_module), _changed_lines(new_module, old_module)
    passed: set = set()
    otherwise = ""
    shared, inputs = shared if shared is not None else Shared(), Inputs([old, new], new.language)
    began, hits, fine, beyond, reached, why = time.monotonic(), [], 0, 0, set(), ""
    todo = list(extra)
    for turn in range(tries + 30):
        if time.monotonic() - began > seconds and turn > 20:
            break
        if only_extra and not todo:
            break
        seed = turn // 2 + 1
        world = World(seed, shared)
        tried = todo.pop(0) if todo else Tried([[inputs.of(p.type, p.name, world) for _ in range(inputs.random.randint(0, 3))] if p.kind == "rest" else inputs.of(p.type, p.name, world) for p in old.params], None, seed)
        args = [x for p, a in zip(old.params, tried.args) for x in (a if p.kind == "rest" and isinstance(a, list) else [a])]
        tried = tried._replace(args=args)
        until = began + max(seconds, 1) * 2
        a, b = _run(old_module, old, tried, shared, until=until), _run(new_module, new, tried, shared, until=until)
        if turn < 30 and not extra:  # the first rounds only teach which mystery values may be missing and what they are compared with
            shared.learn()
            a, b = _run(old_module, old, tried, shared, until=until), _run(new_module, new, tried, shared, until=until)
        shared.learn()
        if "beyond" in (a.kind, b.kind):
            beyond += 1
            why = a.error or b.error
            if beyond > 40 and not fine:
                break
            continue
        fits = not (a.kind == "raises" and a.error in CRASHES and not old.params == [])
        fine += fits or a.kind == "gives"
        reached |= b.lines
        passed |= a.lines
        otherwise = otherwise or _otherwise(a, b, new.language)
        hidden = hidden or a.hidden or b.hidden
        found = _differ(a, b, new.language not in ("cpp",))
        if found == "endless":  # give both ten times as long before calling it endless
            a, b = _run(old_module, old, tried, shared, 200_000), _run(new_module, new, tried, shared, 200_000)
            found = _differ(a, b, True)
        if found and _wrong_kind(a, b, new):
            continue
        if found == "answer" and a.kind == b.kind == "gives" and uses_unknown(a.value) != uses_unknown(b.value) and not any(uses_unknown(x) for x in tried.args) and not old.receiver:
            strange = next((n for n, _ in (*b.asked, *a.asked)), "")
            otherwise = otherwise or f"what `{brief(strange)}` gives is not known here"  # a computed result next to a library's says nothing
            continue
        if found:
            hits.append((found, tried, a, b))
            if len(hits) >= 12:
                break
    if not hits:
        if fine < 8 and not only_extra:
            return Verdict("unclear", "none", fine, why=why or "no input it accepts was found", reached=tuple(sorted(reached)))
        if hidden:
            return Verdict("unclear", "none", fine, why=HIDDEN, reached=tuple(sorted(reached)))
        if otherwise and not only_extra:
            return Verdict("unclear", "none", fine, why=otherwise, reached=tuple(sorted(reached)))
        missed = sorted(wanted - reached) or sorted(gone - passed)
        if missed and not only_extra:
            return Verdict("unclear", "none", fine, why=f"{NOT_REACHED}, such as line {missed[0]}{'' if wanted - reached else ' of the old version'}", reached=tuple(sorted(reached)))
        return Verdict("same", "none", fine, reached=tuple(sorted(reached)))
    rank = {"endless": 0, "crash": 1, "answer": 2, "effect": 3, "raises": 4}
    sure = lambda h: not (h[2].assumed or h[3].assumed or any(uses_unknown(x) for x in h[1].args))  # noqa: E731
    found, tried, a, b = min(hits, key=lambda h: (not sure(h), rank[h[0]], len(key_of(h[1].args))))
    found, tried, a, b = _smaller(old_module, new_module, old, new, tried, shared, (found, tried, a, b))
    return _verdict(old, new, found, tried, a, b, shared, fine, tuple(sorted(reached)))


def _overlooked(f: Function) -> set:
    """Names and numbers of the code that got lost on the way. When these change, nothing may be said about the function."""
    kept: set = set()

    def collect(x: Any) -> None:
        if isinstance(x, tuple):
            for y in x:
                collect(y)
        elif isinstance(x, str):
            kept.update(re.findall(r"\w+", x))
        elif isinstance(x, list):
            for y in x:
                collect(y)
        elif isinstance(x, (Param, Function)):
            collect((x.name, x.type, x.default, x.target) if isinstance(x, Param) else (x.name, x.params, x.body))

    collect((f.name, f.params, f.body, f.returns, f.receiver, f.owner, f.marks))
    return {w for w in f.words if w not in kept and w not in _WORDS}


_WORDS = {
    "return", "if", "else", "for", "while", "in", "is", "not", "and", "or", "def", "fn", "func", "fun", "function", "let", "var", "const", "val", "mut", "new", "class", "public", "private", "static", "final", "async", "await", "try", "except", "catch",
    "finally", "raise", "throw", "end", "then", "do", "elif", "elsif", "unless", "until", "switch", "case", "default", "match", "when", "break", "continue", "pass", "with", "as", "lambda", "yield", "from", "null", "None", "nil", "true", "false", "True", "False",
    "undefined", "this", "self", "loop", "ref", "move", "range", "of", "local", "begin", "rescue", "ensure", "next", "del", "global", "nonlocal", "assert", "guard", "defer", "go", "void", "unsafe", "auto", "using",
    "make", "format", "vec", "println", "char", "bool", "boolean", "string", "String", "int", "double", "float", "long", "_", "Character", "Integer",
}  # fmt: skip


def _wrong_kind(a: Outcome, b: Outcome, new: Function) -> bool:
    """An input of a kind the function was never meant for: with nothing declared, a type error on both sides says so."""
    errors = {"TypeError", "AttributeError", "NullPointerException"}
    return a.kind == "raises" and a.error in errors or b.kind == "raises" and b.error in ("TypeError", "AttributeError") and new.language in ("python", "javascript", "typescript", "tsx", "ruby", "php") and any(not p.type for p in new.params) and not b.assumed


def _smaller(old_module, new_module, old, new, tried, shared, best):
    """The same disagreement on an input that is easier to read."""
    def shrink(value: Any):
        if isinstance(value, list) and not isinstance(value, Bag):
            for i in range(len(value)):
                yield value[:i] + value[i + 1 :]
            for i, x in enumerate(value):
                for y in shrink(x):
                    yield [*value[:i], y, *value[i + 1 :]]
        elif isinstance(value, str) and value:
            yield from (value[: len(value) // 2], value[1:], value[:-1])
        elif type(value) is int and abs(value) > 2:
            yield from (0, 1, value // 2)
        elif type(value) is float and value not in (0.0, 1.0):
            yield from (0.0, 1.0, float(round(value)))

    left, going = 80, True
    kinds = [bool(re.search(r"^(unsigned|u\d|usize|uint)", p.type)) for p in old.params]
    while going and left > 0:
        going = False
        for i, value in enumerate(tried.args):
            for less in shrink(value):
                left -= 1
                if left < 0:
                    break
                if i < len(kinds) and kinds[i] and isinstance(less, int) and less < 0:
                    continue
                again = tried._replace(args=[*tried.args[:i], less, *tried.args[i + 1 :]])
                a, b = _run(old_module, old, again, shared), _run(new_module, new, again, shared)
                if _differ(a, b, True) == best[0] and not _wrong_kind(a, b, new):
                    best, tried, going = (best[0], again, a, b), again, True
                    break
            if going or left < 0:
                break
    return best


def _verdict(old, new, found, tried, a, b, shared, fine, reached) -> Verdict:
    language = new.language
    given = ", ".join(f"{p.name} = {show(v, language)}" for p, v in zip(new.params, tried.args) if not isinstance(v, Opaque) and not p.name.startswith("#"))
    assumed = _conditions(a, b, tried, shared, language)
    asks = _asks_otherwise(a, b) if found in ("answer", "effect") else None
    if asks:
        return Verdict("asks", "likely", fine, f"asks {asks[0]}", f"asks {asks[1]}", given, "", b.line or new.line, (), reached)
    level = "proven" if not assumed and not a.assumed and not b.assumed and not any(uses_unknown(x) for x in [*tried.args, a.value, b.value]) else "likely"
    if found in ("crash", "endless") and any(not p.type and not p.kind for p in new.params) and language in ("python", "javascript", "typescript", "tsx", "ruby", "php") and not assumed:
        level = "likely"  # nobody wrote down what it takes, so this input may never come
    before, after = _contrast(_say(a, b, language, found), _say(b, a, language, found))
    return Verdict(found if found != "raises" else "answer", level, fine, before, after, given, b.error if b.kind == "raises" else "", b.line or new.line, tuple(assumed), reached, _why(a, b, new))


def _why(a: Outcome, b: Outcome, new: Function) -> str:
    """`check gone`: the old version asked whether something was there, and the new one trips over it."""
    if b.kind == "raises" and b.error in ("AttributeError", "NullPointerException", "TypeError"):
        gone = [k for k, on in a.how.items() if on & {"none", "true"} and "none" in b.how.get(k, ()) and Opaque(k, _world_of(a, b)).missing] if _world_of(a, b) else []
        return "check gone" if gone else ""
    return ""


def _world_of(a: Outcome, b: Outcome) -> Optional[World]:
    return next((x.world for x in [*a.args, *b.args] if isinstance(x, Opaque) and x.world is not None), a.world or b.world)


def _asks_otherwise(a: Outcome, b: Outcome) -> Optional[Tuple[str, str]]:
    """The same outside function, asked something else: a changed query, address or argument."""
    one, two = [q for q in a.asked if q not in b.asked], [q for q in b.asked if q not in a.asked]
    for name, was in one:
        for other, now in two:
            if name == other and not name.startswith(("function", "new ")):
                left, right = _contrast(was[len(name) :], now[len(name) :])
                return f"`{brief(name)}{left}`", f"`{brief(name)}{right}`"
    return None


def _contrast(a: str, b: str, room: int = 100) -> Tuple[str, str]:
    """Two long texts cut down to where they differ."""
    if len(a) <= room and len(b) <= room:
        return a, b
    start = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    first = a.find(" ") + 1
    start = max(first, start - 35)

    def cut(text: str) -> str:
        middle = text[start : start + room]
        return (text[:first] + ("…" if start > first else "") + middle + ("…" if start + room < len(text) else "")).strip()

    return cut(a), cut(b)


def _say(o: Outcome, other: Outcome, language: str, found: str) -> str:
    if o.kind == "raises":
        said = ", ".join(show(v, language, 80) for v in o.value.fields.values()) if isinstance(o.value, Struct) and other.kind == "raises" and other.error == o.error else ""
        name = o.error if isinstance(o.value, Struct) else plain_error(o.error)
        return f"stops with {name}" + (f": {said}" if said else "")
    if o.kind == "slow":
        return "never finishes"
    if found == "effect":
        if o.events != other.events:
            mine = [e for e in o.events if e not in other.events]
            return "does " + ", ".join(f"`{brief(e, 90)}`" for e in mine[:3]) if mine else "does the same things in another order" if sorted(o.events) == sorted(other.events) else "does not do that"
        changed = [x for x, y in zip(o.args, other.args) if not same(x, y)]
        return "leaves " + ", ".join(_left(x, language) for x in changed[:2])
    return f"gives {show(o.value, language, 400)}" if o.value is not None or language in ("python", "ruby", "rust") else "gives nothing"


def _left(value: Any, language: str) -> str:
    if isinstance(value, Opaque):
        return f"{value.key} with " + ", ".join(f"{(k if isinstance(k, str) else key_of(k)).strip('[]')} = {show(v, language)}" for k, v in list(value.changed.items())[:4]) if value.changed else f"{value.key} as it was"
    return show(value, language)


def plain_error(kind: str) -> str:
    return {
        "ZeroDivisionError": "a division by zero", "IndexError": "a position outside the list", "IndexOutOfBounds": "a position outside the list", "KeyError": "a missing key", "TypeError": "a value of the wrong kind", "AttributeError": "a missing value (None)",
        "NullPointerException": "a missing value (null)", "ValueError#builtin": "a value it cannot use", "RecursionError": "endless recursion", "unwrap": "unwrap on nothing", "NoSuchElement": "an empty list", "StopIteration": "nothing left to read", "UnboundLocalError": "a variable without a value",
    }.get(kind, kind)  # fmt: skip


def _conditions(a: Outcome, b: Outcome, tried: Tried, shared: Shared, language: str) -> List[str]:
    """What has to be true of the unknown parts for this to happen, as far as it can be put into words."""
    out, world = [], World(tried.seed, shared)
    for key in sorted(a.assumed | b.assumed, key=lambda k: (len(k), k)):
        one, on = Opaque(key, world), a.how.get(key, set()) | b.how.get(key, set())
        if key.endswith(" fails"):
            out.append(f"{brief(key[:-6])} fails")
        elif not on:
            continue
        elif one.missing:
            out.append(f"{brief(key)} is missing")
        elif "value" in on:
            out.append(f"{brief(key)} = {show(one.pick(), language)}")
        elif "true" in on:
            out.append(f"{brief(key)} is {'true' if one.truth() else 'empty or false'}")
        if len(out) >= 12:
            break
    return out


# ---- new code: inputs it cannot take ---------------------------------------------------------------------------


def try_alone(module: Module, function: Function, seconds: float = 1.0) -> Optional[Verdict]:
    """An ordinary input that makes a new function crash or never end. Only what its own types allow counts."""
    if sys.getrecursionlimit() < 15_000:
        sys.setrecursionlimit(15_000)
    if function.params and any(not p.type and not p.kind for p in function.params) and not all(p.default is not None for p in function.params):
        typed = False
    else:
        typed = True
    shared, inputs, began = Shared(), Inputs([function], function.language), time.monotonic()
    fine, hits, reached = 0, [], set()
    for turn in range(120):
        if time.monotonic() - began > seconds:
            break
        world = World(turn + 1, shared)
        args = [inputs.of(p.type, p.name, world) for p in function.params if not p.kind]
        tried = Tried(args, None, turn + 1)
        out = _run(module, function, tried, shared)
        shared.learn()
        if out.kind == "beyond":
            if turn > 30 and not fine:
                return None
            continue
        reached |= out.lines
        if out.kind == "raises" and out.error in ("ZeroDivisionError", "IndexError", "IndexOutOfBounds", "NoSuchElement", "RecursionError") or out.kind == "raises" and typed and out.error in ("NullPointerException", "AttributeError", "TypeError") and any(a is None for a in args):
            hits.append((tried, out))
        elif out.kind == "slow" and _run(module, function, tried, shared, 200_000).kind == "slow":
            hits.append((tried, out))
        elif out.kind == "gives":
            fine += 1
    if not hits or fine < 5:
        return None
    clean = [h for h in hits if not h[1].assumed and not any(uses_unknown(x) for x in h[0].args)]
    if not clean:
        return None
    tried, out = min(clean, key=lambda h: len(key_of(h[0].args)))
    given = ", ".join(f"{p.name} = {show(v, function.language)}" for p, v in zip(function.params, tried.args))
    return Verdict("endless" if out.kind == "slow" else "crash", "likely", fine, "", _say(out, out, function.language, "crash"), given, out.error, out.line or function.line, (), tuple(sorted(reached)))


# ---- which functions a change touches ------------------------------------------------------------------------------


def _outside_changed(old: Module, new: Module, function: Function) -> bool:
    """Whether something in the same file that this function relies on is different now."""
    seen, todo = set(), [function]
    while todo:
        f = todo.pop()
        for x in walk(f.body):
            name = x[2] if x[0] == "var" else x[3] if x[0] == "attr" else None
            if not isinstance(name, str) or name in seen:
                continue
            seen.add(name)
            if old.constants.get(name) != new.constants.get(name) and _bare(old.constants.get(name)) != _bare(new.constants.get(name)):
                return True
            if x[0] == "attr" and function.owner and x[2][0] == "var" and x[2][2] in ("self", "this", "cls") and _bare(old.fields.get(function.owner, {}).get(name)) != _bare(new.fields.get(function.owner, {}).get(name)):
                return True
            for key, g in new.functions.items():
                if g.name == name and (x[0] == "var" and not g.owner or x[0] == "attr" and g.owner == function.owner):
                    before = old.functions.get(key)
                    if before is not None and before.text != g.text:
                        return True
                    if before is not None and len(seen) < 60:
                        todo.append(g)
    return False


def _bare(ir: Any) -> Any:
    """Code without its line numbers."""
    if isinstance(ir, tuple) and ir and isinstance(ir[0], str) and len(ir) > 1 and type(ir[1]) is int:
        return (ir[0], *(_bare(x) for x in ir[2:]))
    return tuple(_bare(x) for x in ir) if isinstance(ir, tuple) else ir


def changed(old: Module, new: Module) -> List[Tuple[Optional[Function], Function]]:
    """(before, after) for every function whose text or helpers are different. A renamed function is found by its text."""
    out, gone = [], {k: f for k, f in old.functions.items() if k not in new.functions}
    for key, f in new.functions.items():
        before = old.functions.get(key)
        if before is None:
            alike = [g for g in gone.values() if g.owner == f.owner and _bare(g.body) == _bare(f.body)]
            if alike:
                continue
            out.append((None, f))
        elif before.text != f.text or before.marks != f.marks or _outside_changed(old, new, f):
            out.append((before, f))
    return out


