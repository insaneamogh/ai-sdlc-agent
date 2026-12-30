"""Computes what a function gives for one input, from the form made by `ir`. Nothing of the repository is ever executed.

Whatever is not known here (a database, another service, a library) is a mystery value that depends only on how it was asked
for. Two versions of a function that ask the same things get the same answers, so a difference comes from the function itself.
"""

import copy
import math
import re
import time
from re import error as re_error
from typing import Any, Dict, List, Optional

from app.proof import library
from app.proof.ir import Function, Module, Param, walk
from app.proof.values import LANGUAGES_WITH_CHARS, Bag, Char, Closure, Map, Native, Opaque, Struct, World, hashable, key_of, uses_unknown

EFFECTS = (
    "save", "write", "send", "delete", "insert", "update", "commit", "execute", "post", "put", "patch", "publish", "emit", "create", "remove", "drop", "push", "set", "add", "notify", "charge", "refund",
    "transfer", "pay", "enqueue", "dispatch", "flush", "close", "rollback", "unlink", "exec", "run", "store", "append", "log_event", "revoke", "grant", "lock", "unlock", "release", "acquire", "upload",
)  # fmt: skip
IN_PLACE = ("sort", "revers", "shuffl", "fill", "swap", "clear", "rotat", "retain", "dedup")
QUIET = {"log", "logger", "logging", "console", "slog", "tracing", "LOG", "Log", "debug", "info", "warn", "warning", "trace", "_logger", "_log"}
CRASHES = {"ZeroDivisionError", "IndexError", "KeyError", "TypeError", "AttributeError", "UnboundLocalError", "NameError", "RecursionError", "NullPointerException", "IndexOutOfBounds", "NoSuchElement", "unwrap", "ValueError#builtin"}
_EVERYTHING = {"Exception", "BaseException", "Throwable", "RuntimeException", "Error", "StandardError", "exception", "SystemException"}
_FAMILIES = {"LookupError": {"IndexError", "KeyError"}, "ArithmeticError": {"ZeroDivisionError", "OverflowError"}, "ArithmeticException": {"ZeroDivisionError"}, "DivideByZeroException": {"ZeroDivisionError"},
             "IndexOutOfBoundsException": {"IndexOutOfBounds"}, "ArrayIndexOutOfBoundsException": {"IndexOutOfBounds"}, "StringIndexOutOfBoundsException": {"IndexOutOfBounds"}, "IndexOutOfRangeException": {"IndexOutOfBounds"},
             "ValueError": {"ValueError#builtin", "UnicodeDecodeError", "JSONDecodeError"}, "NullReferenceException": {"NullPointerException"}, "NoMethodError": {"NullPointerException"}, "NumberFormatException": {"ValueError#builtin"}, "FormatException": {"ValueError#builtin"},
             "ZeroDivisionError": {"ZeroDivisionError"}, "OSError": {"FileNotFoundError", "PermissionError", "IOError"}, "IllegalArgumentException": {"NumberFormatException", "ValueError#builtin"}}  # fmt: skip


class Raised(Exception):
    """The program itself stops with an error."""

    def __init__(self, kind: str, value: Any = None, line: int = 0):
        super().__init__(kind)
        self.kind, self.value, self.line = kind, value, line


class Beyond(Exception):
    """This function needs something that cannot be computed here."""


class Slow(Exception):
    """It used up its steps."""


class _Return(Exception):
    def __init__(self, value):
        self.value = value


class _Break(Exception):
    def __init__(self, label="", value=None):
        self.label, self.value = label, value


class _Continue(Exception):
    def __init__(self, label=""):
        self.label = label


class Env:
    __slots__ = ("names", "outer", "own")

    def __init__(self, outer: Optional["Env"] = None, own: bool = True):
        self.names: Dict[str, Any] = {}
        self.outer, self.own = outer, own

    def find(self, name: str) -> Optional["Env"]:
        env = self
        while env is not None:
            if name in env.names:
                return env
            env = env.outer
        return None


class Outcome:
    __slots__ = ("kind", "value", "error", "line", "events", "args", "assumed", "lines", "how", "asked", "world", "hidden")

    def __init__(self, kind: str, value=None, error: str = "", line: int = 0, events=(), args=(), assumed=(), lines=(), how=None, asked=(), world=None, hidden=False):
        self.kind, self.value, self.error, self.line = kind, value, error, line  # kind: gives, raises, slow or beyond
        self.events, self.args, self.assumed, self.lines, self.how, self.asked, self.world = events, args, assumed, lines, how or {}, asked, world
        self.hidden = hidden


_PROPERTY = re.compile(r"@(?:functools\.)?(?:cached_)?property\b|\bget\s+\w+\s*\(")


def own(owner: Opaque) -> bool:
    """The object whose method is running, also after something unknown was called on it."""
    return owner.key.split(" after ")[0] in ("self", "this")


def _size(args: list, function: Function, module: Module) -> int:
    """The biggest number or length that comes in or is written in the code: so many rounds are normal."""
    most = 0
    todo = [*args]
    while todo and most < 10_000:
        x = todo.pop()
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x:
            most = max(most, min(abs(x), 10**9))
        elif isinstance(x, (str, list, tuple, dict)):
            most = max(most, len(x))
            todo += [] if isinstance(x, str) else list(x.values() if isinstance(x, dict) else x)[:50]
    for x in walk(function.body):
        if x[0] == "const" and type(x[2]) in (int, float):
            most = max(most, min(abs(x[2]), 10**9))
    return int(most)


