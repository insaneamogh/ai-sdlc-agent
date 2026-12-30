"""The values that `machine` computes with, and the mystery values that stand in for everything it cannot see."""

import hashlib
import math
import re
from typing import Any, Dict, List, Optional, Set

LANGUAGES_WITH_CHARS = {"java", "go", "rust", "c", "cpp", "csharp", "kotlin", "scala"}


class Char(int):
    """One character in a language where characters are numbers."""

    def __str__(self) -> str:
        try:
            return chr(self)
        except (ValueError, OverflowError):
            return "\ufffd"

    def __repr__(self) -> str:
        return repr(str(self))


class Map(dict):
    """A map that may know what a missing key gives."""

    zero: Any = None
    has_zero = False
    ordered = False


class Bag(dict):
    """A set that keeps its order: value -> value."""

    ordered = False

    @classmethod
    def of(cls, items) -> "Bag":
        out = cls()
        for x in items:
            out[hashable(x)] = x
        return out


class Struct:
    __slots__ = ("kind", "fields")

    def __init__(self, kind: str, fields: Optional[Dict[str, Any]] = None):
        self.kind, self.fields = kind, fields if fields is not None else {}

    def __repr__(self) -> str:
        return f"{self.kind}({', '.join(f'{k}={v!r}' for k, v in self.fields.items())})"


class Closure:
    __slots__ = ("params", "body", "env", "owner")

    def __init__(self, params, body, env, owner=None):
        self.params, self.body, self.env, self.owner = params, body, env, owner


class Native:
    """A known function used as a value, such as `len` or `Math.max`."""

    __slots__ = ("name", "run")

    def __init__(self, name, run):
        self.name, self.run = name, run


class World:
    """One way everything unknown could be. The same question always gets the same answer in one world."""

    def __init__(self, seed: int, shared: "Shared"):
        self.seed, self.shared = seed, shared

    def roll(self, key: str, sides: int) -> int:
        return int.from_bytes(hashlib.blake2b(f"{self.seed}:{key}".encode("utf-8", "replace"), digest_size=6).digest(), "big") % sides


class Shared:
    """What was learned about the unknown parts while trying the code out: which may be missing, and what they are compared with."""

    def __init__(self):
        self.nullable: Set[str] = set()
        self.pools: Dict[str, List[Any]] = {}
        self.fixed: Dict[str, Any] = {}
        self._next: List[tuple] = []

    def may_miss(self, key: str) -> None:
        if key not in self.nullable:
            self._next.append((key, None, True))

    def compared(self, key: str, value: Any) -> None:
        self._next.append((key, value, False))

    def learn(self) -> None:
        """Only between two rounds, so that both versions of the code always meet the same world."""
        for key, value, missing in self._next:
            if missing:
                self.nullable.add(key)
            else:
                self._remember(key, value)
        self._next.clear()

    def _remember(self, key: str, value: Any) -> None:
        pool = self.pools.setdefault(key, [])
        for x in (value, value - 1, value + 1) if isinstance(value, (int, float)) and not isinstance(value, (bool, Char)) else (value,):
            if len(pool) < 24 and not any(type(x) is type(y) and x == y for y in pool):
                pool.append(x)


def _short(text: str, limit: int = 500) -> str:
    """A long name cut down, with a mark that still tells two of them apart."""
    return f"{text[:limit]}…{hashlib.blake2b(text.encode('utf-8', 'replace'), digest_size=8).hexdigest()}"


class Opaque:
    """Something the code asks from outside: `user.age`, `db.find(3)`. It is known only by how it was asked for."""

    __slots__ = ("key", "world", "changed")

    def __init__(self, key: str, world: World):
        self.key, self.world, self.changed = key if len(key) <= 600 else _short(key), world, {}

    @property
    def missing(self) -> bool:
        if self.key in self.world.shared.fixed:
            return self.world.shared.fixed[self.key] is None
        return self.key in self.world.shared.nullable and self.world.roll(f"none {self.key}", 3) == 0

    def pick(self) -> Any:
        """A plain value for it."""
        shared = self.world.shared
        if self.key in shared.fixed:
            return shared.fixed[self.key]
        pool = shared.pools.get(self.key)
        if pool and self.world.roll(f"pool {self.key}", 8):
            return pool[self.world.roll(f"which {self.key}", len(pool))]
        if pool and any(isinstance(x, str) for x in pool):
            return f"other {self.world.roll(self.key, 90)}"
        return (0, 1, 2, 3, 4, 7, 10, 25, 100, -1, -3)[self.world.roll(self.key, 11)]

    def number(self) -> Any:
        value = self.pick()
        return value if isinstance(value, (int, float)) else (self.world.roll(self.key, 9) if value is None or not re.fullmatch(r"-?\d+", str(value)) else int(value))

    def truth(self) -> bool:
        if self.missing:
            return False
        if self.key in self.world.shared.fixed:
            return bool(self.world.shared.fixed[self.key])
        pool = self.world.shared.pools.get(self.key)
        return bool(self.pick()) if pool else bool(self.world.roll(f"true {self.key}", 2))

    def items(self) -> list:
        return [Opaque(f"{self.key}[{i}]", self.world) for i in range(self.world.roll(f"size {self.key}", 4))]

    def __repr__(self) -> str:
        return f"<{self.key}>"


