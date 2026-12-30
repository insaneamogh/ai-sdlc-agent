"""Computes a function for every input at once, with a solver (Z3), instead of trying inputs one by one.

It either proves that two versions always do the same, or finds the rare input on which they do not. That input is then computed
the ordinary way, so a mistake here can never become a finding. Loops over unknown lengths are out of reach: it says so.
Whole numbers are treated as endless, without overflow.
"""

import hashlib
import time
from fractions import Fraction
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

try:
    import z3
except ImportError:  # the rest works without a solver
    z3 = None

from app.proof import sight, library
from app.proof.behaviour import _BOOL, _NUMBER, _REAL, _TEXT, Tried, _pair, watch
from app.proof.ir import Function, Module, walk
from app.proof.machine import EFFECTS, Beyond, Machine, Raised, Slow
from app.proof.values import Bag, Map, Opaque, Shared, Struct, key_of

MAX_PATHS = 160
CHECK_MS = 400


class GiveUp(Exception):
    pass


class Sym:
    """A number or text that is not known yet."""

    __slots__ = ("x",)
    symbolic = True

    def __init__(self, x):
        self.x = z3.simplify(x)

    @property
    def is_text(self) -> bool:
        return self.x.sort() == z3.StringSort()

    def __repr__(self) -> str:
        text = " ".join(self.x.sexpr().split())
        return f"${text}" if len(text) < 120 else f"${text[:60]}#{hashlib.blake2b(text.encode(), digest_size=8).hexdigest()}"

    def __bool__(self):
        raise GiveUp("used as true or false")

    def __eq__(self, other):
        raise GiveUp("compared outside the solver")

    def __hash__(self):
        raise GiveUp("used as a key")

    def __neg__(self):
        return Sym(-self.x)

    def __copy__(self):
        return self

    def __deepcopy__(self, _):
        return self


def _has_unknown(value: Any, depth: int = 0) -> bool:
    if isinstance(value, (Sym, Opaque)):
        return True
    inside = value.fields.values() if isinstance(value, Struct) else value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ()
    return depth < 8 and any(_has_unknown(x, depth + 1) for x in inside)


class _World:
    """Answers every question about unknown things with a fork: once yes, once no."""

    def __init__(self, paths: "_Paths", shared: Shared):
        self.paths, self.shared, self.seed = paths, shared, 0

    def roll(self, key: str, sides: int) -> int:
        kind, _, rest = key.partition(" ")
        if kind in ("none", "fails"):
            return 0 if self.paths.branch(z3.Bool(key)) else 1
        if kind == "true":
            return 1 if self.paths.branch(z3.Bool(key)) else 0
        if " == " in key:
            return 0 if self.paths.branch(z3.Bool(key)) else 1
        raise GiveUp(f"depends on the {kind} of something unknown")


class _Paths:
    def __init__(self, deadline: float):
        self.deadline = deadline
        self.start([])
        self.later: List[List[bool]] = []

    def start(self, prefix: List[bool]) -> None:
        self.prefix, self.taken, self.facts = prefix, [], []

    def branch(self, test) -> bool:
        test = z3.simplify(test)
        if z3.is_true(test) or z3.is_false(test):
            return z3.is_true(test)
        at = len(self.taken)
        if at < len(self.prefix):
            choice = self.prefix[at]
        else:
            yes, no = self.possible(test), self.possible(z3.Not(test))
            if not yes and not no:
                raise GiveUp("contradiction")
            choice = yes
            if yes and no:
                self.later.append([*self.taken, False])
        self.taken.append(choice)
        self.facts.append(test if choice else z3.Not(test))
        return choice

    def possible(self, test) -> bool:
        if time.monotonic() > self.deadline:
            raise GiveUp("out of time")
        solver = z3.Solver()
        solver.set("timeout", CHECK_MS)
        solver.add(*self.facts, test)
        return solver.check() != z3.unsat


