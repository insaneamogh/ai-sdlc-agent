"""One function, one input, every step: which line runs, what the values are, who is called in which file, what is raised, what
is caught, and what is left in memory at the end.

It is the same machine that compares versions, so nothing of the project is executed. Calls into other files of the project are
followed there. What lies outside (a database, a library, the network) is shown as a question with an unknown answer.
"""

import copy
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from app.proof import library
from app.proof.behaviour import Inputs, _uses
from app.proof.ir import Function, Module, lower, walk
from app.proof.machine import CRASHES, Beyond, Machine, Raised, Slow, own
from app.proof.values import Closure, Map, Native, Opaque, Shared, Struct, World, show

MOST_STEPS = 400
TRIES = 70


class NoTrace(ValueError):
    """There is nothing to follow, said in words for the user."""


class Import(NamedTuple):
    module: str
    line: int
    names: List[str]  # what it is called in this file
    files: List[str]  # where that is in this project; empty for a package


def _within(ir: Any):
    """The functions that are written inside a function."""
    if isinstance(ir, Function):
        yield ir
        yield from _within(ir.body)
    elif isinstance(ir, tuple):
        for x in ir:
            yield from _within(x)


class Code:
    """What the tracer needs from a project. `read` gives the text of a file, `imports` what a file brings in."""

    def __init__(self, read: Callable[[str], Optional[str]], imports: Callable[[str], List[Import]], leads: Callable[[str, str], Optional[tuple]] = lambda path, name: None):
        """`leads(path, name)`: (file, `Class.method`) that a call of `x.name()` in `path` goes to, when the project shows one."""
        self.read, self.imports, self.leads, self._modules = read, imports, leads, {}

    def method_of(self, path: str, name: str) -> Optional[tuple]:
        there = self.leads(path, name)
        module = there and self.module(there[0])
        found = module and module.functions.get(there[1])
        return (module, found) if found and found.owner else None

    def module(self, path: str) -> Optional[Module]:
        if path not in self._modules:
            text = self.read(path)
            try:
                self._modules[path] = lower(path, text) if text is not None and len(text) < 1_500_000 else None
            except RecursionError:
                self._modules[path] = None
        return self._modules[path]

    def find(self, path: str, name: str) -> Optional[Function]:
        module = self.module(path)
        if not module:
            return None
        plain = re.sub(r"\(.*", "", name)
        outer, _, inner = plain.rpartition(".")
        if outer and plain not in module.functions and outer.split(".")[-1] in {f.name for f in module.functions.values()}:  # defined inside another function
            for f in module.functions.values():
                found = f.name == outer.split(".")[-1] and next((g for g in _within(f.body) if g.name == inner), None)
                if found:
                    return found
        return module.functions.get(name) or next((f for f in module.functions.values() if f.title == plain), None) or next((f for f in module.functions.values() if f.name == plain.split(".")[-1]), None)

    def elsewhere(self, path: str, name: str, owner: str = "") -> Optional[tuple]:
        """(module, function) of an imported name, or of `owner.name` when `owner` is an imported module."""
        for item in self.imports(path):
            if not item.files or (owner or name) not in (*item.names, item.module.split(".")[-1].split("/")[-1]):
                continue
            stem = lambda p: p.rsplit("/", 1)[-1].split(".")[0]  # noqa: E731
            for file in sorted(item.files, key=lambda p: stem(p) != (owner or name)):
                module = self.module(file)
                found = module and module.functions.get(name)
                if found and not found.owner:
                    return module, found
        return None


class _Log:
    def __init__(self):
        self.steps: List[dict] = []
        self.full = False

    def add(self, **step) -> dict:
        if len(self.steps) >= MOST_STEPS:
            self.full = True
            raise Slow()
        self.steps.append(step)
        return step