def hashable(value: Any) -> Any:
    if isinstance(value, Opaque):
        return f"<{value.key}>"
    if isinstance(value, (list, tuple)):
        return tuple(hashable(x) for x in value)
    if isinstance(value, (dict, Struct)):
        return key_of(value)
    return value


def key_of(value: Any, depth: int = 0) -> str:
    """How a value is written inside the name of a mystery value."""
    if isinstance(value, Opaque):
        return value.key
    if depth > 6:
        raise RecursionError("nested too deep to name")
    if isinstance(value, Native):
        return value.name
    if isinstance(value, Closure):
        return _name_of_function(value, depth)
    if isinstance(value, bool) or value is None:
        return {True: "true", False: "false", None: "none"}[value]
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if isinstance(value, Bag):
        return "{" + ", ".join(sorted(key_of(x, depth + 1) for x in value.values())) + "}"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key_of(k, depth + 1)}: {key_of(v, depth + 1)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple, range)):
        return "[" + ", ".join(key_of(x, depth + 1) for x in value) + "]"
    if isinstance(value, Struct):
        return f"{value.kind}({', '.join(f'{k}={key_of(v, depth + 1)}' for k, v in value.fields.items())})"
    text = repr(value)
    return text if len(text) <= 200 else _short(text, 160)


def _name_of_function(value: "Closure", depth: int) -> str:
    """Two functions share a name only when they do the same: their code, whatever its variables are called, and the values it uses from around it."""
    names = {p.name: f"${i}" for i, p in enumerate(value.params)}
    around: Dict[str, str] = {}
    root = value.env
    while root is not None and root.outer is not None:
        root = root.outer
    mine: Dict[str, list] = {}
    for f in (root.names.get("#functions", {}) if root is not None else {}).values():
        mine.setdefault(f.name, []).append(f)

    def helper(name: str) -> None:
        """A function of the same file counts with its code, so a change in it is noticed."""
        if name in mine and f"{name}()" not in around:
            around[f"{name}()"] = "seen"
            around[f"{name}()"] = repr([plain(f.body) for f in mine[name]])

    def plain(x: Any) -> Any:
        if isinstance(x, tuple):
            if len(x) == 5 and x[0] == "attr":
                helper(x[3])
            if len(x) == 3 and x[0] == "var" and isinstance(x[2], str) and x[2] not in names:
                helper(x[2])
            if len(x) == 3 and x[0] == "var" and isinstance(x[2], str):
                if x[2] not in names and x[2] not in around and depth < 3:
                    env = value.env.find(x[2]) if value.env is not None else None
                    around[x[2]] = "" if env is None or env.outer is None else key_of(env.names[x[2]], depth + 2)
                return ("var", names.get(x[2], x[2]))
            if len(x) == 5 and x[0] == "bin" and x[2] in (">", ">="):  # `a > b` is `b < a`
                x = ("bin", x[1], {">": "<", ">=": "<="}[x[2]], x[4], x[3])
            if len(x) == 5 and x[0] == "bin" and x[2] in ("==", "!="):
                return ("bin", x[2], *sorted((plain(x[3]), plain(x[4])), key=repr))
            return tuple(plain(y) for i, y in enumerate(x) if not (i == 1 and type(y) is int and isinstance(x[0], str)))
        body = getattr(x, "body", None)
        return plain(body) if body is not None else [plain(p.default) for p in x] if isinstance(x, list) else getattr(x, "name", x)

    text = repr((plain(value.body), sorted((k, v) for k, v in around.items() if v)))
    return "function#" + hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=6).hexdigest()