class _Symbolic(Machine):
    def __init__(self, module: Module, paths: _Paths, shared: Shared):
        super().__init__(module, _World(paths, shared), 6_000)
        self.paths = paths

    def real(self, value: Any):
        """The solver's form of a number, or None."""
        if isinstance(value, Sym):
            return None if value.is_text else value.x
        if isinstance(value, Opaque):
            if value.missing:
                raise self.crash("TypeError" if self.python else self.no_such(), 0)
            self.assumed.add(value.key)
            return z3.Real(f"num {value.key}")
        if isinstance(value, bool):
            return z3.IntVal(int(value))
        if isinstance(value, int):
            return z3.IntVal(int(value))
        if isinstance(value, float) and value == value and abs(value) != float("inf"):
            return z3.RealVal(Fraction(value))
        return None

    def words(self, value: Any):
        if isinstance(value, Sym):
            return value.x if value.is_text else None
        if isinstance(value, Opaque):
            return z3.String(f"text {value.key}")
        return z3.StringVal(value) if isinstance(value, str) and value.isascii() else None

    def truth(self, value):
        if isinstance(value, Sym):
            return self.paths.branch(value.x != ("" if value.is_text else 0)) if self.language not in ("ruby", "lua") else True
        return super().truth(value)

    def number(self, value, line=0):
        if isinstance(value, Opaque):
            return Sym(self.real(value))
        if isinstance(value, Sym):
            if value.is_text:
                raise GiveUp("a text as a number")
            return value
        return super().number(value, line)

    def whole_number(self, value, line=0):
        value = self.number(value, line)
        if isinstance(value, Sym):
            raise GiveUp("a place or a size that is not known")
        return super().whole_number(value, line)

    def text(self, value):
        if _has_unknown(value):
            raise GiveUp("text of an unknown value")
        return super().text(value)

    def ask(self, name, args, named=(), line=0, shown=False):
        """A call that may change what it is given: from then on, that is something else."""
        owner = self.touched
        changed = [a for a in (owner, *args) if isinstance(a, Opaque)] if shown or name.rsplit(".", 1)[-1].lower().startswith(EFFECTS) else []
        kept = [(a, a.key) for a in changed]
        made = ", ".join(map(key_of, args))
        out = super().ask(name, args, named, line, shown)
        for a, key in kept:
            if a.key == key:
                a.key = f"{key} after {name.rsplit('.', 1)[-1]}({made})"
        return out

    def x_fmt(self, x, env):
        parts = [self.eval(p, env) for p in x[2]]
        return "".join(super(_Symbolic, self).text(p) for p in parts) if not any(map(_has_unknown, parts)) else self.mystery(f"text({', '.join(map(key_of, parts))})")

    def equal(self, a, b):
        if not any(isinstance(v, Sym) for v in (a, b)) and not (isinstance(a, Opaque) != isinstance(b, Opaque) and not isinstance(a if isinstance(b, Opaque) else b, (bool, type(None), list, dict, Struct, tuple))):
            return super().equal(a, b)
        if a is None or b is None:
            return False
        if isinstance(a, bool) != isinstance(b, bool):
            raise GiveUp("compares yes or no with a number")
        for v in (a, b):
            if isinstance(v, Opaque) and v.missing:
                return False
        texts = isinstance(a, str) or isinstance(b, str) or any(isinstance(v, Sym) and v.is_text for v in (a, b))
        x, y = (self.words(a), self.words(b)) if texts else (self.real(a), self.real(b))
        if x is None or y is None:
            raise GiveUp("compares different kinds")
        return self.paths.branch(x == y)

    def compare(self, op, a, b, line):
        if not any(isinstance(v, (Sym, Opaque)) for v in (a, b)):
            return super().compare(op, a, b, line)
        x, y = self.real(a), self.real(b)
        if x is None or y is None:
            raise GiveUp("orders something that is not a number")
        return self.paths.branch(x < y if op == "<" else x <= y if op == "<=" else x > y if op == ">" else x >= y)

    def operate(self, op, a, b, line):
        if op in ("==", "!=", "<", ">", "<=", ">=", "is", "isnot", "in", "notin", "!in", "<=>", "loose==", "loose!=") or not any(isinstance(v, (Sym, Opaque)) for v in (a, b)):
            return super().operate(op, a, b, line)
        if op == "+" and (isinstance(a, str) or isinstance(b, str) or any(isinstance(v, Sym) and v.is_text for v in (a, b))):
            if any(isinstance(v, (int, float)) for v in (a, b)) or any(isinstance(v, Sym) and not v.is_text for v in (a, b)):
                raise GiveUp("adds a number to a text")
            x, y = self.words(a), self.words(b)
            if x is None or y is None:
                raise GiveUp("text outside the solver")
            return Sym(z3.Concat(x, y))
        # An unknown value may be a text or a list, and then `a + b` is not `b + a`. So this stays a question of its own.
        loose = op == "+" and (isinstance(a, Opaque) or isinstance(b, Opaque))
        if loose or isinstance(a, (list, tuple, dict, str)) or isinstance(b, (list, tuple, dict, str)):
            return self.mystery(f"({key_of(a)} {op} {key_of(b)})")
        x, y = self.real(a), self.real(b)
        if x is None or y is None:
            raise GiveUp("arithmetic with something that is not a number")
        if op in ("+", "-", "*"):
            return Sym(x + y if op == "+" else x - y if op == "-" else x * y)
        if op == "**" and isinstance(b, int) and 0 <= b <= 4:
            out = z3.IntVal(1)
            for _ in range(b):
                out = out * x
            return Sym(out)
        whole = z3.is_int(x) and z3.is_int(y)
        if op in ("/", "//", "%"):
            if self.paths.branch(y == 0):
                if self.script or not self.python and not whole:
                    raise GiveUp("divides by zero into Infinity")
                raise self.crash("ZeroDivisionError", line)
            if op == "/" and (self.python or self.script or not whole):
                return Sym(z3.ToReal(x) / (z3.ToReal(y) if z3.is_int(y) else y) if z3.is_int(x) else x / (z3.ToReal(y) if z3.is_int(y) else y))
            if whole and not self.paths.branch(y > 0):
                raise GiveUp("divides by a negative number")
            if whole and self.language in ("python", "ruby"):
                return Sym(x / y if op != "%" else x % y)
            if whole:
                return Sym(z3.If(x >= 0, x / y, -(-x / y)) if op != "%" else z3.If(x >= 0, x % y, -(-x % y)))
        raise GiveUp(f"computes {op}")

    def cast_symbol(self, kind: str, value: Sym):
        if kind in library._REAL:
            return Sym(z3.ToReal(value.x)) if not value.is_text and z3.is_int(value.x) else value
        if kind in library._WHOLE and not value.is_text:
            return value if z3.is_int(value.x) else Sym(z3.If(value.x >= 0, z3.ToInt(value.x), -z3.ToInt(-value.x)))
        if kind in ("char", "byte", "rune", "Char") or value.is_text != (kind in ("string", "String", "str")):
            raise GiveUp("turns one kind into another")
        return value

    def iterate(self, value, line=0):
        if isinstance(value, (Sym, Opaque)):
            raise GiveUp("walks over something unknown")
        return super().iterate(value, line)

    def holds(self, whole, item, line=0):
        if isinstance(item, (Sym, Opaque)) and isinstance(whole, (list, tuple, dict)):
            return any(self.equal(item, x) for x in (whole.values() if isinstance(whole, Bag) else whole))
        if isinstance(whole, Sym) or isinstance(item, Sym):
            x, y = self.words(whole), self.words(item)
            if x is None or y is None:
                raise GiveUp("looks for something unknown")
            return self.paths.branch(z3.Contains(x, y))
        return super().holds(whole, item, line)

    def get_index(self, whole, key, line):
        if isinstance(key, (Sym, Opaque)) and isinstance(whole, dict) and not isinstance(whole, Bag):
            for k, v in whole.items():
                if self.equal(key, k):
                    return v
            if isinstance(whole, Map) and whole.has_zero:
                raise GiveUp("a missing key")
            if self.python or self.language in ("rust", "csharp"):
                raise self.crash("KeyError", line)
            return None
        if isinstance(whole, Sym):
            raise GiveUp("reads one character of an unknown text")
        return super().get_index(whole, key, line)

    def free(self, name, args, named, line, env, shown):
        if any(isinstance(a, (Sym, Opaque)) for a in args) and name in ("abs", "Math.abs", "len", "str", "int", "float", "bool", "round", "sorted", "sum", "list", "set", "tuple", "dict", "isinstance"):
            if name == "abs" and self.real(args[0]) is not None:
                x = self.real(args[0])
                return Sym(z3.If(x >= 0, x, -x))
            if name == "len" and isinstance(args[0], Sym) and args[0].is_text:
                return Sym(z3.Length(args[0].x))
            if name == "bool":
                return self.truth(args[0])
            return self.ask(name, args, named, line, shown)
        return super().free(name, args, named, line, env, shown)

    def method(self, owner, name, args, named, line, owner_ir, env, shown):
        if isinstance(owner, Sym):
            if owner.is_text and name in ("startswith", "startsWith", "starts_with", "endswith", "endsWith", "ends_with", "includes", "contains") and len(args) == 1 and self.words(args[0]) is not None:
                other = self.words(args[0])
                return self.paths.branch(z3.Contains(owner.x, other) if name in ("includes", "contains") else z3.PrefixOf(other, owner.x) if name[0] == "s" else z3.SuffixOf(other, owner.x))
            if owner.is_text and name in ("length", "size", "len") and not args:
                return Sym(z3.Length(owner.x))
            return self.ask(f"{key_of(owner)}.{name}", args, named, line, shown)
        if name in ("equals", "eq", "Equals") and len(args) == 1:
            return self.equal(owner, args[0])
        return super().method(owner, name, args, named, line, owner_ir, env, shown)

    def get_attr(self, owner, name, line):
        if isinstance(owner, Sym):
            return Sym(z3.Length(owner.x)) if owner.is_text and name in ("length", "Length") else self.mystery(f"{key_of(owner)}.{name}")
        return super().get_attr(owner, name, line)