class _Tracer(Machine):
    def __init__(self, module: Module, world: World, code: Code, log: _Log, level: int = 0):
        super().__init__(module, world, 30_000)
        self.code, self.log, self.level = code, log, level
        self.running: List[tuple] = []  # (function, env of its first statement)
        self.open: List[dict] = []  # statements that contain others
        self.memory: List[dict] = []

    # ---- what is written down ---------------------------------------------------------

    def _values(self, env) -> Dict[str, str]:
        out: Dict[str, str] = {}
        while env is not None and env is not self.globals:
            for name, value in env.names.items():
                if name.startswith("#") or name in out or name in ("self", "this") or isinstance(value, (Closure, Native)):
                    continue
                out[name] = show(value, self.language, 160)
            env = env.outer
        this = self.running and self.running[-1][2]
        if isinstance(this, (Opaque, Struct)):
            fields = this.changed if isinstance(this, Opaque) else this.fields
            word = self.running[-1][0].receiver or "self"
            out.update({f"{word}.{k}": show(v, self.language, 160) for k, v in list(fields.items())[:12] if not isinstance(v, (Closure, Native))})
        return dict(list(out.items())[:24])

    def _add(self, kind: str, line: int, **more) -> dict:
        return self.log.add(kind=kind, file=self.module.path, line=line, level=self.level + len(self.running) - 1, function=self.running[-1][0].title if self.running else "", **more)

    def do(self, s, env):
        if self.running and self.running[-1][1] is None:
            self.running[-1][1:2] = [env]
        whole = s[0] in ("if", "for", "while", "cfor", "dowhile", "tryexcept", "match", "scope", "with")
        if s[0] in ("pass", "scope", "def"):
            return super().do(s, env)
        step = self._add(s[0] if whole or s[0] in ("return", "raise") else "line", s[1], values=self._values(env))
        self.open.append(step)
        try:
            return super().do(s, env)
        finally:
            self.open.pop()
            if not whole:
                after = self._values(env)
                if self.log.steps[-1] is step or not self.running:
                    step["values"] = after
                elif not self.log.full and len(self.log.steps) < MOST_STEPS and after != step["values"]:
                    self._add("line", s[1], values=after, back=True)  # what came back from the call has its place after the call

    def truth(self, value):
        found = super().truth(value)
        if self.open and self.open[-1]["kind"] in ("if", "while") and "took" not in self.open[-1] and isinstance(found, bool):
            self.open[-1]["took"] = found
        return found

    def catches(self, names, kind):
        found = super().catches(names, kind)
        if found:
            self._add("caught", self.open[-1]["line"] if self.open else 0, error=kind)
        return found

    def ask(self, name, args, named=(), line=0, shown=False):
        found = super().ask(name, args, named, line, shown)
        pairs = named.items() if isinstance(named, dict) else named
        self._add("asks", line or (self.open[-1]["line"] if self.open else 0), text=f"{name[-80:]}({', '.join([show(a, self.language, 60) for a in args] + [f'{k}={show(v, self.language, 60)}' for k, v in pairs])})", answer="nothing" if found is None else "not known from here")
        return found

    # ---- calls ------------------------------------------------------------------------

    def call_function(self, function, args, named, this=None):
        self.running.append([function, None, this])
        try:
            names = [p.name for p in function.params]
            given = [f"{names[i] + '=' if i < len(names) else ''}{show(a, self.language, 70)}" for i, a in enumerate(args)] + [f"{k}={show(v, self.language, 70)}" for k, v in named.items()]
            self._add("call", function.line, text=f"{function.title}({', '.join(given)})", module=self.module.path)
            before = [a for a in args]
            try:
                value = super().call_function(function, args, named, this)
            except Raised as e:
                self._add("raises", e.line or function.line, error=e.kind, text=_message(e.value, self.language))
                raise
            self._add("gives", function.end, text=show(value, self.language, 200))
            if len(self.running) == 1 and not self.level:
                self.memory = _left(self.running[-1][1], self.globals, value, before, this, self.language)
            return value
        finally:
            self.running.pop()

    def _there(self, found: tuple, args, named, this=None):
        module, function = found
        other = _Tracer(module, self.world, self.code, self.log, self.level + len(self.running))
        other.left, other.depth, other.events, other.assumed, other.how, other.asked = self.left, self.depth, self.events, self.assumed, self.how, self.asked
        if other.level > 12:
            raise Slow()
        try:
            return other.call_function(function, args, named, this)
        finally:
            self.left = other.left
            self.lines.update((module.path, n) for n in other.lines)

    def free(self, name, args, named, line, env, shown):
        if name not in self.module.functions and library.function(self, name) is None:
            found = self.code.elsewhere(self.module.path, name)
            if found:
                return self._there(found, args, named)
        return super().free(name, args, named, line, env, shown)

    def method(self, owner, name, args, named, line, owner_ir, env, shown):
        if isinstance(owner, Opaque) and owner_ir[0] == "var" and owner.key == owner_ir[2]:
            found = self.code.elsewhere(self.module.path, name, owner.key)
            if found:
                return self._there(found, args, named)
        root = owner_ir
        while root[0] in ("attr", "index"):
            root = root[2]
        foreign = root[0] != "var" or any(root[2] in (*i.names, i.module.split(".")[0]) and not i.files for i in self.code.imports(self.module.path))  # sqlite3.connect() is not our connect()
        if isinstance(owner, Opaque) and not own(owner) and not foreign and not isinstance(owner.changed.get(name), (Closure, Native)):
            found = self.code.method_of(self.module.path, name)
            if found:  # an object of another class of this project
                return self._there(found, args, named, owner)
        return super().method(owner, name, args, named, line, owner_ir, env, shown)