def uses_unknown(value: Any, depth: int = 0) -> bool:
    if isinstance(value, Opaque):
        return True
    if depth > 5:
        return False
    if isinstance(value, Struct):
        return any(uses_unknown(v, depth + 1) for v in value.fields.values())
    if isinstance(value, dict):
        return any(uses_unknown(v, depth + 1) for v in value.values())
    return isinstance(value, (list, tuple)) and any(uses_unknown(v, depth + 1) for v in value)


def same(a: Any, b: Any, seen: Optional[set] = None) -> bool:
    """Whether two results are the same for whoever receives them."""
    if isinstance(a, (Opaque, Struct, list, dict)):  # objects may point at each other in a circle
        seen = set() if seen is None else seen
        if (id(a), id(b)) in seen:
            return True
        seen.add((id(a), id(b)))
    if isinstance(a, Opaque) or isinstance(b, Opaque):
        if isinstance(a, Opaque) and isinstance(b, Opaque):
            if a.key != b.key and not (a.missing and b.missing):
                return False
            return a.changed.keys() == b.changed.keys() and all(same(a.changed[k], b.changed[k], seen) for k in a.changed)
        one, other = (a, b) if isinstance(a, Opaque) else (b, a)
        if other is None or one.missing:
            return other is None and one.missing
        if isinstance(other, bool):
            return one.truth() == other
        return isinstance(other, (int, float, str)) and (one.pick() == other or one.number() == other or str(other) == f"‹{one.key}›")
    if isinstance(a, (Closure, Native)) or isinstance(b, (Closure, Native)):
        return isinstance(a, (Closure, Native)) and isinstance(b, (Closure, Native))
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or (a != a and b != b) or (isinstance(a, float) or isinstance(b, float)) and math.isfinite(a) and math.isfinite(b) and abs(a - b) <= 1e-9 * max(1, abs(a), abs(b))
    if isinstance(a, Bag) and isinstance(b, Bag):
        return len(a) == len(b) and sorted(map(key_of, a.values())) == sorted(map(key_of, b.values()))
    if isinstance(a, dict) and isinstance(b, dict):
        return len(a) == len(b) and all(k in b and same(v, b[k], seen) for k, v in a.items())
    if isinstance(a, Struct) and isinstance(b, Struct):
        return a.kind == b.kind and same(a.fields, b.fields, seen)
    if isinstance(a, (list, tuple, range)) and isinstance(b, (list, tuple, range)):
        return len(a) == len(b) and all(same(x, y, seen) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def brief(key: str, room: int = 60) -> str:
    """`load(open(path), {'a': 1, 'b': 2}).name` becomes `load(…).name` when it is long."""
    if "jsx_" in key:
        return "a piece of the page"
    key = re.sub(r"function#\w+", "a function", key)
    while len(key) > room:
        shorter = re.sub(r"([(\[⟨])[^()\[\]⟨⟩…]{4,}([)\]⟩])", r"\1…\2", key, count=1)
        if shorter == key:
            shorter = re.sub(r"([(\[⟨])[^()\[\]⟨⟩]*…[^()\[\]⟨⟩]*[(\[⟨]…[)\]⟩][^()\[\]⟨⟩]*([)\]⟩])", r"\1…\2", key, count=1)
        if shorter == key:
            return key[:room] + "…"
        key = shorter
    return key


def show(value: Any, language: str = "python", limit: int = 120) -> str:
    """A value the way a person who writes this language would write it."""
    text = _show(value, language, 0)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _show(value: Any, language: str, depth: int) -> str:
    if value is None:
        return {"python": "None", "go": "nil", "ruby": "nil", "rust": "None", "cpp": "nothing", "c": "nothing"}.get(language, "null")
    if isinstance(value, bool):
        return str(value) if language == "python" else str(value).lower()
    if isinstance(value, Opaque):
        return brief(value.key)
    if isinstance(value, Char):
        return f"'{value}'"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'
    if isinstance(value, (Closure, Native)):
        return "a function"
    if depth > 4:
        return "…"
    if isinstance(value, Bag):
        return "{" + ", ".join(_show(x, language, depth + 1) for x in value.values()) + "}"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_show(k, language, depth + 1)}: {_show(v, language, depth + 1)}" for k, v in value.items()) + "}"
    if isinstance(value, tuple):
        return "(" + ", ".join(_show(x, language, depth + 1) for x in value) + ")"
    if isinstance(value, (list, range)):
        return "[" + ", ".join(_show(x, language, depth + 1) for x in list(value[:60])) + "]"
    if isinstance(value, Struct):
        return f"{value.kind}({', '.join(f'{k}: {_show(v, language, depth + 1)}' for k, v in value.fields.items())})"
    return str(value)