class _End(NamedTuple):
    kind: str
    value: Any
    error: str
    events: tuple
    args: tuple
    facts: tuple


def _arguments(function: Function, world: _World) -> List[Any]:
    out = []
    for p in function.params:
        kind = p.type
        if p.kind or p.target is not None:
            raise GiveUp("takes any number of arguments")
        plain = not any(c in kind for c in "[<|?*") and "Optional" not in kind
        if plain and _BOOL.search(kind):
            out.append(world.paths.branch(z3.Bool(f"arg {p.name}")))
        elif plain and _REAL.search(kind) or plain and kind == "number":
            out.append(Sym(z3.Real(f"arg {p.name}")))
        elif plain and _NUMBER.search(kind):
            out.append(Sym(z3.Int(f"arg {p.name}")))
        elif plain and _TEXT.search(kind):
            out.append(Sym(z3.String(f"arg {p.name}")))
        else:
            out.append(Opaque(p.name, world))
    return out


def _ends(module: Module, function: Function, like: Function, shared: Shared, deadline: float) -> List[_End]:
    paths, ends = _Paths(deadline), []
    todo: List[List[bool]] = [[]]
    unsigned = [p.name for p in like.params if p.type[:1] == "u" and _NUMBER.search(p.type)]
    while todo:
        if len(ends) >= MAX_PATHS:
            raise GiveUp("too many ways through")
        paths.start(todo.pop())
        paths.later = []
        machine = _Symbolic(module, paths, shared)
        given = _arguments(like, machine.world)
        paths.facts += [z3.Int(f"arg {n}") >= 0 for n in unsigned]
        kind, value, error = "gives", None, ""
        this = Opaque(function.receiver, machine.world) if function.receiver else None
        try:
            value = machine.call_function(function, given, {}, this)
        except Raised as e:
            kind, error, value = "raises", e.kind, e.value if isinstance(e.value, Struct) else None
        except (Beyond, Slow, RecursionError) as e:
            raise GiveUp(str(e) or "too long") from None
        except (TypeError, ValueError, AttributeError, KeyError, IndexError, OverflowError, ArithmeticError, z3.Z3Exception) as e:
            raise GiveUp(f"{type(e).__name__}: {e}") from None
        if machine.hidden:
            raise GiveUp("what changed is reached only through something unknown")
        ends.append(_End(kind, value, error, tuple(machine.events), (*given, this), tuple(paths.facts)))
        todo += paths.later
    return ends