def _message(value: Any, language: str) -> str:
    if value is None or isinstance(value, Opaque):
        return ""
    return ", ".join(show(v, language, 100) for v in value.fields.values()) if isinstance(value, Struct) else show(value, language, 100)


# ---- memory ------------------------------------------------------------------------------------------------------------

_CLEANS = {
    "python": "Python counts who still uses a value. When the last name for it is gone, its memory is free at once. A collector runs now and then for values that only point at each other.",
    "javascript": "JavaScript has a garbage collector. A value that nothing can reach any more is removed some time later, not at once.",
    "java": "The JVM has a garbage collector. A value that nothing can reach any more is removed some time later, not at once.",
    "go": "The compiler keeps values that stay inside a function on the stack, which is cleared when it returns. Others go to the heap, and the garbage collector removes them later.",
    "csharp": ".NET has a garbage collector. A value that nothing can reach any more is removed some time later. `using` closes files and connections at once.",
    "rust": "Rust has no collector. Every value has one owner, and is dropped at the end of the owner's scope.",
    "cpp": "C++ has no collector. Values on the stack end with their scope. What was made with `new` stays until `delete`, or until its smart pointer ends.",
    "c": "C has no collector. Values on the stack end with the function. What came from `malloc` stays until `free`.",
    "swift": "Swift counts who still uses an object, and removes it at once when nobody does. Two objects that hold each other are never removed, unless one link is `weak`.",
    "ruby": "Ruby has a garbage collector. A value that nothing can reach any more is removed some time later, not at once.",
    "php": "PHP counts who still uses a value, and frees it at once when nobody does. After the request, everything is gone.",
    "lua": "Lua has a garbage collector. A value that nothing can reach any more is removed some time later, not at once.",
}
_LIKE = {"typescript": "javascript", "tsx": "javascript", "kotlin": "java", "scala": "java"}


def _left(env, top, value: Any, args: List[Any], this: Any, language: str) -> List[dict]:
    """What happens to every value that the function made or held, when it returns."""

    def reach(x: Any, seen: set) -> set:
        if id(x) in seen or not isinstance(x, (list, dict, tuple, Struct, Opaque)):
            return seen
        seen.add(id(x))
        inside = x.fields.values() if isinstance(x, Struct) else x.changed.values() if isinstance(x, Opaque) else x.values() if isinstance(x, dict) else x
        for y in inside:
            reach(y, seen)
        return seen

    given = set().union(*(reach(a, set()) for a in args)) if args else set()
    returned, held, out = reach(value, set()), reach(this, set()), []
    while env is not None and env is not top:
        for name, x in env.names.items():
            if name.startswith("#") or name in ("self", "this") or isinstance(x, (Closure, Native)):
                continue
            big = isinstance(x, (list, dict, Struct, Opaque))
            fate = "simple" if not big and not isinstance(x, tuple) else "returned" if id(x) in returned else "given" if id(x) in given else "kept" if id(x) in held else "gone"
            out.append({"name": name, "value": show(x, language, 80), "fate": fate})
        env = env.outer
    return out


# ---- choosing inputs ---------------------------------------------------------------------------------------------------


def _own(function: Function, given: List[Any], world: World) -> List[Any]:
    """Arguments that a person typed, as JSON, in the form the machine uses."""
    uses = _uses([function])

    def make(x: Any, name: str = "", kind: str = "") -> Any:
        if isinstance(x, dict):
            if name and ("field" in uses.get(name, ()) or re.fullmatch(r"[A-Z]\w+", kind) and kind not in ("Dict", "Map", "Record")):
                thing = Opaque(name, world)  # an object of the project, of which only these fields are known
                thing.changed.update({k: make(v) for k, v in x.items()})
                return thing
            return Map({k: make(v) for k, v in x.items()})
        return [make(v) for v in x] if isinstance(x, list) else x

    plain = [p for p in function.params if not p.kind]
    if len(given) > len(plain) and len(plain) == len(function.params):
        raise NoTrace(f"{function.title} takes {len(plain)} arguments, not {len(given)}")
    return [make(x, p.name, re.sub(r"[?&*\s]|Optional\[|\]", "", p.type)) for p, x in zip(plain, given)]