class Machine:
    def __init__(self, module: Module, world: World, steps: int = 20_000):
        self.module, self.world, self.language = module, world, module.language
        self.left = steps
        self.depth = 0
        self.trying: List[tuple] = []
        self.events: List[str] = []
        self.assumed: set = set()
        self.how: Dict[str, set] = {}  # what about each unknown thing mattered: whether it is there, true, or its value
        self.lines: set = set()
        self.globals = Env()
        self.globals.names["#functions"] = module.functions
        self.python = self.language == "python"
        self.script = self.language in ("javascript", "typescript", "tsx")
        self.chars = self.language in LANGUAGES_WITH_CHARS
        self.strict = self.language in ("java", "go", "rust", "c", "cpp", "csharp", "kotlin", "swift", "scala")
        self.loading: set = set()
        self.outputs: list = []
        self.asked: List[tuple] = []  # (name, whole question) of every call to something outside
        self.touched: Any = None  # the unknown thing whose method is being called
        self.deepest = 400
        self.small = True  # whether the input is so small that so many steps mean it runs away
        self.until = 0.0
        self.hidden = False  # a part of the change was met, but only as something unknown
        self.scoped = self.language not in ("python", "ruby", "php", "lua")

    # ---- entry -----------------------------------------------------------------------

    def unseen(self, name: str) -> None:
        if name in (self.module.watched or ()):
            self.hidden = True

    def run(self, function: Function, args: List[Any], this: Any = None) -> Outcome:
        kind, value, error, line = "gives", None, "", 0
        self.small = _size(args, function, self.module) <= 60
        try:
            value = self.call_function(function, args, {}, this)
        except Raised as e:
            kind, error, line, value = "raises", e.kind, e.line, e.value
        except Slow:
            kind, error = ("slow", "") if self.small else ("beyond", "it takes more steps than can be followed")
        except (RecursionError, MemoryError):
            kind, error = "beyond", "too deep"
        except Beyond as e:
            kind, error = "beyond", str(e)
        except (_Break, _Continue):
            kind, error = "beyond", "loop control outside a loop"
        except (TypeError, ValueError, AttributeError, KeyError, IndexError, OverflowError, ArithmeticError) as e:
            kind, error = "beyond", f"{type(e).__name__}: {e}"  # a gap in this machine, not in the program
        return Outcome(kind, value, error, line, self.events, args, self.assumed, self.lines, self.how, self.asked, self.world, self.hidden)

    def call_function(self, function: Function, args: List[Any], named: Dict[str, Any], this: Any = None) -> Any:
        self.depth += 1
        if self.depth > self.deepest:
            self.depth -= 1
            raise Slow() if self.small else Beyond("it calls itself more often than can be followed")
        env = Env(self.globals)
        if function.receiver:
            env.names[function.receiver] = this if this is not None else Opaque("self", self.world)
            env.names.setdefault("self", env.names[function.receiver])
            env.names.setdefault("this", env.names[function.receiver])
        try:
            self.bind(function.params, args, named, env)
            if function.generator:
                self.outputs.append([])
                try:
                    self.block(function.body, env)
                except _Return:
                    pass
                return self.outputs[-1]
            self.block(function.body, env)
            last = function.body[-1] if function.body else None
            return env.names.get("#value") if last and last[0] in ("match", "scope", "if", "value") else None
        except _Return as r:
            return library.cast(self, function.returns, r.value, function.line) if self.strict and function.returns and not isinstance(r.value, (Opaque, type(None))) else r.value
        finally:
            if function.generator and self.outputs:
                self.outputs.pop()
            self.depth -= 1

    def bind(self, params: List[Param], args: List[Any], named: Dict[str, Any], env: Env) -> None:
        at = 0
        for param in params:
            if param.kind == "rest":
                rest = params[params.index(param) + 1 :]
                stop = len(args) - sum(1 for p in rest if not p.kind and p.name not in named and p.default is None)
                env.names[param.name] = list(args[at : max(at, stop)])
                at = max(at, stop)
                continue
            if param.kind == "named":
                env.names[param.name] = Map({k: v for k, v in named.items() if not any(p.name == k for p in params)})
                continue
            if param.name in named:
                value = named[param.name]
            elif at < len(args):
                value, at = args[at], at + 1
                if value is None and self.script and param.default is not None:
                    value = self.eval(param.default, env)
            elif param.default is not None:
                value = self.eval(param.default, env)
            elif self.python:
                raise Raised("TypeError", None, 0)
            else:
                value = None
            if self.language in ("cpp", "php") and "&" not in param.type and "*" not in param.type and isinstance(value, (list, dict)):
                value = copy.copy(value) if not any(isinstance(x, list) for x in value) else copy.deepcopy(value)
            if self.strict and param.type and type(value) in (int, float):
                value = library.cast(self, param.type, value, 0)
            if param.target is not None:
                self.put(param.target, value, env, True)
            else:
                env.names[param.name] = value

    # ---- unknown things ------------------------------------------------------------------

    def mystery(self, key: str) -> Opaque:
        self.assumed.add(key[:200])
        return Opaque(key, self.world)

    def rely(self, value: Opaque, on: str) -> None:
        self.assumed.add(value.key)
        self.how.setdefault(value.key, set()).add(on)

    def ask(self, name: str, args, named=(), line: int = 0, shown: bool = False) -> Any:
        """Something outside is called. What it answers depends on its name and what it was given."""
        parts = [key_of(a) for a in args] + [f"{k}={key_of(v)}" for k, v in (named.items() if isinstance(named, dict) else named)]
        key = f"{name}({', '.join(parts)})"
        self.asked.append((name, key))
        first, last = name.split(".")[0].split("(")[0], name.rsplit(".", 1)[-1]
        if not (first in QUIET or len(name.split(".")) > 1 and name.split(".")[-2].split("(")[0] in QUIET):
            if shown or last.lower().startswith(EFFECTS):
                self.events.append(key[:400])
        if last.lower().startswith(IN_PLACE) and (shown or last.startswith(("Sort", "sort"))):  # afterwards it is no longer the same thing
            for a in (*args, self.touched):
                if isinstance(a, Opaque):
                    others = [key_of(x) for x in args if x is not a]
                    a.key = f"{a.key} after {last}" + (f" by {', '.join(others)}" if others else "")
        if self.trying and self.trying[-1] and self.world.roll(f"fails {key}", 5) == 0:
            kinds = self.trying[-1]
            self.assumed.add(f"{key} fails")
            raise Raised(kinds[self.world.roll(key, len(kinds))], None, line)
        return self.mystery(key)

    def crash(self, kind: str, line: int) -> Raised:
        return Raised(kind, None, line)

    # ---- statements ------------------------------------------------------------------------

    def inner(self, body: tuple, env: Env) -> None:
        """A block with names of its own, in the languages that have them."""
        if self.scoped and any(s[0] in ("assign", "many", "def") for s in body):
            own = Env(env, own=False)
            try:
                self.block(body, own)
            finally:
                if "#value" in own.names:
                    env.names["#value"] = own.names["#value"]
        else:
            self.block(body, env)

    def block(self, body: tuple, env: Env) -> None:
        for statement in body:
            self.do(statement, env)

    def do(self, s: tuple, env: Env) -> None:
        self.left -= 1
        if self.left < 0:
            raise Slow()
        if self.until and not self.left & 255 and time.monotonic() > self.until:
            raise Beyond("it takes too long to compute")
        self.lines.add(s[1])
        getattr(self, f"do_{s[0]}", self.do_other)(s, env)

    def do_other(self, s, env):
        env.names["#value"] = self.eval(s, env)

    def do_pass(self, s, env):
        pass

    def do_outer(self, s, env):
        for name in s[2]:
            env.names.pop(name, None)
            found = env.outer.find(name) if env.outer else None
            env.names[f"#outer {name}"] = found or self.globals

    def do_expr(self, s, env):
        inner = s[2]
        if inner[0] == "call":
            self.x_call(inner, env, True)
        else:
            self.eval(inner, env)

    def do_value(self, s, env):
        env.names["#value"] = self.eval(s[2], env)

    def do_many(self, s, env):
        self.block(s[2], env)

    def do_scope(self, s, env):
        env.names.pop("#value", None)
        self.inner(s[2], env)

    def do_def(self, s, env):
        f = s[2]
        env.names[f.name] = Closure(f.params, f, env)

    def do_assign(self, s, env):
        target, given = s[2], s[3]
        if self.language == "go" and target[0] == "list" and len(target[2]) == 2 and given[0] == "index":
            whole, key = self.eval(given[2], env), self.eval(given[3], env)
            if isinstance(whole, dict):
                key = hashable(key)
                self.put(target, (whole.get(key, whole.zero if isinstance(whole, Map) else None), key in whole), env)
                return
            if isinstance(whole, Opaque):
                one = self.mystery(f"{whole.key}[{key_of(key)}]")
                self.put(target, (one, self.mystery(f"{one.key} exists")), env)
                return
        if given[0] == "typed" and target[0] == "list":
            value = self.eval(given[2], env)
            fits = library.is_a(self, value, given[3])
            self.put(target, (value if fits else library.blank(self, given[3], 0, s[1]), fits), env, len(s) > 4 and s[4])
            return
        value = self.eval(given, env)
        if self.language in ("cpp", "php") and isinstance(value, (list, dict)) and given[0] in ("var", "index", "attr"):
            value = copy.deepcopy(value) if not uses_unknown(value) else copy.copy(value)
        self.put(target, value, env, len(s) > 4 and s[4])

    def do_aug(self, s, env):
        _, line, op, target, given = s
        if op == "and" or op == "or" or op == "??":
            now = self.eval(target, env)
            keep = now is not None and not (isinstance(now, Opaque) and self.is_none(now)) if op == "??" else self.truth(now) == (op == "or")
            if not keep:
                self.put(target, self.eval(given, env), env)
            return
        now, more = self.eval(target, env), self.eval(given, env)
        if op == "+" and isinstance(now, list) and isinstance(more, (list, tuple, range)) and self.language in ("python",):
            library._room(now, more)
            now.extend(more)
            return
        if op == "+" and isinstance(now, list) and self.language in ("kotlin", "scala", "swift"):
            now.extend(more if isinstance(more, (list, tuple)) else [more])
            return
        if op == "<<" and isinstance(now, list):
            now.append(more)
            return
        if op == "." and self.language == "php":
            self.put(target, self.text(now) + self.text(more), env)
            return
        kept = isinstance(now, Char) and self.strict
        out = self.operate(op, now, more, line)
        self.put(target, Char(out % 65536) if kept and isinstance(out, int) else out, env)

    def put(self, target: tuple, value: Any, env: Env, declares: bool = False) -> None:
        kind = target[0]
        if kind == "var":
            name = target[2]
            if name == "_" and self.language in ("go", "rust", "python"):
                return
            if declares:
                env.names[name] = value
                return
            if f"#outer {name}" in env.names:
                env.names[f"#outer {name}"].names[name] = value
                return
            holder = env.find(name) if not (self.python and env.own) else None
            if holder is self.globals and self.language not in ("go", "c", "cpp", "javascript", "typescript", "tsx"):
                holder = None
            if holder is None and not self.python and self.receiver_has(name, env):
                self.set_attr(env.find("this").names["this"], name, value)
                return
            old = (holder or env).names.get(name)
            if self.strict and type(old) in (Char, float, int) and type(value) in (int, float) and type(old) is not type(value):  # a variable keeps its type
                value = Char(value) if type(old) is Char and type(value) is int else float(value) if type(old) is float else int(value) if self.language in ("c", "cpp") and math.isfinite(value) else value
            (holder or env).names[name] = value
        elif kind == "call":  # Rust: *map.entry(k).or_insert(0) += 1
            entry = self.eval(target[2][2], env) if target[2][0] == "attr" else None
            if isinstance(entry, Struct) and entry.kind == "#entry":
                entry.fields["of"][entry.fields["key"]] = value
            elif isinstance(entry, dict) and target[3]:
                entry[hashable(self.eval(target[3][0], env))] = value
            else:
                raise Beyond("assigns to a call")
        elif kind == "attr":
            owner = self.eval(target[2], env)
            self.set_attr(owner, target[3], value, target[1])
        elif kind == "index":
            whole, key = self.eval(target[2], env), self.eval(target[3], env)
            if isinstance(whole, str):  # C++ and C change texts in place
                i = self.whole_number(key, target[1])
                if not 0 <= i < len(whole):
                    raise self.crash("IndexOutOfBounds", target[1])
                self.put(target[2], whole[:i] + self.text(value) + whole[i + 1 :], env)
                return
            self.set_index(whole, key, value, target[1])
        elif kind == "slice":
            whole = self.eval(target[2], env)
            if not isinstance(whole, list):
                raise Beyond("assigns to a slice")
            whole[slice(*(self.eval(p, env) if p else None for p in target[3:6]))] = list(self.iterate(value, target[1]))
        elif kind == "list":
            items = target[2]
            if isinstance(value, Opaque):
                given = [Opaque(f"{value.key}[{i}]", self.world) for i in range(len(items))]
            else:
                given = list(self.iterate(value, target[1]))
            rest = next((i for i, t in enumerate(items) if t[0] == "spread"), None)
            if rest is not None:
                tail = len(items) - rest - 1
                given = given[:rest] + [given[rest : len(given) - tail]] + (given[-tail:] if tail else [])
            elif self.python and len(given) != len(items):
                raise Raised("ValueError#builtin", None, target[1])
            given += [None] * (len(items) - len(given))
            for one, x in zip(items, given):
                self.put(one[2] if one[0] == "spread" else one, x, env, declares)
        elif kind == "fields":
            taken = []
            for name, inner, default in target[2]:
                if name == "*":
                    found = Map({k: v for k, v in value.items() if k not in taken}) if isinstance(value, dict) else self.mystery(f"{key_of(value)} without {', '.join(taken)}")
                else:
                    taken.append(name)
                    found = self.get_attr(value, name, target[1])
                    if default is not None and self.is_none(found):
                        found = self.eval(default, env)
                self.put(inner, found, env, declares)
        elif kind == "spread":
            self.put(target[2], value, env, declares)
        else:
            raise Beyond(f"assigns to {kind}")

    def receiver_has(self, name: str, env: Env) -> bool:
        if self.script or self.language in ("go", "rust", "php", "ruby", "c"):
            return False
        this = env.find("this")
        this = this.names["this"] if this else None
        return isinstance(this, Struct) and name in this.fields

    def set_attr(self, owner: Any, name: str, value: Any, line: int = 0) -> None:
        if isinstance(owner, Struct):
            owner.fields[name] = value
        elif isinstance(owner, Opaque):
            if owner.missing:
                self.rely(owner, "none")
                raise self.crash(self.no_such(), line)
            owner.changed[name] = value
        elif isinstance(owner, dict) and self.script:
            owner[name] = value
        elif owner is None:
            raise self.crash(self.no_such(), line)
        elif isinstance(owner, list) and name == "length":
            del owner[self.whole_number(value, line) :]
        else:
            raise Beyond(f"sets {name} on a {type(owner).__name__}")

    def no_such(self) -> str:
        return "AttributeError" if self.python else "TypeError" if self.script else "NullPointerException"

    def set_index(self, whole: Any, key: Any, value: Any, line: int) -> None:
        if isinstance(whole, dict):
            if not isinstance(whole, Bag):
                whole[hashable(key)] = value
                return
        if isinstance(whole, list):
            if isinstance(key, Opaque):
                self.assumed.add(key.key)
            i = self.whole_number(key, line)
            if i < 0 and (self.python or self.language == "ruby"):
                i += len(whole)
            if i >= len(whole) and (self.script or self.language in ("php", "ruby", "lua")) and i < len(whole) + 5_000:
                whole.extend([None] * (i + 1 - len(whole)))
            if not 0 <= i < len(whole):
                raise self.crash("IndexError" if self.python else "IndexOutOfBounds", line)
            whole[i] = value
        elif isinstance(whole, Opaque):
            if whole.missing:
                self.rely(whole, "none")
                raise self.crash(self.no_such(), line)
            whole.changed[f"[{key_of(key)}]"] = value
        elif whole is None:
            raise self.crash(self.no_such(), line)
        elif isinstance(whole, tuple) and self.python:
            raise self.crash("TypeError", line)
        elif isinstance(whole, Struct):
            whole.fields[key_of(key).strip("'")] = value
        else:
            raise Beyond("assigns into this kind of value")

    def do_if(self, s, env):
        env.names.pop("#value", None)
        self.inner(s[3] if self.truth(self.eval(s[2], env)) else s[4], env)

    def loop(self, body: tuple, env: Env, label: str) -> bool:
        """One round. Gives False when the loop has to end."""
        self.left -= 1
        if self.left < 0:
            raise Slow()
        try:
            self.inner(body, env)
        except _Break as b:
            if b.label and b.label != label:
                raise
            if b.value is not None:
                env.names["#value"] = b.value
            return False
        except _Continue as c:
            if c.label and c.label != label:
                raise
        return True

    def do_while(self, s, env, label=""):
        while self.truth(self.eval(s[2], env)):
            if not self.loop(s[3], env, label):
                return
        self.block(s[4], env)

    def do_dowhile(self, s, env, label=""):
        while self.loop(s[3], env, label) and self.truth(self.eval(s[2], env)):
            pass

    def do_cfor(self, s, env, label=""):
        env = Env(env, own=False) if self.scoped else env
        for start in s[2]:
            self.do(start, env)
        while self.truth(self.eval(s[3], env)):
            if not self.loop(s[5], env, label):
                return
            for step in s[4]:
                self.do(step, env)

    def do_for(self, s, env, label=""):
        whole = self.eval(s[3], env)
        outer = env
        if self.scoped:
            env = Env(env, own=False)
            for name in _names(s[2]):
                env.names[name] = None
        at = 0
        live = whole if isinstance(whole, list) else None
        items = self.iterate(whole, s[1]) if live is None else live
        while at < len(items):  # a list may change while it is walked, as it does in the real languages
            self.put(s[2], items[at], env)
            at += 1
            if not self.loop(s[4], env, label):
                if "#value" in env.names and env is not outer:
                    outer.names["#value"] = env.names["#value"]
                return
        if len(s) > 5:
            self.block(s[5], env)

    def do_label(self, s, env):
        inner = s[3]
        if inner[0] in ("while", "dowhile", "cfor", "for"):
            getattr(self, f"do_{inner[0]}")(inner, env, s[2])
        else:
            try:
                self.do(inner, env)
            except _Break as b:
                if b.label != s[2]:
                    raise

    def do_return(self, s, env):
        raise _Return(self.eval(s[2], env))

    def do_break(self, s, env):
        raise _Break(s[2], self.eval(s[3], env) if len(s) > 3 and s[3] else None)

    def do_continue(self, s, env):
        raise _Continue(s[2])

    def do_raise(self, s, env):
        if s[2] is None:
            again = env.find("#error")
            raise again.names["#error"] if again else Raised("Error", None, s[1])
        given = s[2]
        if given[0] == "var" and given[2][:1].isupper():
            raise Raised(given[2], None, s[1])
        value = self.eval(given, env)
        if isinstance(value, Raised):
            raise value
        if isinstance(value, Struct):
            raise Raised(value.kind.split(".")[-1], value, s[1])
        name = value.key.split("(")[0].split(".")[-1] if isinstance(value, Opaque) else "Error"
        raise Raised(name, value, s[1])

    def do_assert(self, s, env):
        if not self.truth(self.eval(s[2], env)):
            raise Raised("AssertionError", None, s[1])

    def do_del(self, s, env):
        for target in s[2]:
            if target[0] == "index":
                whole, key = self.eval(target[2], env), self.eval(target[3], env)
                if isinstance(whole, dict):
                    if hashable(key) not in whole:
                        raise self.crash("KeyError", s[1])
                    del whole[hashable(key)]
                elif isinstance(whole, list):
                    i = self.whole_number(key, s[1])
                    if not -len(whole) <= i < len(whole):
                        raise self.crash("IndexError", s[1])
                    del whole[i]
                elif isinstance(whole, Opaque):
                    self.events.append(f"del {whole.key}[{key_of(key)}]")
                else:
                    raise Beyond("deletes from this kind of value")
            elif target[0] == "slice":
                whole = self.eval(target[2], env)
                if isinstance(whole, list):
                    del whole[slice(*(self.eval(p, env) if p else None for p in target[3:6]))]
            elif target[0] == "var":
                env.names.pop(target[2], None)

    def catches(self, names: tuple, kind: str) -> bool:
        return not names or self.script or any(n in _EVERYTHING or n == kind or kind in _FAMILIES.get(n, ()) for n in names)

    def do_tryexcept(self, s, env):
        _, line, body, handlers, other, last = s
        kinds = tuple(n for names, _, _ in handlers for n in (names or ("Error",)))
        self.trying.append(kinds)
        inside = True
        try:
            try:
                self.block(body, env)
                self.trying.pop()
                inside = False
                self.block(other, env)
            except Raised as e:
                if inside:
                    self.trying.pop()
                    inside = False
                found = next(((n, b) for names, n, b in handlers if self.catches(names, e.kind)), None)
                if found is None:
                    raise
                name, handler = found
                if name:
                    env.names[name] = e.value if e.value is not None else self.mystery(f"error {e.kind}")
                env.names["#error"] = e
                self.block(handler, env)
        finally:
            if inside:
                self.trying.pop()
            if last:
                self.block(last, env)

    def do_match(self, s, env):
        _, line, subject, cases, falls = s
        env.names.pop("#value", None)
        value = self.eval(subject, env) if subject else True
        start = None
        for i, (test, guard, _) in enumerate(cases):
            if test[0] == "any" and falls:
                continue
            if self.fits(test, value, env, subject is None) and (guard is None or self.truth(self.eval(guard, env))):
                start = i
                break
        if start is None:
            start = next((i for i, c in enumerate(cases) if c[0][0] == "any"), None) if falls else None
        if start is None:
            return
        try:
            for _, _, body in cases[start:]:
                self.block(body, env)
                if not falls:
                    return
        except _Break as b:
            if b.label:
                raise
            if not falls and self.language != "go":
                raise

    def fits(self, test: tuple, value: Any, env: Env, bare: bool = False) -> bool:
        kind = test[0]
        if kind == "any":
            return True
        if kind == "bind":
            env.names[test[1]] = value
            return True
        if kind == "either":
            return any(self.fits(t, value, env, bare) for t in test[1])
        if kind == "same":
            wanted = self.eval(test[1], env)
            if bare or isinstance(wanted, bool) and value is True:
                return self.truth(wanted)
            if isinstance(wanted, range) or isinstance(wanted, list) and not isinstance(value, list):
                return any(self.equal(value, x) for x in wanted)
            return self.equal(value, wanted)
        if kind == "tuple":
            if isinstance(value, Opaque):
                value = [Opaque(f"{value.key}[{i}]", self.world) for i in range(len(test[1]))]
            return isinstance(value, (list, tuple)) and len(value) == len(test[1]) and all(self.fits(t, v, env) for t, v in zip(test[1], value))
        if kind == "made":
            name, inner = test[1], test[2]
            if name in ("Some", "Ok"):
                empty = self.is_none(value) if name == "Some" else isinstance(value, Struct) and value.kind == "Err"
                if isinstance(value, Opaque) and name == "Ok":
                    empty = not self.mystery(f"{value.key} is ok").truth()
                return not empty and (not inner or self.fits(inner[0], value, env))
            if name == "Err":
                if isinstance(value, Opaque):
                    return not self.mystery(f"{value.key} is ok").truth() and (not inner or self.fits(inner[0], self.mystery(f"{value.key} error"), env))
                return isinstance(value, Struct) and value.kind == "Err" and (not inner or self.fits(inner[0], value.fields.get("0"), env))
            if isinstance(value, Struct):
                return value.kind.split(".")[-1] == name and all(self.fits(t, value.fields.get(str(i)), env) for i, t in enumerate(inner))
            found = self.mystery(f"{key_of(value)} is {name}")
            return found.truth() and all(self.fits(t, self.mystery(f"{key_of(value)} as {name}[{i}]"), env) for i, t in enumerate(inner))
        if kind == "within":
            low, high = self.eval(test[1], env) if test[1] else None, self.eval(test[2], env) if test[2] else None
            return (low is None or self.compare(">=", value, low, 0)) and (high is None or self.compare("<=" if test[3] else "<", value, high, 0))
        if kind == "unknown":
            found = self.mystery(f"{key_of(value)} fits {test[1]}")
            if found.truth():
                for name in test[2]:
                    env.names[name] = self.mystery(f"{key_of(value)}.{name}")
                return True
            return False
        raise Beyond(f"pattern {kind}")

    # ---- expressions ---------------------------------------------------------------------------

    def eval(self, x: tuple, env: Env) -> Any:
        self.left -= 1
        if self.left < 0:
            raise Slow()
        self.lines.add(x[1])
        return getattr(self, f"x_{x[0]}", self.x_other)(x, env)

    def x_other(self, x, env):
        if x[0] in ("if", "match", "scope", "for", "while", "cfor", "dowhile", "tryexcept", "return", "break", "continue", "assign", "aug", "expr", "many", "label", "def", "del", "assert", "pass", "value"):
            env.names.pop("#value", None)
            self.do(x, env)
            return env.names.pop("#value", None)
        raise Beyond(f"cannot compute {x[0]}")

    def x_raise(self, x, env):
        self.do_raise(x, env)

    def x_const(self, x, env):
        return x[2]

    def x_char(self, x, env):
        return Char(x[2])

    def x_var(self, x, env):
        name = x[2]
        at = env
        while at is not None:
            if name in at.names:
                return at.names[name]
            at = at.outer
        if self.receiver_has(name, env):
            return env.find("this").names["this"].fields[name]
        found = self.module.functions.get(name)
        if found is not None:
            return Closure(found.params, found, self.globals)
        this = env.find("this")
        if this is not None and not self.python and not self.script:
            owner = this.names["this"]
            if isinstance(owner, Opaque) and name in owner.changed:
                return owner.changed[name]
        if name in self.module.constants and name not in self.loading and name not in self.module.unsure:
            self.loading.add(name)
            try:
                value = self.eval(self.module.constants[name], self.globals)
            finally:
                self.loading.discard(name)
            self.globals.names[name] = value
            return value
        known = library.function(self, name)
        if known is None:
            self.unseen(name)
        return known if known is not None else Opaque(name, self.world)  # a name is only an assumption once something depends on it

    def x_unknown(self, x, env):
        parts = [key_of(self.eval(p, env)) for p in x[3]]
        return self.mystery(f"{x[2]}⟨{', '.join(parts)}⟩" if parts else x[2])

    def x_enter(self, x, env):
        value = self.eval(x[2], env)
        return value

    def x_typed(self, x, env):
        value = self.eval(x[2], env)
        if not library.is_a(self, value, x[3]):
            raise self.crash("panic", x[1])
        return value

    def x_isa(self, x, env):
        return library.is_a(self, self.eval(x[2], env), x[3])

    def x_typeof(self, x, env):
        value = self.eval(x[2], env)
        if isinstance(value, Opaque):
            return self.mystery(f"typeof {value.key}")
        return "undefined" if value is None else "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string" if isinstance(value, str) else "function" if isinstance(value, (Closure, Native)) else "object"

    def x_ref(self, x, env):
        """Java: `Integer::compare`, `String::length`, `this::check`."""
        name = x[3]
        if x[2][0] == "var" and x[2][2][:1].isupper():
            kind = x[2][2]
            if name == "new":
                return Native("new", lambda m, a, n, line: library.new(m, kind, a, n, None, line))
            known = library.function(self, f"{kind}.{name}")
            if known is not None:
                return known
            own = self.module.functions.get(f"{kind}.{name}")
            if own is not None:
                return Closure(own.params, own, self.globals)
            return Native(name, lambda m, a, n, line: m.method(a[0], name, a[1:], n, line, ("const", line, None), env, False))
        owner = self.eval(x[2], env)
        return Native(name, lambda m, a, n, line: m.method(owner, name, a, n, line, x[2], env, False))

    def x_assignx(self, x, env):
        inner = x[2]
        self.do(inner, env)
        return self.eval(inner[2] if inner[0] == "assign" else inner[3], env) if inner[0] in ("assign", "aug") else None

    def x_step(self, x, env):
        _, line, target, op, first = x
        before = self.eval(target, env)
        after = self.operate(op, before, 1, line)
        after = Char(after) if isinstance(before, Char) else after
        self.put(target, after, env)
        return after if first else before

    def x_block(self, x, env):
        env.names.pop("#value", None)
        self.block(x[2], env)
        return env.names.pop("#value", None)

    def x_cond(self, x, env):
        return self.eval(x[3] if self.truth(self.eval(x[2], env)) else x[4], env)

    def x_and(self, x, env):
        left = self.eval(x[2], env)
        return self.eval(x[3], env) if self.truth(left) else left if not self.strict else False

    def x_or(self, x, env):
        left = self.eval(x[2], env)
        return (left if not self.strict else True) if self.truth(left) else self.eval(x[3], env)

    def x_not(self, x, env):
        return not self.truth(self.eval(x[2], env))

    def x_coalesce(self, x, env):
        left = self.eval(x[2], env)
        return self.eval(x[3], env) if self.is_none(left) else left

    def x_neg(self, x, env):
        value = self.eval(x[2], env)
        return -(self.number(value, x[1]))

    def x_matches(self, x, env):
        return self.fits(x[3], self.eval(x[2], env), env)

    def x_try(self, x, env):
        value = self.eval(x[2], env)
        if value is None or isinstance(value, Struct) and value.kind == "Err":
            raise _Return(value)
        if isinstance(value, Opaque) and not self.mystery(f"{value.key} is ok").truth():
            raise _Return(Struct("Err", {"0": self.mystery(f"{value.key} error")}))
        return value

    def x_spread(self, x, env):
        return self.eval(x[2], env)

    def items_of(self, parts: tuple, env: Env) -> list:
        out = []
        for part in parts:
            if part[0] == "spread":
                out.extend(self.iterate(self.eval(part[2], env), part[1]))
            else:
                out.append(self.eval(part, env))
        return out

    def x_list(self, x, env):
        items = self.items_of(x[2], env)
        return Bag.of(items) if x[3] == "set" else tuple(items) if x[3] == "tuple" else items

    def x_dict(self, x, env):
        out = Map()
        for key, value in x[2]:
            if key is None:
                more = self.eval(value, env)
                if isinstance(more, dict):
                    out.update(more)
                elif isinstance(more, Struct):
                    out.update(more.fields)
                elif isinstance(more, Opaque):
                    out[f"…{more.key}"] = more
            else:
                out[hashable(self.eval(key, env))] = self.eval(value, env)
        return out

    def x_object(self, x, env):
        value = self.eval(x[3], env)
        fields = dict(value) if isinstance(value, dict) else {str(i): v for i, v in enumerate(value)}
        return Struct(x[2].lstrip("&*"), fields)

    def x_repeat(self, x, env):
        value, count = self.eval(x[2], env), self.whole_number(self.eval(x[3], env), x[1])
        if count > 100_000:
            raise Beyond("very large list")
        return [copy.deepcopy(value) if isinstance(value, (list, dict)) else value for _ in range(count)]

    def x_blank(self, x, env):
        return library.blank(self, x[3], self.whole_number(self.eval(x[2], env), x[1]), x[1])

    def x_range(self, x, env):
        low = self.eval(x[2], env) if x[2] else 0
        high = self.eval(x[3], env) if x[3] else None
        if isinstance(low, Char) or isinstance(high, Char):
            return [Char(i) for i in range(int(low), int(high) + x[4])]
        if isinstance(low, str) and isinstance(high, str) and len(low) == len(high) == 1:
            return [chr(i) for i in range(ord(low), ord(high) + x[4])]
        low = self.whole_number(low, x[1])
        return range(low, (self.whole_number(high, x[1]) + x[4]) if high is not None else low + 100_000)

    def x_fmt(self, x, env):
        out = "".join(self.text(self.eval(p, env)) for p in x[2])
        if len(out) > library.MOST_ITEMS:
            raise MemoryError("a text of that size")
        return out

    def x_format(self, x, env):
        value, style = self.eval(x[2], env), x[3]
        if isinstance(value, Opaque):
            return self.mystery(f"{value.key} as {style}")
        try:
            if self.language == "rust":
                return library.rust_format(self, value, style)
            return format(value, style)
        except (ValueError, TypeError):
            return self.mystery(f"{key_of(value)} as {style}")

    def x_lambda(self, x, env):
        return Closure(list(x[2]), x[3], env)

    def x_comp(self, x, env):
        _, line, kind, value, clauses = x
        inner, out = Env(env), []

        def step(i: int) -> None:
            if i == len(clauses):
                out.append((self.eval(value[0], inner), self.eval(value[1], inner)) if kind == "dict" else self.eval(value, inner))
                return
            clause = clauses[i]
            if clause[0] == "if":
                if self.truth(self.eval(clause[1], inner)):
                    step(i + 1)
                return
            for item in self.iterate(self.eval(clause[2], inner), line):
                self.left -= 1
                if self.left < 0:
                    raise Slow()
                self.put(clause[1], item, inner)
                step(i + 1)

        step(0)
        return Map({hashable(k): v for k, v in out}) if kind == "dict" else Bag.of(out) if kind == "set" else out

    def x_yield(self, x, env):
        value = self.eval(x[2], env)
        if self.outputs:
            self.outputs[-1].extend(self.iterate(value, x[1])) if x[3] else self.outputs[-1].append(value)
            return None
        raise Beyond("yields outside a generator")

    def x_attr(self, x, env):
        owner = self.eval(x[2], env)
        if x[4] and self.is_none(owner):
            return None
        if isinstance(owner, Native) or isinstance(owner, Opaque) and not owner.changed:
            dotted = library.constant(self, f"{owner.name if isinstance(owner, Native) else owner.key}.{x[3]}")
            if dotted is not None:
                return dotted
        return self.get_attr(owner, x[3], x[1])

    def get_attr(self, owner: Any, name: str, line: int) -> Any:
        if isinstance(owner, Opaque):
            if name in owner.changed:
                return owner.changed[name]
            if owner.missing:
                self.rely(owner, "none")
                raise self.crash(self.no_such(), line)
            if own(owner):
                mine = [f for f in self.module.functions.values() if f.name == name and f.owner and _PROPERTY.search(f.marks)]
                if len(mine) == 1:
                    return self.call_function(mine[0], [], {}, owner)
                self.unseen(name)
            return Opaque(f"{owner.key}.{name}", self.world)
        if isinstance(owner, Struct):
            if name in owner.fields:
                return owner.fields[name]
            method = self.module.functions.get(f"{owner.kind}.{name}")
            if method is not None and _PROPERTY.search(method.marks):
                return self.call_function(method, [], {}, owner)
            if method is not None:
                return Closure(method.params, method, self.globals, owner)
            return None if self.script else self.mystery(f"{key_of(owner)}.{name}")
        if owner is None:
            raise self.crash(self.no_such(), line)
        if isinstance(owner, dict) and self.script and not isinstance(owner, Bag):
            if name in owner:
                return owner[name]
        found = library.attribute(self, owner, name, line)
        if found is library.UNKNOWN:
            return self.mystery(f"{key_of(owner)}.{name}")
        return found

    def x_get(self, x, env):
        """Ruby: `a.b` may be a field or a call without arguments."""
        called = x[2]
        owner = self.eval(called[2], env)
        if called[4] and self.is_none(owner):
            return None
        return self.method(owner, called[3], [], {}, x[1], called[2], env, False)

    def x_index(self, x, env):
        whole, key = self.eval(x[2], env), self.eval(x[3], env)
        return self.get_index(whole, key, x[1])

    def get_index(self, whole: Any, key: Any, line: int) -> Any:
        if isinstance(whole, Opaque):
            name = f"[{key_of(key)}]"
            if name in whole.changed:
                return whole.changed[name]
            if whole.missing:
                self.rely(whole, "none")
                if self.language == "go":
                    raise Beyond("reads from something that may be a map without entries")
                raise self.crash("TypeError" if self.python or self.script else self.no_such(), line)
            return self.mystery(f"{whole.key}{name}")
        if isinstance(whole, Bag):
            raise Beyond("reads a set by position")
        if isinstance(whole, dict):
            if isinstance(key, Opaque):
                self.assumed.add(key.key)
                plain = key.pick()
                key = plain if plain in whole else key
            key = hashable(key)
            if key in whole:
                return whole[key]
            if isinstance(whole, Map) and whole.has_zero:
                value = whole.zero() if callable(whole.zero) else whole.zero
                if self.language in ("python", "cpp"):
                    whole[key] = value
                return value
            if any(isinstance(k, str) and k.startswith("…") for k in whole):
                return self.mystery(f"{key_of(whole)}[{key_of(key)}]")
            if self.python or self.language in ("rust", "csharp"):
                raise self.crash("KeyError", line)
            return None
        if isinstance(whole, (list, tuple, str, range, bytes)):
            if isinstance(key, Opaque):
                self.assumed.add(key.key)
            if isinstance(key, str) and self.script:
                found = library.attribute(self, whole, key, line) if not key.isdigit() else self.get_index(whole, int(key), line)
                return None if found is library.UNKNOWN else found
            if isinstance(key, range):
                return whole[key.start : key.stop]
            if self.python and not isinstance(key, (int, Opaque)):
                raise self.crash("TypeError", line)
            i = self.whole_number(key, line)
            if i < 0 and self.language in ("python", "ruby"):
                i += len(whole)
            if not 0 <= i < len(whole):
                if self.script or self.language in ("ruby", "php"):
                    return None
                if self.language in ("c", "cpp") and i == len(whole) and isinstance(whole, str):
                    return Char(0)
                raise self.crash("IndexError" if self.python else "IndexOutOfBounds", line)
            item = whole[i]
            return Char(ord(item)) if isinstance(whole, str) and self.chars else item
        if whole is None:
            raise self.crash("TypeError" if self.python or self.script else "NullPointerException", line)
        if isinstance(whole, Struct):
            name = key_of(key).strip("'")
            return whole.fields[name] if name in whole.fields else self.mystery(f"{key_of(whole)}[{name}]")
        if self.python and isinstance(whole, (int, float, bool)):
            raise self.crash("TypeError", line)
        raise Beyond("reads into this kind of value")

    def x_slice(self, x, env):
        whole = self.eval(x[2], env)
        parts = [self.eval(p, env) if p else None for p in x[3:6]]
        if isinstance(whole, Opaque):
            return self.mystery(f"{whole.key}[{':'.join('' if p is None else key_of(p) for p in parts)}]")
        if whole is None:
            raise self.crash("TypeError" if self.python else self.no_such(), x[1])
        if not isinstance(whole, (list, tuple, str, range, bytes)):
            raise Beyond("slices this kind of value")
        parts = [None if p is None else self.whole_number(p, x[1]) for p in parts]
        if self.language in ("go", "rust", "csharp") and not 0 <= (parts[0] or 0) <= (len(whole) if parts[1] is None else parts[1]) <= len(whole):
            raise self.crash("IndexOutOfBounds", x[1])
        if parts[2] == 0:
            raise self.crash("ValueError#builtin", x[1])
        out = whole[slice(*parts)]
        return list(out) if isinstance(out, range) else out

    def x_cast(self, x, env):
        return library.cast(self, x[2], self.eval(x[3], env), x[1])

    def x_new(self, x, env):
        _, line, kind, args, named, extra = x
        return library.new(self, kind, self.items_of(args, env), {k: self.eval(v, env) for k, v in named}, self.eval(extra, env) if extra else None, line)

    def make(self, kind: str, args: list, named: dict, line: int) -> Optional[Struct]:
        """An object of a class in this file."""
        start = next((self.module.functions[k] for k in (f"{kind}.__init__", f"{kind}.constructor", f"{kind}.{kind}", f"{kind}.initialize", f"{kind}.__construct", f"{kind}.init") if k in self.module.functions), None)
        known = start or kind in self.module.fields or any(k.startswith(f"{kind}.") for k in self.module.functions)
        if not known:
            return None
        made = Struct(kind, {k: self.eval(v, self.globals) for k, v in self.module.fields.get(kind, {}).items()})
        if start:
            self.call_function(start, args, named, made)
        elif args or named:
            made.fields.update({**{str(i): a for i, a in enumerate(args)}, **named})
        return made

    # ---- calls -------------------------------------------------------------------------------------

    def x_call(self, x, env, shown: bool = False):
        _, line, called, given, given_named = x
        if called[0] == "attr":
            owner_ir, name = called[2], called[3]
            owner = self.eval(owner_ir, env)
            if called[4] and self.is_none(owner):
                return None
            args = self.items_of(given, env)
            named = self.named(given_named, env)
            if name == "remove" and self.language == "java" and isinstance(owner, list) and given and given[0][0] == "call" and type(args[0]) is int:
                at = next((i for i, v in enumerate(owner) if self.equal(v, args[0])), None)  # an Integer object is a value, an int is a place
                return at is not None and owner.pop(at) is not None
            return self.method(owner, name, args, named, line, owner_ir, env, shown)
        if called[0] == "var":
            name = called[2]
            holder = env.find(name)
            if holder is None:
                args, named = self.items_of(given, env), self.named(given_named, env)
                return self.free(name, args, named, line, env, shown)
            function = holder.names[name]
        else:
            function = self.eval(called, env)
        args, named = self.items_of(given, env), self.named(given_named, env)
        return self.invoke(function, args, line, named, shown)

    def named(self, given: tuple, env: Env) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for name, value in given:
            value = self.eval(value, env)
            if name == "**":
                out.update(value if isinstance(value, dict) else {"**": value})
            else:
                out[name] = value
        return out

    def free(self, name: str, args: list, named: dict, line: int, env: Env, shown: bool) -> Any:
        """A call by name alone."""
        found = self.module.functions.get(name)
        this = None
        if found is None and not self.python and not self.script:
            this = env.find("this")
            this = this.names["this"] if this else None
            method = [f for f in self.module.functions.values() if f.name == name and len(f.params) == len(args)]
            found = method[0] if len({f.owner for f in method}) == 1 else None
        if found is not None and (not found.receiver or this is not None):
            return self.call_function(found, args, named, this)
        known = library.function(self, name)
        if known is not None:
            return self.known(known, args, named, line, name, shown)
        if name[:1].isupper() or name in self.module.fields:
            made = self.make(name, args, named, line)
            if made is not None:
                return made
            if name.endswith(("Error", "Exception", "Warning")) or name in ("Exception",):
                return Struct(name, {str(i): a for i, a in enumerate(args)})
            if self.language == "rust" and name in ("Some", "Ok") and args:
                return args[0]
            if name == "Err":
                return Struct("Err", {"0": args[0] if args else None})
        self.unseen(name)
        return self.ask(name, args, named, line, shown)

    def known(self, native: Native, args, named, line, name, shown) -> Any:
        try:
            out = native.run(self, args, named, line)
        except (Raised, Beyond, Slow, _Return, RecursionError):
            raise
        except (TypeError, ValueError, IndexError, KeyError, AttributeError, OverflowError, ZeroDivisionError, StopIteration, re_error):
            out = library.UNKNOWN
        return self.ask(name, args, named, line, shown) if out is library.UNKNOWN else out

    def method(self, owner: Any, name: str, args: list, named: dict, line: int, owner_ir: tuple, env: Env, shown: bool) -> Any:
        if owner is None:
            if self.language == "go":
                return self.ask(f"nil.{name}", args, named, line, shown)
            found = library.on_nothing(self, name, args, line)
            if found is not library.UNKNOWN:
                return found
            raise self.crash(self.no_such(), line)
        if isinstance(owner, Struct):
            field = owner.fields.get(name)
            if isinstance(field, (Closure, Native)):
                return self.invoke(field, args, line, named)
            found = self.module.functions.get(f"{owner.kind}.{name}")
            if found is not None:
                return self.call_function(found, args, named, owner)
        if isinstance(owner, dict) and not isinstance(owner, Bag) and self.script and isinstance(owner.get(name), (Closure, Native)):
            return self.invoke(owner[name], args, line, named)
        if isinstance(owner, Native):
            known = library.function(self, f"{owner.name}.{name}")
            if known is not None:
                return self.known(known, args, named, line, known.name, shown)
        if isinstance(owner, Opaque):
            if isinstance(owner.changed.get(name), (Closure, Native)):
                return self.invoke(owner.changed[name], args, line, named)
            if owner_ir[0] == "var" and owner_ir[2] in ("self", "this", "cls", "super") or own(owner) or owner_ir[0] == "var" and any(k.startswith(f"{owner_ir[2]}.") for k in self.module.functions):
                mine = [f for f in self.module.functions.values() if f.name == name and f.owner and (own(owner) or f.owner == owner_ir[2])]
                if len(mine) == 1 and owner_ir[2] != "super":
                    return self.call_function(mine[0], args, named, owner)
                if own(owner):
                    self.unseen(name)
            known = library.function(self, f"{owner.key}.{name}")
            if known is not None:
                return self.known(known, args, named, line, f"{owner.key}.{name}", shown)
            if owner.missing:
                self.rely(owner, "none")
                raise self.crash(self.no_such(), line)
            found = library.on_mystery(self, owner, name, args, line)
            if found is not library.UNKNOWN:
                return found
            self.touched = owner
            try:
                return self.ask(f"{owner.key}.{name}", args, named, line, shown)
            finally:
                self.touched = None
        found = library.UNKNOWN
        root = owner_ir
        while root[0] == "call" and root[2][0] == "attr":  # sb.append(a).append(b) changes sb
            root = root[2][2]
        try:
            found = library.method(self, owner, name, args, named, line, lambda value: self.put(root, value, env) if root[0] in ("var", "attr", "index") else None)
        except (Raised, Beyond, Slow, _Return, RecursionError):
            raise
        except (TypeError, ValueError, IndexError, KeyError, AttributeError, OverflowError, ZeroDivisionError, StopIteration, re_error):
            found = library.UNKNOWN
        if found is not library.UNKNOWN:
            return found
        if self.python and isinstance(owner, (int, float, bool, str, list, tuple, dict)) and not hasattr({Map: dict, Bag: set}.get(type(owner), type(owner)), name):
            raise self.crash("AttributeError", line)
        return self.ask(f"{key_of(owner)}.{name}", args, named, line, shown)

    def invoke(self, function: Any, args: list, line: int = 0, named: Optional[dict] = None, shown: bool = False) -> Any:
        if isinstance(function, Closure):
            if isinstance(function.body, Function):
                if function.env is self.globals:
                    return self.call_function(function.body, args, named or {}, function.owner)
                env = Env(function.env)
                self.bind(function.params, args, named or {}, env)
                return self._inside(function.body.body, env, function.body.generator)
            env = Env(function.env, own=False)
            params = function.params
            if len(params) > 1 and len(args) == 1 and isinstance(args[0], (tuple, list)) and self.language in ("ruby", "kotlin", "rust", "scala", "python") and not self.python:
                args = list(args[0])
            for param in params:  # inner names hide outer ones
                env.names.setdefault(param.name, None)
            self.bind(params, args[: len(params)] if not any(p.kind for p in params) else args, named or {}, env)
            return self._inside(function.body, env)
        if isinstance(function, Native):
            return self.known(function, args, named or {}, line, function.name, shown)
        if isinstance(function, Opaque):
            if function.missing:
                self.rely(function, "none")
                raise self.crash("TypeError" if self.python or self.script else self.no_such(), line)
            return self.ask(function.key, args, named or {}, line, shown)
        if function is None or isinstance(function, (int, str, list, dict)):
            raise self.crash("TypeError" if self.python or self.script else self.no_such(), line)
        raise Beyond("calls this kind of value")

    def _inside(self, body: tuple, env: Env, generator: bool = False) -> Any:
        self.depth += 1
        if self.depth > self.deepest:
            self.depth -= 1
            raise Slow() if self.small else Beyond("it calls itself more often than can be followed")
        if generator:
            self.outputs.append([])
        try:
            self.block(body, env)
            return self.outputs[-1] if generator else env.names.get("#value")
        except _Return as r:
            return self.outputs[-1] if generator else r.value
        finally:
            if generator:
                self.outputs.pop()
            self.depth -= 1

    # ---- what values mean -------------------------------------------------------------------------------

    def truth(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, Opaque):
            self.rely(value, "true")
            self.world.shared.may_miss(value.key)
            return value.truth()
        if value is None:
            return False
        if self.script:
            return not (value == "" and isinstance(value, str) or isinstance(value, (int, float)) and (value == 0 or value != value))
        if self.language in ("ruby", "lua"):
            return True
        if self.language == "php" and value == "0":
            return False
        if isinstance(value, Struct):
            return True
        return bool(value)

    def is_none(self, value: Any) -> bool:
        if isinstance(value, Opaque):
            self.rely(value, "none")
            self.world.shared.may_miss(value.key)
            return value.missing
        return value is None

    def equal(self, a: Any, b: Any) -> bool:
        if a is None or b is None:
            other = b if a is None else a
            return self.is_none(other) or other == 0 and self.language in ("c", "cpp") and not isinstance(other, (str, bool))
        if isinstance(a, Opaque) or isinstance(b, Opaque):
            if isinstance(a, Opaque) and isinstance(b, Opaque):
                if a.key == b.key:
                    return True
                self.assumed.update((a.key, b.key))
                return not a.missing and not b.missing and self.world.roll(" == ".join(sorted((a.key, b.key))), 2) == 0
            one, other = (a, b) if isinstance(a, Opaque) else (b, a)
            self.rely(one, "value")
            if isinstance(other, bool):
                return one.truth() == other
            if isinstance(other, (int, float, str)):
                self.world.shared.compared(one.key, other)
                return not one.missing and one.pick() == (str(other) if isinstance(other, Char) else other)
            return self.world.roll(f"{one.key} == {key_of(other)}", 2) == 0
        if isinstance(a, Char) != isinstance(b, Char) and (isinstance(a, str) or isinstance(b, str)):
            return self.text(a) == self.text(b)
        if self.script and isinstance(a, (list, dict)) and isinstance(b, (list, dict)):
            return a is b
        if isinstance(a, bool) != isinstance(b, bool) and not self.python and self.language not in ("c", "cpp"):
            return False
        if isinstance(a, (list, tuple, range)) and isinstance(b, (list, tuple, range)):
            if self.python and isinstance(a, list) != isinstance(b, list):
                return False
            return len(a) == len(b) and all(self.equal(x, y) for x, y in zip(a, b))
        if isinstance(a, Struct) and isinstance(b, Struct):
            if a.kind == "#at" and b.kind == "#at":
                return a.fields["i"] == b.fields["i"]
            return a is b or a.kind == b.kind and a.fields.keys() == b.fields.keys() and all(self.equal(v, b.fields[k]) for k, v in a.fields.items())
        if isinstance(a, dict) and isinstance(b, dict):
            return len(a) == len(b) and all(k in b and self.equal(v, b[k]) for k, v in a.items())
        if isinstance(a, str) != isinstance(b, str):
            return False
        return a == b

    def number(self, value: Any, line: int = 0) -> Any:
        if isinstance(value, Opaque):
            self.rely(value, "value")
            return value.number()
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return value
        if self.script and value is None:
            return math.nan
        if self.script and isinstance(value, str):
            try:
                return library.tidy(float(value)) if value.strip() else 0
            except ValueError:
                return math.nan
        if value is None:
            raise self.crash("TypeError" if self.python else "NullPointerException", line)
        if self.python:
            raise self.crash("TypeError", line)
        raise Beyond(f"needs a number, not a {type(value).__name__}")

    def whole_number(self, value: Any, line: int = 0) -> int:
        found = self.number(value, line)
        if found != found or found in (math.inf, -math.inf):
            raise Beyond("not a whole number")
        return int(found)

    def text(self, value: Any) -> str:
        """How the language itself writes a value into a text."""
        if isinstance(value, str):
            return value
        if isinstance(value, Char):
            return str(value)
        if isinstance(value, Opaque):
            self.assumed.add(value.key)
            return f"‹{value.key}›"
        return library.text(self, value)

    def iterate(self, value: Any, line: int = 0) -> Any:
        if isinstance(value, (list, tuple, range)):
            return value
        if isinstance(value, str):
            return [Char(ord(c)) for c in value] if self.chars else list(value)
        if isinstance(value, Bag):
            items = list(value.values())
            return sorted(items, key=library.order_key(self)) if value.ordered else items
        if isinstance(value, dict):
            keys = sorted(value, key=library.order_key(self)) if isinstance(value, Map) and value.ordered else list(value)
            return keys if self.python or self.language == "go" else [(k, value[k]) for k in keys] if self.language != "php" else [value[k] for k in keys]
        if isinstance(value, bytes):
            return list(value)
        if isinstance(value, Opaque):
            self.assumed.add(value.key)
            if value.missing:
                self.rely(value, "none")
                raise self.crash("TypeError" if self.python or self.script else self.no_such(), line)
            return value.items()
        if value is None:
            if self.language == "go":
                return []
            raise self.crash("TypeError" if self.python or self.script else self.no_such(), line)
        if isinstance(value, int) and self.language == "go":
            return range(value)
        if self.python and isinstance(value, (int, float)):
            raise self.crash("TypeError", line)
        raise Beyond("walks over this kind of value")

    def x_bin(self, x, env):
        return self.operate(x[2], self.eval(x[3], env), self.eval(x[4], env), x[1])

    def compare(self, op: str, a: Any, b: Any, line: int) -> bool:
        if isinstance(a, Opaque) or isinstance(b, Opaque):
            for one, other in ((a, b), (b, a)):
                if isinstance(one, Opaque) and isinstance(other, (int, float, str)) and not isinstance(other, bool):
                    self.rely(one, "value")
                    self.world.shared.compared(one.key, other)
            if isinstance(a, str) or isinstance(b, str):
                a, b = (str(v.pick()) if isinstance(v, Opaque) else v for v in (a, b))
            else:
                a, b = (self.number(v, line) if isinstance(v, Opaque) else v for v in (a, b))
            for v in (a, b):
                if isinstance(v, Opaque):
                    self.rely(v, "value")
        if a is None or b is None:
            if self.script:
                a, b = 0 if a is None else a, 0 if b is None else b
                return False
            if self.language == "rust":
                a, b = (a is not None, a if a is not None else 0), (b is not None, b if b is not None else 0)
            else:
                raise self.crash("TypeError" if self.python else "NullPointerException", line)
        if isinstance(a, str) != isinstance(b, str):
            if self.script:
                a, b = self.number(a), self.number(b)
            elif isinstance(a, Char) or isinstance(b, Char):
                a, b = self.text(a), self.text(b)
            elif self.python:
                raise self.crash("TypeError", line)
            else:
                raise Beyond("compares a text with a number")
        if isinstance(a, Bag) and isinstance(b, Bag):
            left, right = set(a), set(b)
            return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            for p, q in zip(a, b):
                if not self.equal(p, q):
                    return self.compare(op[0], p, q, line)
            a, b = len(a), len(b)
        elif isinstance(a, (dict, Struct)) or isinstance(b, (dict, Struct)):
            return self.mystery(f"{key_of(a)} {op} {key_of(b)}").truth()
        elif isinstance(a, (list, tuple)) != isinstance(b, (list, tuple)):
            if self.python:
                raise self.crash("TypeError", line)
            raise Beyond("compares a list with something else")
        return a < b if op == "<" else a <= b if op == "<=" else a > b if op == ">" else a >= b

    def operate(self, op: str, a: Any, b: Any, line: int) -> Any:
        if op == "==":
            return self.equal(a, b)
        if op == "!=":
            return not self.equal(a, b)
        if op in ("<", ">", "<=", ">="):
            return self.compare(op, a, b, line)
        if op in ("is", "isnot"):
            if b is None or a is None:
                found = self.is_none(a if b is None else b)
            else:
                found = a is b or isinstance(a, bool) and a == b and isinstance(b, bool) or isinstance(a, Opaque) and self.equal(a, b)
            return found == (op == "is")
        if op in ("in", "notin", "!in"):
            return self.holds(b, a, line) == (op == "in")
        if op in ("loose==", "loose!="):
            if isinstance(a, str) != isinstance(b, str) and isinstance(a, (str, int, float)) and isinstance(b, (str, int, float)):
                a, b = self.number(a, line), self.number(b, line)
            return self.equal(a, b) == (op == "loose==")
        if op == "<=>":
            return 0 if self.equal(a, b) else -1 if self.compare("<", a, b, line) else 1
        return library.arithmetic(self, op, a, b, line)

    def holds(self, whole: Any, item: Any, line: int = 0) -> bool:
        if isinstance(whole, Opaque):
            if whole.missing:
                self.rely(whole, "none")
                raise self.crash("TypeError", line)
            return self.mystery(f"{key_of(item)} in {whole.key}").truth()
        if isinstance(whole, str):
            if isinstance(item, Opaque):
                return self.mystery(f"{item.key} in {whole!r}").truth()
            if item is None or self.python and not isinstance(item, str):
                raise self.crash("TypeError", line)
            return self.text(item) in whole
        if isinstance(whole, dict):
            if isinstance(item, Opaque):
                for x in list(whole)[:12]:
                    if isinstance(x, (int, float, str)) and not isinstance(x, bool):
                        self.world.shared.compared(item.key, x)
                self.assumed.add(item.key)
                return item.pick() in whole or hashable(item) in whole
            if self.script and not isinstance(whole, Bag):
                return self.text(item) in {self.text(k) for k in whole}
            return hashable(item) in whole
        if whole is None:
            raise self.crash("TypeError", line)
        if isinstance(whole, range):
            return self.number(item, line) in whole
        return any(self.equal(x, item) for x in self.iterate(whole, line))


def _names(target: tuple) -> List[str]:
    return [target[2]] if target[0] == "var" else [n for t in target[2] for n in _names(t)] if target[0] == "list" else []