def _apart(a: Any, b: Any, depth: int = 0, seen: Optional[set] = None):
    """A condition for two results being different; True or False when that is already clear."""
    if depth > 12:
        return True
    if isinstance(a, (Opaque, Struct, list, dict)) and not isinstance(b, Sym):
        seen = set() if seen is None else seen
        if (id(a), id(b)) in seen:
            return False
        seen.add((id(a), id(b)))
    if isinstance(a, Sym) or isinstance(b, Sym):
        def form(v):
            if isinstance(v, Sym):
                return v.x
            if isinstance(v, bool) or v is None:
                return None
            if isinstance(v, (int, float)):
                return z3.RealVal(Fraction(v)) if isinstance(v, float) else z3.IntVal(int(v))
            return z3.StringVal(v) if isinstance(v, str) and v.isascii() else None

        x, y = form(a), form(b)
        if x is None or y is None or (x.sort() == z3.StringSort()) != (y.sort() == z3.StringSort()):
            return True
        return x != y
    if isinstance(a, Opaque) and isinstance(b, Opaque):
        if a.key != b.key or a.changed.keys() != b.changed.keys():
            return True
        return _any([_apart(a.changed[k], b.changed[k], depth + 1, seen) for k in a.changed])
    if isinstance(a, bool) != isinstance(b, bool) or type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return True
    if isinstance(a, Bag):
        return key_of(a) != key_of(b)
    if isinstance(a, dict):
        return True if a.keys() != b.keys() else _any([_apart(v, b[k], depth + 1, seen) for k, v in a.items()])
    if isinstance(a, (list, tuple)):
        return True if len(a) != len(b) else _any([_apart(x, y, depth + 1, seen) for x, y in zip(a, b)])
    if isinstance(a, Struct):
        return True if a.kind != b.kind or a.fields.keys() != b.fields.keys() else _any([_apart(v, b.fields[k], depth + 1, seen) for k, v in a.fields.items()])
    return a != b