def _mentioned(code: Code, module: Module, function: Function) -> List[Function]:
    """The function with what it calls and the fixed values it reads: their numbers and texts make good inputs."""
    out, seen = [function], {function.title}
    for f in out:
        home = module if f is function else next((m for m in code._modules.values() if m and f in m.functions.values()), module)
        names = {x[2] for x in walk(f.body) if x[0] == "var" and isinstance(x[2], str)}
        out += [replace(function, body=(home.constants[n],)) for n in names if n in home.constants and f.title != "#"][:6]
        for n in names:
            found = home.functions.get(n) or (code.elsewhere(home.path, n) or (None, None))[1]
            if found and found.title not in seen and len(out) < 12:
                seen.add(found.title)
                out.append(found)
    return out


def _cases(code: Code, module: Module, function: Function) -> List[tuple]:
    """(seed, arguments, how it ends) for a few inputs that together show as much of the function as possible."""
    shared, inputs, found = Shared(), Inputs(_mentioned(code, module, function), function.language), []
    for seed in range(1, TRIES + 1):
        world = World(seed, shared)
        args = [x for p in function.params for x in ([inputs.of(p.type, p.name, world)] if p.kind != "rest" else inputs.items(lambda p=p: inputs.of(p.type, p.name, world), 3)) if p.kind != "named"]
        out = _Tracer(module, world, code, _Log()).run(function, copy.deepcopy(args), Opaque(function.receiver, world) if function.receiver else None)
        if seed <= 25:
            shared.learn()
        elif out.kind in ("gives", "raises"):
            found.append((seed, args, out))
    chosen, seen = [], set()
    size = lambda c: len(show(c[1], function.language, 2000))  # noqa: E731
    while found and len(chosen) < 5:
        best = max(found, key=lambda c: (len(c[2].lines - seen), c[2].kind == "gives", -size(c)))
        if chosen and not best[2].lines - seen:
            break
        chosen.append(best)
        seen |= best[2].lines
    crash = next((c for c in sorted(found, key=size) if c[2].kind == "raises" and c[2].error in CRASHES), None)
    if crash and not any(c[2].kind == "raises" and c[2].error == crash[2].error for c in chosen):
        chosen.append(crash)
    if not chosen:
        raise NoTrace("No input was found that this function accepts here. Type your own arguments.")
    return [(shared, *c) for c in chosen]


# ---- the whole thing ---------------------------------------------------------------------------------------------------


def _follow(code: Code, module: Module, function: Function, shared: Shared, seed: int, args: List[Any]) -> dict:
    world, log = World(seed, shared), _Log()
    tracer = _Tracer(module, world, code, log)
    own = [copy.copy(a) if isinstance(a, Opaque) else copy.deepcopy(a) for a in args]
    for a in own:
        if isinstance(a, Opaque):
            a.world, a.changed = world, dict(a.changed)
    ends, text = "gives", ""
    try:
        value = tracer.call_function(function, own, {}, Opaque(function.receiver, world) if function.receiver else None)
        text = show(value, function.language, 400)
    except Raised as e:
        ends, text = "raises", e.kind
    except Slow:
        ends, text = "cut", "There are more steps than can be shown." if log.full else "It takes too long to follow."
    except (Beyond, RecursionError, TypeError, ValueError, AttributeError, KeyError, IndexError, ArithmeticError) as e:
        ends, text = "lost", f"From here on it cannot be followed: {e}"[:200]
    return {"steps": log.steps, "ends": ends, "text": text, "memory": tracer.memory, "guessed": sorted(a for a in tracer.assumed if len(a) < 120)[:12]}


def _arguments(function: Function, args: List[Any]) -> str:
    names = [p.name for p in function.params]
    return ", ".join(f"{names[i] + ' = ' if i < len(names) else ''}{show(a, function.language, 80)}" for i, a in enumerate(args)) or "no arguments"