def _any(parts: list):
    if any(p is True for p in parts):
        return True
    left = [p for p in parts if p is not False]
    return z3.Or(*left) if left else False


class Proof(NamedTuple):
    same: bool  # for every input
    paths: int
    found: Optional[Tuple[Tried, Dict[str, Any]]]  # an input to try, and what the unknown parts are then
    why: str


def prove(old_module: Module, new_module: Module, old: Function, new: Function, shared: Shared, seconds: float = 2.5) -> Proof:
    """Whether two versions do the same for every input. `shared` says which unknown things may be missing."""
    if z3 is None:
        return Proof(False, 0, None, "no solver is installed")
    if not _pair(old, new):
        return Proof(False, 0, None, "it takes different things now")
    if sight.rounds(old, new):
        return Proof(False, 0, None, "it calculates in another order, and a proof over exact numbers does not see rounding or overflow")
    if any(x[0] in ("while", "dowhile", "cfor") for f in (old, new) for x in walk(f.body)):
        return Proof(False, 0, None, "it has a loop without a fixed length")
    watch(old_module, new_module)
    deadline = time.monotonic() + seconds
    try:
        for _ in range(8):  # until nothing new turns up that the code asks to be there or not
            known = len(shared.nullable)
            before, after = _ends(old_module, old, old, shared, deadline), _ends(new_module, new, old, shared, deadline)
            shared.learn()
            if len(shared.nullable) == known:
                break
        else:
            raise GiveUp("too many unknown parts")
        for a in before:
            for b in after:
                if time.monotonic() > deadline:
                    raise GiveUp("out of time")
                apart = True if (a.kind, a.error, a.events) != (b.kind, b.error, b.events) else _any([_apart(x, y) for x, y in zip((a.value, *a.args), (b.value, *b.args))])
                if apart is False:
                    continue
                solver = z3.Solver()
                solver.set("timeout", CHECK_MS)
                solver.add(*a.facts, *b.facts)
                if apart is not True:
                    solver.add(apart)
                answer = solver.check()
                if answer == z3.unsat:
                    continue
                if answer == z3.unknown:
                    raise GiveUp("too hard for the solver")
                return Proof(False, len(before) + len(after), _input(old, solver.model()), "")
        return Proof(True, len(before) + len(after), None, "")
    except GiveUp as e:
        return Proof(False, 0, None, str(e))


def _input(function: Function, model) -> Tuple[Tried, Dict[str, Any]]:
    known, fixed = {}, {}
    for item in model.decls():
        kind, _, name = item.name().partition(" ")
        value = model[item]
        if z3.is_int_value(value):
            plain: Any = value.as_long()
        elif z3.is_rational_value(value):
            plain = float(value.as_fraction())
            plain = int(plain) if plain.is_integer() and kind == "num" else plain
        elif z3.is_string_value(value):
            plain = value.as_string()
        else:
            plain = z3.is_true(value)
        if kind == "arg":
            known[name] = plain
        elif kind in ("num", "text"):
            fixed[name] = plain
        elif kind == "true":
            fixed.setdefault(name, plain)
        elif kind == "none" and plain is True:
            fixed[name] = None
    args = []
    for p in function.params:
        if p.name in known:
            args.append(known[p.name])
        elif _BOOL.search(p.type):
            args.append(False)
        elif _REAL.search(p.type):
            args.append(0.0)
        elif _NUMBER.search(p.type) and not any(c in p.type for c in "[<|?*"):
            args.append(0)
        elif _TEXT.search(p.type) and not any(c in p.type for c in "[<|?*"):
            args.append("")
        else:
            args.append(_Later(p.name))
    return Tried(args, None, 1), fixed


class _Later(Opaque):
    """A mystery argument; the run that uses it gives it a world."""

    def __init__(self, key: str):
        self.key, self.world, self.changed = key, None, {}