def trace(code: Code, path: str, name: str, typed: str = "", case: int = 0, before: Optional[Code] = None) -> dict:
    """`typed`: a JSON list of arguments. Otherwise fitting inputs are chosen, and `case` says which of them to follow."""
    function = code.find(path, name)
    if function is None:
        raise NoTrace(f"There is no function {name} in {path} that can be followed")
    module, cases = code.module(path), []
    if typed.strip():
        try:
            given = json.loads(f"[{typed}]")
            if len(given) == 1 and isinstance(given[0], list) and len(function.params) != 1:
                given = given[0]  # the whole list of arguments was typed with its brackets
        except ValueError:
            raise NoTrace('Write the arguments as JSON, for example: 3, "text", [1, 2], {"age": 40}') from None
        shared, seed = Shared(), 1
        args = _own(function, given, World(seed, shared))
    else:
        found = _cases(code, module, function)
        cases = [{"arguments": _arguments(function, args), "ends": out.kind, "error": out.error} for _, _, args, out in found]
        shared, seed, args, _ = found[max(0, min(case, len(found) - 1))]
    out = _follow(code, module, function, shared, seed, args)
    out.update(
        file=path, name=function.title, line=function.line, end=function.end, language=function.language, arguments=_arguments(function, args), cases=cases, case=case,
        cleans=_CLEANS.get(_LIKE.get(function.language, function.language), ""), files=list(dict.fromkeys(s["file"] for s in out["steps"])), before=None, parts=None,
    )  # fmt: skip
    old = before and before.find(path, function.title)
    if old and old.text != function.text and len(old.params) == len(function.params):
        then = _follow(before, before.module(path), old, shared, seed, args)
        out["before"] = {**then, "line": old.line, "end": old.end}
        lines = [(before.read(path) or "").split("\n"), (code.read(path) or "").split("\n")]
        mark = lambda s, side: (s["kind"], s.get("text"), s.get("error"), s.get("took"), s.get("values"), lines[side][s["line"] - 1].strip() if s["file"] == path and 0 < s["line"] <= len(lines[side]) else "")  # noqa: E731
        out["parts"] = next((i for i, (a, b) in enumerate(zip(then["steps"], out["steps"])) if mark(a, 0) != mark(b, 1)), None)
        if out["parts"] is None and len(then["steps"]) != len(out["steps"]):
            out["parts"] = min(len(then["steps"]), len(out["steps"])) - 1
    return out


def of_folder(root: Path, path: str, name: str, typed: str = "") -> dict:
    """For a repository on disk, without an analysis of it."""
    from app.codegraph.graph import CodeGraph
    from app.coding.graph import _Snapshot
    from app.proof.gate import Change, _read

    change = Change(root)
    graph = CodeGraph(_Snapshot(change.root, [p for p, _ in change.everything()]))
    bring = lambda p: [Import(i.module, i.line, [n for n in i.names if n != "*"], list(files)) for i, files in graph.imports.get(p, ())]  # noqa: E731

    def leads(path: str, name: str) -> Optional[tuple]:
        ends = {e.target for n, s in enumerate(graph.symbols) if graph.files[n] == path for e in graph.out.get(n, ()) if e.kind == "call" and graph.symbols[e.target] and graph.symbols[e.target].name == name and graph.symbols[e.target].kind == "method"}
        return (graph.files[min(ends)], graph.label(min(ends)).split(" (")[0]) if len(ends) == 1 else None

    before = Code(lambda p: change._at(change.before, p), bring, leads) if path in change.paths and change.before else None
    return trace(Code(lambda p: _read(change.root, p), bring, leads), path, name, typed, 0, before)


def told(found: dict, most: int = 90) -> str:
    """The trace as text, for an agent."""
    out = [f"{found['file']}:{found['line']} {found['name']} with {found['arguments']}"]
    last: Dict[int, dict] = {}
    for s in found["steps"][:most]:
        pad = "  " * (s["level"] + 1)
        place = f"{s['file'].rsplit('/', 1)[-1]}:{s['line']}"
        if s["kind"] in ("call", "gives", "raises", "caught", "asks"):
            word = {"call": "calls", "gives": "gives", "raises": "raises", "caught": "catches", "asks": "asks outside"}[s["kind"]]
            out.append(f"{pad}{place} {word} {s.get('error', '')} {s.get('text', '')}".rstrip())
            continue
        was = last.get(s["level"], {})
        news = {k: v for k, v in s["values"].items() if was.get(k) != v}
        last[s["level"]] = s["values"]
        took = {True: " is true", False: " is false"}.get(s.get("took"), "")
        out.append(f"{pad}{place}{took and ' ' + s['kind'] + took} {', '.join(f'{k} = {v}' for k, v in news.items())}".rstrip())
    if len(found["steps"]) > most:
        out.append(f"  ... {len(found['steps']) - most} more steps")
    out.append(f"It {'gives' if found['ends'] == 'gives' else 'raises' if found['ends'] == 'raises' else 'ends here:'} {found['text']}")
    if found["before"]:
        out.append(f"Before the change it {'gave' if found['before']['ends'] == 'gives' else 'raised' if found['before']['ends'] == 'raises' else 'ended:'} {found['before']['text']}")
    if found["guessed"]:
        out.append("Not known from here, so assumed: " + ", ".join(found["guessed"][:8]))
    if len(found["cases"]) > 1:
        out.append("Other inputs: " + "; ".join(f"{c['arguments']} {c['ends']} {c['error']}".rstrip() for c in found["cases"][1:]))
    return "\n".join(out)
