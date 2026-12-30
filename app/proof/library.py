"""What the common parts of each language's standard library do. Anything not listed stays a mystery value, which is safe."""

import copy
import functools
import itertools
import math
import re
from typing import Any, Callable, Dict, List, Optional

from app.proof.values import Bag, Char, Closure, Map, Native, Opaque, Struct, hashable, key_of, uses_unknown

UNKNOWN = object()
MOST_BITS, MOST_ITEMS = 16_000, 200_000  # beyond this, one step could take minutes
SCRIPT = ("javascript", "typescript", "tsx")
_WHOLE = {"int", "long", "short", "Integer", "Long", "Int", "int64", "int32", "int16", "int8", "uint", "uint64", "uint32", "uint16", "i8", "i16", "i32", "i64", "i128", "isize", "u16", "u32", "u64", "usize", "u128", "size_t", "longlong", "unsigned", "unsignedint", "Short", "Byte", "ptrdiff_t", "integer"}
_REAL = {"float", "double", "f32", "f64", "Float", "Double", "float64", "float32", "decimal", "Decimal"}


def _power(x: Any, y: Any) -> Any:
    if isinstance(x, int) and isinstance(y, int) and y > 0 and x.bit_length() * y > MOST_BITS:
        raise MemoryError("a number of that size")
    return x**y


def _room(a: Any, b: Any) -> None:
    if len(a) + len(b) > MOST_ITEMS:
        raise MemoryError("a text or list of that size")


def tidy(value: float) -> Any:
    """JavaScript has one kind of number: 2.0 is written 2."""
    return int(value) if isinstance(value, float) and math.isfinite(value) and value.is_integer() and abs(value) < 2**53 else value


def _wrap(value: int, bits: int = 64) -> int:
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


def text(m, value: Any) -> str:
    language = m.language
    if value is None:
        return {"python": "None", "ruby": "", "php": "", "go": "<nil>", "rust": "None"}.get(language, "null" if language != "javascript" else "undefined")
    if isinstance(value, bool):
        return str(value) if language in ("python", "csharp") else "1" if value and language in ("php", "cpp", "c") else "" if language == "php" else "0" if language in ("cpp", "c") else str(value).lower()
    if isinstance(value, float):
        if value != value:
            return "NaN" if language != "python" else "nan"
        if value in (math.inf, -math.inf):
            return ("Infinity" if language in (*SCRIPT, "java") else "inf") if value > 0 else ("-Infinity" if language in (*SCRIPT, "java") else "-inf")
        if value.is_integer() and language not in ("python", "java", "ruby", "kotlin", "scala"):
            return str(int(value))
        return repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)) and language in SCRIPT:
        return ",".join("" if x is None else m.text(x) for x in value)
    if uses_unknown(value):
        return f"‹{key_of(value)}›"
    if isinstance(value, dict) and language in SCRIPT:
        return "[object Object]"
    inside = (lambda x: repr(x) if isinstance(x, str) and language == "python" else f'"{x}"' if isinstance(x, str) and language in ("ruby", "rust") else m.text(x))
    if isinstance(value, Bag):
        return "{" + ", ".join(map(inside, value.values())) + "}" if value or language != "python" else "set()"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{inside(k)}{': ' if language != 'java' else '='}{inside(v)}" for k, v in value.items()) + "}"
    if isinstance(value, tuple):
        return "(" + ", ".join(map(inside, value)) + ("," if len(value) == 1 and language == "python" else "") + ")"
    if isinstance(value, (list, range)):
        return "[" + (" " if language == "go" else ", ").join(map(inside, value)) + "]"
    return f"‹{key_of(value)}›"


def _order(m, a: Any, b: Any) -> int:
    if isinstance(a, Opaque) or isinstance(b, Opaque):
        raise TypeError("order of unknown values")
    return 0 if m.equal(a, b) else -1 if m.compare("<", a, b, 0) else 1


def order_key(m) -> Callable:
    return functools.cmp_to_key(lambda a, b: _order(m, a, b))


def _by(m, function: Any) -> Callable:
    """A sort key from a function with one argument (a key) or two (a comparison)."""
    count = len(function.params) if isinstance(function, Closure) else 2 if isinstance(function, Native) and "ompare" in function.name else 1
    if count >= 2:
        def compare(a, b):
            out = m.invoke(function, [a, b])
            if isinstance(out, bool):  # C++ and Go say whether a comes first
                return -1 if out else 1 if m.invoke(function, [b, a]) else 0
            return m.number(out)
        return functools.cmp_to_key(compare)
    return lambda x: order_key(m)(m.invoke(function, [x]))


def _tolerant(m, a: list) -> list:
    if any(uses_unknown(x) for x in a):
        raise TypeError("unknown values")
    return a


def blank(m, kind: str, size: int, line: int) -> Any:
    """The value a variable has before anything is put into it."""
    kind = re.sub(r"\s+|const|std::|mut", "", kind)
    if size > 100_000 or size < 0:
        if size < 0:
            raise m.crash("NegativeArraySize", line)
        raise ValueError("very large")
    if kind.startswith(("map", "unordered_map", "Map", "HashMap", "TreeMap")):
        out = Map()
        value = re.sub(r"^map\[[^\]]*\]|^(unordered_)?map<[^,<]+,|>$", "", kind)
        out.has_zero, out.zero, out.ordered = m.language in ("go", "cpp"), (lambda: blank(m, value, 0, line)) if m.language == "cpp" or value.startswith(("[]", "map")) else blank(m, value, 0, line), kind.startswith(("map<", "TreeMap"))
        if m.language == "go" and value.startswith("[]"):
            out.zero = lambda: []
        return out
    if kind.startswith(("set", "unordered_set")):
        out = Bag()
        out.ordered = kind.startswith("set")
        return out
    if kind.startswith("[]") or kind.endswith("[]") or re.match(r"\[\w*\]", kind):
        inner = re.sub(r"^\[\w*\]|\[\]$", "", kind)
        return [blank(m, inner, 0, line) for _ in range(size)]
    if kind.startswith(("vector", "list", "deque", "queue", "stack", "priority_queue", "array")):
        return []
    if kind in ("string", "String"):
        return "" if m.language != "java" else None
    if kind in _WHOLE:
        return 0
    if kind in _REAL:
        return 0.0
    if kind in ("byte", "rune", "char"):
        return Char(0)
    if kind in ("bool", "boolean"):
        return False
    pair = re.fullmatch(r"pair<(.+?),(.+)>", kind)
    if pair:
        return Struct("pair", {"first": blank(m, pair[1], 0, line), "second": blank(m, pair[2], 0, line)})
    if m.language in ("java", "csharp") and size:
        return [None] * size
    if m.language in ("go", "cpp", "c") and kind and not kind.endswith("*") and kind[:1] != "*" and kind not in ("error", "interface{}", "any", "auto"):
        return Struct(kind, {})
    return None


_KINDS = {"int": int, "Integer": int, "Long": int, "long": int, "int64": int, "float64": float, "Double": float, "double": float, "float": float, "String": str, "string": str, "str": str, "Boolean": bool, "bool": bool, "boolean": bool, "List": list, "Array": list, "ArrayList": list, "Map": dict, "HashMap": dict, "Object": object, "Number": (int, float), "Hash": dict, "Float": float}  # fmt: skip


def is_a(m, value: Any, kind: str) -> bool:
    kind = re.sub(r"<.*|\s", "", kind)
    if isinstance(value, Opaque):  # what is missing is not of any kind
        return not value.missing and m.mystery(f"{value.key} is a {kind}").truth()
    if isinstance(value, Struct):
        return value.kind == kind or kind == "Error" and value.kind.endswith("Error")
    if kind in ("Character", "Char", "rune", "byte", "char"):
        return isinstance(value, Char)
    wanted = _KINDS.get(kind)
    return value is not None and wanted is not None and isinstance(value, wanted) and (wanted in (bool, object) or not isinstance(value, bool)) and not (wanted is int and isinstance(value, Char))


def cast(m, kind: str, value: Any, line: int) -> Any:
    kind = re.sub(r"\s+|const|std::|&", "", kind)
    if isinstance(value, Opaque):
        return value
    if getattr(value, "symbolic", False):
        return m.cast_symbol(kind, value)
    if m.language == "rust":
        kind = re.sub(r"^&?('\w+)?|^Option<(.*)>$", lambda hit: hit[2] or "", kind)
        if isinstance(value, (list, tuple, range)):
            if kind.startswith(("HashSet", "BTreeSet")):
                out = Bag.of(value)
                out.ordered = kind.startswith("BTree")
                return out
            if kind.startswith(("HashMap", "BTreeMap")) and not isinstance(value, dict):
                out = Map({hashable(k): v for k, v in value})
                out.ordered = kind.startswith("BTree")
                return out
            if kind == "String":
                return "".join(m.text(x) for x in value)
            if kind.startswith("Vec<String") and all(isinstance(x, Char) for x in value):
                return [str(x) for x in value]
    if kind in _WHOLE:
        if value is None and m.language in ("java", "csharp"):
            raise m.crash("NullPointerException", line)
        if isinstance(value, (int, float)):
            if value != value or value in (math.inf, -math.inf):
                return 0
            bits = {"int": 32, "Integer": 32, "int32": 32, "i32": 32, "u32": 32, "uint32": 32, "short": 16, "int8": 8, "i8": 8}.get(kind, 64)
            if m.language in ("go",) and kind == "int":
                bits = 64
            out = int(value)
            return out & ((1 << bits) - 1) if kind.startswith(("u", "size_t")) and out < 0 else _wrap(out, bits) if abs(out) >= 1 << (bits - 1) and not kind.startswith("u") else out
        return value
    if kind in _REAL:
        return float(value) if isinstance(value, (int, float)) else value
    if kind in ("char", "rune", "Character", "wchar_t", "byte", "uint8", "u8", "unsignedchar", "Char"):
        return Char(int(value) % 0x110000) if isinstance(value, (int, float)) else Char(ord(value)) if isinstance(value, str) and len(value) == 1 else value
    if kind in ("string", "String", "str"):
        if isinstance(value, Char):
            return str(value)
        if isinstance(value, list) and all(isinstance(x, int) for x in value):
            return "".join(str(Char(x)) for x in value)
        return value if isinstance(value, str) else str(Char(value)) if isinstance(value, int) and m.language == "go" else m.text(value)
    if kind in ("[]byte", "[]rune") and isinstance(value, str):
        return [Char(ord(c)) for c in value]
    if kind in ("bool", "boolean"):
        return m.truth(value)
    return value


def new(m, kind: str, args: list, named: dict, extra: Any, line: int) -> Any:
    kind = kind.split("::")[-1].split(".")[-1] if kind not in ("std::string",) else "string"
    first = args[0] if args else None
    if len(args) == 2 and all(isinstance(x, Struct) and x.kind == "#at" for x in args):  # C++: vector(a.begin(), a.end())
        whole, i, j = _span(args)
        made = list(m.iterate(whole))[i:j]
        return "".join(m.text(x) for x in made) if kind in ("string", "String") else Bag.of(made) if "set" in kind else made
    if kind == "Object" and m.script:
        return Map()
    if kind in ("ArrayList", "LinkedList", "Stack", "Vector", "List", "ArrayDeque", "Array", "vector", "deque", "list", "Queue", "CopyOnWriteArrayList", "stack", "queue", "Uint8Array", "Int32Array", "Float64Array"):
        if extra is not None:
            return list(extra.values()) if isinstance(extra, dict) else list(extra) if isinstance(extra, (list, tuple)) else [extra]
        if kind in ("vector", "Array") or kind.endswith("Array"):
            if isinstance(first, (int, float)) and not isinstance(first, bool):
                filler = args[1] if len(args) > 1 and m.language == "cpp" else 0 if m.language == "cpp" or kind.endswith("8Array") else None
                if not 0 <= first <= 100_000:
                    raise m.crash("RangeError", line)
                return [copy.deepcopy(filler) if isinstance(filler, (list, dict)) else filler for _ in range(int(first))]
        if first is None or isinstance(first, (int, float)):
            return []
        return list(m.iterate(first, line)) if not isinstance(first, Opaque) else _another(first)
    if kind == "PriorityQueue" or kind == "priority_queue":
        made = Struct("#heap", {"items": [], "by": first if isinstance(first, (Closure, Native)) else args[1] if len(args) > 1 else None})
        if isinstance(first, (list, Bag)):
            made.fields["items"] = list(m.iterate(first))
        return made
    if kind in ("HashMap", "TreeMap", "LinkedHashMap", "Map", "Dictionary", "WeakMap", "SortedDictionary", "unordered_map", "map", "ConcurrentHashMap"):
        out = Map()
        out.ordered = kind in ("TreeMap", "SortedDictionary") or kind == "map" and m.language == "cpp"
        out.has_zero = False
        source = first if first is not None and not isinstance(first, int) else extra
        if isinstance(source, Opaque):
            return source
        if isinstance(source, dict):
            out.update(source)
        elif source is not None:
            for pair in m.iterate(source):
                out[hashable(pair[0])] = pair[1]
        return Struct("#map", {"of": out}) if m.script and kind in ("Map", "WeakMap") else out
    if kind in ("HashSet", "TreeSet", "LinkedHashSet", "Set", "WeakSet", "SortedSet", "unordered_set", "set"):
        source = first if first is not None and not isinstance(first, int) else extra
        if isinstance(source, Opaque):
            return m.mystery(f"set of {source.key}")
        out = Bag.of(m.iterate(source)) if source is not None else Bag()
        out.ordered = kind in ("TreeSet", "SortedSet") or kind == "set" and m.language == "cpp"
        return out
    if kind in ("StringBuilder", "StringBuffer", "string", "String", "basic_string", "stringstream", "ostringstream"):
        if m.language == "cpp" and len(args) == 2 and isinstance(first, int):
            return m.text(args[1]) * first
        if m.language == "csharp" and len(args) == 2:
            return m.text(first) * int(args[1])
        if isinstance(first, list):
            return "".join(m.text(x) for x in first)
        return m.text(first) if first is not None and not (isinstance(first, int) and not isinstance(first, Char)) else m.text(extra) if isinstance(extra, str) else ""
    if kind in _WHOLE or kind in _REAL:
        return first if first is not None else (extra[0] if isinstance(extra, list) and extra else 0)
    if kind == "pair" and args:
        return Struct("pair", {"first": first, "second": args[1]})
    made = m.make(kind, args, named, line)
    if made is not None:
        if isinstance(extra, dict):
            made.fields.update(extra)
        return made
    if kind.endswith(("Error", "Exception")):
        return Struct(kind, {"message": first} if args else {})
    if isinstance(extra, (dict, list)):
        return Struct(kind, dict(extra) if isinstance(extra, dict) else {str(i): v for i, v in enumerate(extra)}) if kind else extra
    return m.ask(f"new {kind}", args, named, line)


# ---- functions that are called by name ---------------------------------------------------------------


def _len(m, a, n, line):
    x = a[0]
    if isinstance(x, Opaque):
        m.assumed.add(x.key)
        if x.missing:
            raise m.crash("TypeError", line)
        return len(x.items())
    if isinstance(x, (str, list, tuple, dict, range, bytes)):
        return len(x.encode()) if isinstance(x, str) and m.language in ("go",) else len(x)
    if x is None and m.language == "go":
        return 0
    if x is None or m.python and isinstance(x, (int, float)):
        raise m.crash("TypeError", line)
    return UNKNOWN


def _int(m, a, n, line):
    if not a:
        return 0
    x = a[0]
    if isinstance(x, Opaque):
        return UNKNOWN
    if isinstance(x, str):
        base = int(a[1]) if len(a) > 1 else 10
        try:
            return int(x, base)
        except ValueError:
            raise m.crash("ValueError#builtin", line) from None
    if x is None or isinstance(x, (list, dict)):
        raise m.crash("TypeError", line)
    if isinstance(x, float) and not math.isfinite(x):
        raise m.crash("ValueError#builtin", line)
    return int(x)


def _float(m, a, n, line):
    x = a[0] if a else 0
    if isinstance(x, Opaque):
        return UNKNOWN
    if x is None or isinstance(x, (list, dict)):
        raise m.crash("TypeError", line)
    try:
        return float(x)
    except ValueError:
        raise m.crash("ValueError#builtin", line) from None


def _extreme(sign: int):
    def run(m, a, n, line):
        items = list(m.iterate(a[0], line)) if len(a) == 1 and not isinstance(a[0], (int, float)) else a
        if m.language == "cpp" and len(a) == 2 and all(isinstance(x, Struct) and x.kind == "#at" for x in a):
            return UNKNOWN
        if m.script:
            items = [m.number(x) for x in items]
            if any(x != x for x in items):
                return math.nan
        by = n.get("key")
        if not items:
            if m.script:
                return -math.inf * sign
            if "default" in n:
                return n["default"]
            raise m.crash("ValueError#builtin", line)
        if any(isinstance(x, Opaque) for x in items):
            items = [m.number(x) if isinstance(x, Opaque) else x for x in items]
        key = _by(m, by) if by is not None else order_key(m)
        best = items[0]
        for x in items[1:]:
            if sign > 0 and key(x) > key(best) or sign < 0 and key(x) < key(best):
                best = x
        return best
    return run


def _sum(m, a, n, line):
    total = a[1] if len(a) > 1 else n.get("start", 0)
    for x in m.iterate(a[0], line):
        total = m.operate("+", total, x, line)
    return total


def _sorted(m, a, n, line):
    items = _tolerant(m, list(m.iterate(a[0], line)))
    by = n.get("key")
    out = sorted(items, key=_by(m, by) if by is not None else order_key(m))
    return _reverse_stable(items, by, m) if m.truth(n.get("reverse", False)) else out


def _reverse_stable(items, by, m):
    return sorted(items, key=_by(m, by) if by is not None else order_key(m), reverse=True)


def _round(m, a, n, line):
    x = m.number(a[0], line)
    if m.python:
        return round(x, int(a[1])) if len(a) > 1 and a[1] is not None else round(x)
    if m.script:
        return tidy(float(math.floor(x + 0.5))) if math.isfinite(x) else x
    if m.language in ("php", "ruby") and len(a) > 1:
        scale = 10 ** int(a[1])
        return math.copysign(math.floor(abs(x) * scale + 0.5) / scale, x)
    out = math.copysign(math.floor(abs(x) + 0.5), x)
    return int(out) if m.language in ("java", "ruby", "kotlin") else out


def _floor(m, a, n, line):
    x = m.number(a[0], line)
    out = math.floor(x) if math.isfinite(x) else x
    return out if m.python or m.script or m.language == "ruby" else float(out)


def _ceil(m, a, n, line):
    x = m.number(a[0], line)
    out = math.ceil(x) if math.isfinite(x) else x
    return out if m.python or m.script or m.language == "ruby" else float(out)


def _trunc(m, a, n, line):
    x = m.number(a[0], line)
    return (int(x) if math.isfinite(x) else x) if m.python or m.script else float(int(x))


def _sqrt(m, a, n, line):
    x = m.number(a[0], line)
    if x < 0:
        if m.python:
            raise m.crash("ValueError#builtin", line)
        return math.nan
    out = math.sqrt(x)
    return tidy(out) if m.script else out


def _pow(m, a, n, line):
    return m.operate("**", a[0], a[1], line) if m.python or m.script else float(_power(m.number(a[0]), m.number(a[1])))


def _is(kinds):
    def run(m, a, n, line):
        return UNKNOWN if isinstance(a[0], Opaque) else isinstance(a[0], kinds) and not (kinds != bool and isinstance(a[0], bool))
    return run


def _instance(m, a, n, line):
    names = {"list": list, "dict": dict, "str": str, "int": int, "float": float, "bool": bool, "tuple": tuple, "set": Bag, "bytes": bytes}
    wanted = a[1] if isinstance(a[1], tuple) else (a[1],)
    words = [x.name if isinstance(x, Native) else x.key if isinstance(x, Opaque) else "" for x in wanted]
    if isinstance(a[0], Opaque):
        return not a[0].missing and m.mystery(f"{a[0].key} is a {'/'.join(words)}").truth()
    if isinstance(a[0], Struct):
        return a[0].kind in words
    if isinstance(a[0], Bag):
        return "set" in words
    return any(w in names and isinstance(a[0], names[w]) for w in words)


def _parse(m, a, n, line, make=int):
    x = a[0]
    if isinstance(x, Opaque):
        return UNKNOWN
    if m.script:
        found = re.match(r"\s*[-+]?\d+" if make is int else r"\s*[-+]?(\d+\.?\d*([eE][-+]?\d+)?|\.\d+)", m.text(x))
        base = int(a[1]) if len(a) > 1 and a[1] else 10
        if make is int and base != 10:
            found = re.match(r"\s*[-+]?[0-9a-z]+", m.text(x), re.I)
            try:
                return int(found[0], base) if found else math.nan
            except ValueError:
                return math.nan
        return tidy(make(found[0])) if found else math.nan
    try:
        return make(x, int(a[1])) if len(a) > 1 and make is int and isinstance(a[1], int) else make(x)
    except (ValueError, TypeError):
        raise m.crash("ValueError#builtin", line) from None


def _go_parse(m, a, n, line, make=int):
    try:
        return (make(a[0]), None) if re.fullmatch(r"[-+]?[\d.eE+-]+", a[0]) else (make(0), Struct("error", {}))
    except ValueError:
        return (make(0), Struct("error", {}))


def _sprintf(m, a, n, line):
    values, out, at = list(a[1:]), "", 0
    if values and isinstance(values[0], list) and len(values) == 1 and m.language != "go":
        values = values[0]
    for hole in re.finditer(r"%([-+0# ]*)(\d*)(?:\.(\d+))?([a-zA-Z%])", a[0]):
        out += a[0][at : hole.start()]
        at = hole.end()
        if hole[4] == "%":
            out += "%"
            continue
        value = values.pop(0)
        if isinstance(value, Opaque):
            out += m.text(value)
        elif hole[4] in "dixXob":
            if hole[4] == "b" and m.language != "go":
                out += m.text(value)
            else:
                out += format(m.whole_number(value), f"{'0' if '0' in hole[1] else ''}{hole[2]}{'d' if hole[4] in 'di' else hole[4]}")
        elif hole[4] in "feg":
            out += format(float(m.number(value)), f"{'0' if '0' in hole[1] else ''}{hole[2]}.{hole[3] or 6}{hole[4]}")
        elif hole[4] == "c":
            out += str(Char(value))
        else:
            word = m.text(value)
            word = word[: int(hole[3])] if hole[3] else word
            out += word.ljust(int(hole[2] or 0)) if "-" in hole[1] else word.rjust(int(hole[2] or 0))
    return out + a[0][at:]


def _print(m, a, n, line):
    m.events.append("print(" + " ".join(m.text(x) for x in a)[:300] + ")")
    return None


def _range(m, a, n, line):
    parts = [m.whole_number(x, line) for x in a]
    if len(parts) == 3 and parts[2] == 0:
        raise m.crash("ValueError#builtin", line)
    return range(*parts)


def _at(whole, i, put=None):
    return Struct("#at", {"of": whole, "i": i, "put": put})


def _span(a) -> tuple:
    """C++: the list between two iterators, where it starts and ends."""
    one, two = a[0], a[1]
    if not (isinstance(one, Struct) and one.kind == "#at" and isinstance(two, Struct)):
        raise TypeError("not iterators")
    return one.fields["of"], one.fields["i"], two.fields["i"]


def _cpp_sort(m, a, n, line):
    whole, i, j = _span(a)
    if isinstance(whole, str):
        a[0].fields["put"](whole[:i] + "".join(sorted(whole[i:j], reverse=len(a) > 2)) + whole[j:])
        return None
    whole[i:j] = sorted(_tolerant(m, whole[i:j]), key=_by(m, a[2]) if len(a) > 2 and isinstance(a[2], Closure) else order_key(m), reverse=len(a) > 2 and not isinstance(a[2], Closure))
    return None


def _cpp_reverse(m, a, n, line):
    whole, i, j = _span(a)
    if isinstance(whole, str):
        a[0].fields["put"](whole[:i] + whole[i:j][::-1] + whole[j:])
    else:
        whole[i:j] = whole[i:j][::-1]


def _cpp_transform(m, a, n, line):
    whole, i, j = _span(a)
    made = [m.invoke(a[3], [x]) for x in list(m.iterate(whole))[i:j]]
    if isinstance(whole, str):
        a[2].fields["put"](whole[:i] + "".join(str(Char(x)) for x in made) + whole[j:])
    else:
        at = a[2].fields["i"]
        a[2].fields["of"][at : at + len(made)] = made


def _go_sort(m, a, n, line):
    a[0].sort(key=order_key(m) if len(a) < 2 else _by(m, a[1]))


def _go_slice(m, a, n, line):
    """sort.Slice compares positions, so every comparison looks at a list of just the two."""
    whole, less = a[0], a[1]
    items = _tolerant(m, list(whole))

    def compare(x, y):
        whole[:2] = [x, y]
        return -1 if m.invoke(less, [0, 1]) else 1 if m.invoke(less, [1, 0]) else 0

    if len(items) > 1:
        done = sorted(items, key=functools.cmp_to_key(compare))
        whole[:] = done


def _append(m, a, n, line):
    base = a[0] if a[0] is not None else []
    if isinstance(base, Opaque):
        return UNKNOWN
    return list(base) + list(a[1:])


def _copy_into(m, a, n, line):
    count = min(len(a[0]), len(a[1]))
    a[0][:count] = [Char(ord(c)) for c in a[1][:count]] if isinstance(a[1], str) else a[1][:count]
    return count


def _items(m, x):
    if isinstance(x, dict) and not isinstance(x, Bag):
        keys = sorted(x, key=order_key(m)) if isinstance(x, Map) and x.ordered else list(x)
        return [(k, x[k]) for k in keys]
    if isinstance(x, Opaque):
        return [(m.mystery(f"{x.key} key {i}"), m.mystery(f"{x.key} value {i}")) for i in range(len(x.items()))]
    return list(enumerate(m.iterate(x)))


def _counter(m, a, n, line):
    out = Map()
    out.has_zero, out.zero = True, 0
    for x in m.iterate(a[0], line) if a else ():
        out[hashable(x)] = out.get(hashable(x), 0) + 1
    return out


def _defaultdict(m, a, n, line):
    out = Map()
    out.has_zero = True
    out.zero = lambda: m.invoke(a[0], []) if a else None
    return out


def _reduce(m, a, n, line):
    items = list(m.iterate(a[1], line))
    if len(a) < 3 and not items:
        raise m.crash("TypeError", line)
    out = a[2] if len(a) > 2 else items.pop(0)
    for x in items:
        out = m.invoke(a[0], [out, x])
    return out


def _next(m, a, n, line):
    items = m.iterate(a[0], line)
    if items:
        return items[0] if not isinstance(a[0], list) else a[0].pop(0)
    if len(a) > 1:
        return a[1]
    raise m.crash("StopIteration", line)


def _divmod(m, a, n, line):
    return (m.operate("//", a[0], a[1], line), m.operate("%", a[0], a[1], line))


def _json(m, a, n, line):
    import json

    def plain(x):
        if isinstance(x, (Opaque, Struct, Closure, Native)):
            raise TypeError("unknown")
        return {str(k): plain(v) for k, v in x.items()} if isinstance(x, dict) else [plain(v) for v in x] if isinstance(x, (list, tuple, range)) else x if not (isinstance(x, float) and not math.isfinite(x)) else None

    return json.dumps(plain(a[0]), separators=(",", ":") if m.script else None, sort_keys=bool(n.get("sort_keys")), ensure_ascii=not m.script)


def _gcd(m, a, n, line):
    return math.gcd(*(m.whole_number(x) for x in a))


def _enumerate(m, a, n, line):
    return [(i + int(a[1] if len(a) > 1 else n.get("start", 0)), x) for i, x in enumerate(m.iterate(a[0], line))]


def _zip(m, a, n, line):
    return [tuple(x) for x in zip(*(m.iterate(x, line) for x in a))]


def _setattr(m, a, n, line):
    m.set_attr(a[0], a[1], a[2], line)


def _python_getattr(m, a, n, line):
    if isinstance(a[1], str) and isinstance(a[0], (Opaque, Struct)):
        return m.get_attr(a[0], a[1], line)
    return UNKNOWN


def _chr(m, a, n, line):
    return chr(m.whole_number(a[0], line))


def _ord(m, a, n, line):
    if isinstance(a[0], str) and len(a[0]) != 1:
        raise m.crash("TypeError", line)
    return ord(a[0]) if isinstance(a[0], str) else UNKNOWN


def _set(m, a, n, line):
    return Bag.of(m.iterate(a[0], line)) if a else Bag()


def _dict(m, a, n, line):
    out = Map()
    if a and isinstance(a[0], Opaque):
        return UNKNOWN
    for k, v in (a[0].items() if isinstance(a[0], dict) else m.iterate(a[0], line)) if a else ():
        out[hashable(k)] = v
    out.update(n)
    return out


def _list(m, a, n, line):
    return list(m.iterate(a[0], line)) if a else []


def _all(m, a, n, line):
    return all(m.truth(x) for x in m.iterate(a[0], line))


def _any(m, a, n, line):
    return any(m.truth(x) for x in m.iterate(a[0], line))


def _map(m, a, n, line):
    return [m.invoke(a[0], list(x), line) for x in zip(*(m.iterate(x, line) for x in a[1:]))]


def _filter(m, a, n, line):
    return [x for x in m.iterate(a[1], line) if m.truth(x if a[0] is None else m.invoke(a[0], [x], line))]


def _abs(m, a, n, line):
    return abs(m.number(a[0], line))


def _str(m, a, n, line):
    return (UNKNOWN if isinstance(a[0], Opaque) else m.text(a[0])) if a else ""


def _bool(m, a, n, line):
    return m.truth(a[0]) if a else False


def _reversed(m, a, n, line):
    return list(m.iterate(a[0], line))[::-1]


def _tuple(m, a, n, line):
    return tuple(m.iterate(a[0], line)) if a else ()


PYTHON: Dict[str, Callable] = {
    "len": _len, "int": _int, "float": _float, "str": _str, "bool": _bool, "abs": _abs, "min": _extreme(-1), "max": _extreme(1), "sum": _sum, "sorted": _sorted, "round": _round, "range": _range, "list": _list, "tuple": _tuple, "set": _set, "frozenset": _set,
    "dict": _dict, "enumerate": _enumerate, "zip": _zip, "map": _map, "filter": _filter, "all": _all, "any": _any, "reversed": _reversed, "chr": _chr, "ord": _ord, "isinstance": _instance, "print": _print, "divmod": _divmod, "pow": _pow, "next": _next,
    "iter": lambda m, a, n, line: list(m.iterate(a[0], line)), "repr": lambda m, a, n, line: UNKNOWN if uses_unknown(a[0]) else repr(a[0]) if isinstance(a[0], str) else m.text(a[0]), "setattr": _setattr, "getattr": _python_getattr,
    "bin": lambda m, a, n, line: bin(m.whole_number(a[0])), "hex": lambda m, a, n, line: hex(m.whole_number(a[0])), "oct": lambda m, a, n, line: oct(m.whole_number(a[0])), "eval": lambda m, a, n, line: _arithmetic_text(a[0]), "callable": _is((Closure, Native)),
    "math.sqrt": _sqrt, "math.floor": _floor, "math.ceil": _ceil, "math.trunc": _trunc, "math.gcd": _gcd, "math.fabs": lambda m, a, n, line: float(_abs(m, a, n, line)), "math.pow": lambda m, a, n, line: float(_power(m.number(a[0]), m.number(a[1]))), "math.log": lambda m, a, n, line: _log(m, a, line), "math.log2": lambda m, a, n, line: _log(m, [a[0], 2], line),
    "math.log10": lambda m, a, n, line: _log(m, [a[0], 10], line), "math.prod": lambda m, a, n, line: _reduce(m, [Native("*", lambda m, b, n, line: m.operate("*", b[0], b[1], line)), a[0], 1], n, line), "math.isclose": lambda m, a, n, line: math.isclose(m.number(a[0]), m.number(a[1]), **{k: v for k, v in n.items()}), "math.factorial": lambda m, a, n, line: math.factorial(min(500, m.whole_number(a[0]))),
    "math.isnan": lambda m, a, n, line: math.isnan(m.number(a[0])), "math.hypot": lambda m, a, n, line: math.hypot(*(m.number(x) for x in a)), "functools.reduce": _reduce, "reduce": _reduce, "collections.Counter": _counter, "Counter": _counter, "collections.defaultdict": _defaultdict, "defaultdict": _defaultdict, "collections.deque": _list, "deque": _list,
    "copy.copy": lambda m, a, n, line: copy.copy(a[0]) if not isinstance(a[0], Opaque) else a[0], "copy.deepcopy": lambda m, a, n, line: a[0] if uses_unknown(a[0]) else copy.deepcopy(a[0]), "json.dumps": _json, "itertools.chain": lambda m, a, n, line: [x for y in a for x in m.iterate(y)], "chain": lambda m, a, n, line: [x for y in a for x in m.iterate(y)],
    "heapq.heappush": lambda m, a, n, line: (a[0].append(a[1]), a[0].sort(key=order_key(m)))[2:] or None, "heapq.heappop": lambda m, a, n, line: a[0].pop(0), "heapq.heapify": lambda m, a, n, line: a[0].sort(key=order_key(m)), "itertools.accumulate": lambda m, a, n, line: list(itertools.accumulate(m.iterate(a[0]), lambda x, y: m.operate("+", x, y, line))),
    "re.sub": lambda m, a, n, line: re.sub(a[0], a[1], a[2]) if all(isinstance(x, str) for x in a[:3]) and len(a) == 3 else UNKNOWN, "re.split": lambda m, a, n, line: re.split(a[0], a[1]), "re.findall": lambda m, a, n, line: re.findall(a[0], a[1]), "string.ascii_lowercase": None, "os.path.basename": lambda m, a, n, line: a[0].rsplit("/", 1)[-1] if isinstance(a[0], str) else UNKNOWN,
}  # fmt: skip
SCRIPT_FUNCTIONS: Dict[str, Callable] = {
    "Math.floor": _floor, "Math.ceil": _ceil, "Math.round": _round, "Math.trunc": _trunc, "Math.abs": _abs, "Math.max": _extreme(1), "Math.min": _extreme(-1), "Math.sqrt": _sqrt, "Math.pow": _pow, "Math.sign": lambda m, a, n, line: (m.number(a[0]) > 0) - (m.number(a[0]) < 0), "Math.log": lambda m, a, n, line: _log(m, a, line), "Math.log2": lambda m, a, n, line: _log(m, [a[0], 2], line),
    "Math.log10": lambda m, a, n, line: _log(m, [a[0], 10], line), "Math.cbrt": lambda m, a, n, line: tidy(math.copysign(round(abs(m.number(a[0])) ** (1 / 3), 12), m.number(a[0]))), "Math.hypot": lambda m, a, n, line: math.hypot(*(m.number(x) for x in a)), "parseInt": _parse, "parseFloat": lambda m, a, n, line: _parse(m, a, n, line, float), "Number.parseInt": _parse, "Number.parseFloat": lambda m, a, n, line: _parse(m, a, n, line, float), "Number": lambda m, a, n, line: UNKNOWN if a and isinstance(a[0], Opaque) else m.number(a[0]) if a else 0,
    "String": _str, "Boolean": _bool, "isNaN": lambda m, a, n, line: (lambda x: x != x)(m.number(a[0])), "Number.isNaN": lambda m, a, n, line: isinstance(a[0], float) and a[0] != a[0], "Number.isInteger": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else isinstance(a[0], int) and not isinstance(a[0], bool) or isinstance(a[0], float) and a[0].is_integer(), "Number.isFinite": lambda m, a, n, line: isinstance(a[0], (int, float)) and math.isfinite(a[0]),
    "isFinite": lambda m, a, n, line: math.isfinite(m.number(a[0])), "Array.isArray": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else isinstance(a[0], list), "Array": lambda m, a, n, line: new(m, "Array", a, n, None, line) if len(a) == 1 else list(a), "Array.from": lambda m, a, n, line: _from(m, a, line), "Array.of": lambda m, a, n, line: list(a), "Object.keys": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else [m.text(k) for k in _object(a[0])],
    "Object.values": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else list(_object(a[0]).values()), "Object.entries": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else [[m.text(k), v] for k, v in _object(a[0]).items()], "Object.fromEntries": lambda m, a, n, line: Map({hashable(p[0]): p[1] for p in m.iterate(a[0])}), "Object.assign": lambda m, a, n, line: _assign(a), "Object.freeze": lambda m, a, n, line: a[0],
    "JSON.stringify": _json, "structuredClone": lambda m, a, n, line: copy.deepcopy(a[0]) if not uses_unknown(a[0]) else a[0], "console.log": _print, "String.fromCharCode": lambda m, a, n, line: "".join(chr(m.whole_number(x)) for x in a), "Error": lambda m, a, n, line: Struct("Error", {"message": a[0] if a else ""}), "Symbol": None, "BigInt": lambda m, a, n, line: m.whole_number(a[0]),
}  # fmt: skip
JAVA: Dict[str, Callable] = {
    "Math.floor": _floor, "Math.ceil": _ceil, "Math.round": _round, "Math.abs": _abs, "Math.max": _extreme(1), "Math.min": _extreme(-1), "Math.sqrt": _sqrt, "Math.pow": _pow, "Math.floorMod": lambda m, a, n, line: a[0] % a[1], "Math.floorDiv": lambda m, a, n, line: a[0] // a[1], "Math.cbrt": lambda m, a, n, line: float(math.copysign(round(abs(m.number(a[0])) ** (1 / 3), 12), m.number(a[0]))), "Math.log": lambda m, a, n, line: _log(m, a, line), "Math.log10": lambda m, a, n, line: _log(m, [a[0], 10], line),
    "Math.signum": lambda m, a, n, line: float((m.number(a[0]) > 0) - (m.number(a[0]) < 0)), "Math.toIntExact": lambda m, a, n, line: a[0], "Integer.parseInt": _parse, "Long.parseLong": _parse, "Double.parseDouble": lambda m, a, n, line: _parse(m, a, n, line, float), "Integer.valueOf": lambda m, a, n, line: _parse(m, a, n, line) if isinstance(a[0], str) else int(a[0]), "Long.valueOf": lambda m, a, n, line: _parse(m, a, n, line) if isinstance(a[0], str) else int(a[0]), "Double.valueOf": lambda m, a, n, line: _parse(m, a, n, line, float),
    "String.copyValueOf": lambda m, a, n, line: "".join(m.text(x) for x in a[0]), "String.valueOf": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else "".join(m.text(x) for x in a[0]) if isinstance(a[0], list) else m.text(a[0]), "Integer.toString": lambda m, a, n, line: _radix(int(a[0]), int(a[1]) if len(a) > 1 else 10), "Integer.toBinaryString": lambda m, a, n, line: format(a[0] & 0xFFFFFFFF, "b"), "Integer.toHexString": lambda m, a, n, line: format(a[0] & 0xFFFFFFFF, "x"), "Integer.compare": lambda m, a, n, line: _order(m, a[0], a[1]), "Double.compare": lambda m, a, n, line: _order(m, a[0], a[1]), "Long.compare": lambda m, a, n, line: _order(m, a[0], a[1]),
    "Integer.sum": lambda m, a, n, line: a[0] + a[1], "Integer.max": _extreme(1), "Integer.min": _extreme(-1), "Character.isDigit": lambda m, a, n, line: m.text(a[0]).isdigit(), "Character.isLetter": lambda m, a, n, line: m.text(a[0]).isalpha(), "Character.isAlphabetic": lambda m, a, n, line: m.text(a[0]).isalpha(), "Character.isLetterOrDigit": lambda m, a, n, line: m.text(a[0]).isalnum(), "Character.isUpperCase": lambda m, a, n, line: m.text(a[0]).isupper(), "Character.isLowerCase": lambda m, a, n, line: m.text(a[0]).islower(),
    "Character.isWhitespace": lambda m, a, n, line: m.text(a[0]).isspace(), "Character.toUpperCase": lambda m, a, n, line: _char(m.text(a[0]).upper()), "Character.toLowerCase": lambda m, a, n, line: _char(m.text(a[0]).lower()), "Character.toString": _str, "Character.getNumericValue": lambda m, a, n, line: int(m.text(a[0]), 36), "Character.digit": lambda m, a, n, line: int(m.text(a[0]), int(a[1])), "Character.valueOf": lambda m, a, n, line: a[0], "Character.isSpaceChar": lambda m, a, n, line: m.text(a[0]) == " ",
    "Arrays.asList": lambda m, a, n, line: list(a[0]) if len(a) == 1 and isinstance(a[0], list) else list(a), "List.of": lambda m, a, n, line: list(a[0]) if len(a) == 1 and isinstance(a[0], list) else list(a), "Set.of": lambda m, a, n, line: Bag.of(a), "Map.of": lambda m, a, n, line: Map({hashable(a[i]): a[i + 1] for i in range(0, len(a), 2)}), "Map.entry": lambda m, a, n, line: (a[0], a[1]), "List.copyOf": lambda m, a, n, line: list(m.iterate(a[0])), "Set.copyOf": _set, "Arrays.sort": lambda m, a, n, line: a[0].sort(key=order_key(m) if len(a) < 2 else _by(m, a[1])),
    "Collections.sort": lambda m, a, n, line: a[0].sort(key=order_key(m) if len(a) < 2 or a[1] is None else _by(m, a[1])), "Collections.reverse": lambda m, a, n, line: a[0].reverse(), "Collections.max": _extreme(1), "Collections.min": _extreme(-1), "Collections.emptyList": lambda m, a, n, line: [], "Collections.singletonList": lambda m, a, n, line: [a[0]], "Collections.unmodifiableList": lambda m, a, n, line: a[0], "Collections.swap": lambda m, a, n, line: _swap(a), "Collections.nCopies": lambda m, a, n, line: [a[1]] * int(a[0]), "Collections.frequency": lambda m, a, n, line: sum(m.equal(x, a[1]) for x in a[0]), "Collections.addAll": lambda m, a, n, line: bool([a[0].append(x) for x in a[1:]]),
    "Arrays.stream": lambda m, a, n, line: list(a[0]), "Arrays.fill": lambda m, a, n, line: a[0].__setitem__(slice(None), [a[1]] * len(a[0])) if len(a) == 2 else UNKNOWN, "Arrays.copyOf": lambda m, a, n, line: (list(a[0]) + [0] * int(a[1]))[: int(a[1])], "Arrays.copyOfRange": lambda m, a, n, line: list(a[0][int(a[1]) : int(a[2])]), "Arrays.equals": lambda m, a, n, line: m.equal(a[0], a[1]), "Arrays.toString": _str, "IntStream.range": lambda m, a, n, line: list(range(int(a[0]), int(a[1]))), "IntStream.rangeClosed": lambda m, a, n, line: list(range(int(a[0]), int(a[1]) + 1)), "Stream.of": lambda m, a, n, line: list(a),
    "Objects.equals": lambda m, a, n, line: m.equal(a[0], a[1]), "Objects.isNull": lambda m, a, n, line: m.is_none(a[0]), "Objects.nonNull": lambda m, a, n, line: not m.is_none(a[0]), "Objects.requireNonNull": lambda m, a, n, line: _required(m, a, line), "Optional.of": lambda m, a, n, line: a[0], "Optional.ofNullable": lambda m, a, n, line: a[0], "Optional.empty": lambda m, a, n, line: None, "String.format": _sprintf, "String.join": lambda m, a, n, line: m.text(a[0]).join(m.text(x) for x in (m.iterate(a[1]) if len(a) == 2 and not isinstance(a[1], str) else a[1:])), "System.out.println": _print, "System.out.print": _print,
    "Collectors.toList": lambda m, a, n, line: Native("list", lambda m, b, n, line: list(m.iterate(b[0]))), "Collectors.toSet": lambda m, a, n, line: Native("set", lambda m, b, n, line: Bag.of(m.iterate(b[0]))), "Collectors.joining": lambda m, a, n, line: Native(f"join {key_of(a)}", lambda m, b, n, line: (m.text(a[1]) if len(a) > 1 else "") + (m.text(a[0]) if a else "").join(m.text(x) for x in b[0]) + (m.text(a[2]) if len(a) > 2 else "")), "Comparator.reverseOrder": lambda m, a, n, line: Native("compare reversed", lambda m, b, n, line: -_order(m, b[0], b[1])), "Collections.reverseOrder": lambda m, a, n, line: Native("compare reversed", lambda m, b, n, line: -_order(m, b[0], b[1])), "Comparator.naturalOrder": lambda m, a, n, line: Native("compare", lambda m, b, n, line: _order(m, b[0], b[1])),
    "Comparator.comparing": lambda m, a, n, line: _comparing(a[0]), "Comparator.comparingInt": lambda m, a, n, line: _comparing(a[0]), "Function.identity": lambda m, a, n, line: Native("identity", lambda m, b, n, line: b[0]), "Entry.comparingByKey": lambda m, a, n, line: Native("compare keys", lambda m, b, n, line: _order(m, b[0][0], b[1][0])), "Entry.comparingByValue": lambda m, a, n, line: Native("compare values", lambda m, b, n, line: _order(m, b[0][1], b[1][1])),
}  # fmt: skip
GO: Dict[str, Callable] = {
    "len": _len, "cap": _len, "append": _append, "copy": _copy_into, "delete": lambda m, a, n, line: a[0].pop(hashable(a[1]), None) and None, "min": _extreme(-1), "max": _extreme(1), "panic": lambda m, a, n, line: _panic(line), "print": _print, "println": _print, "fmt.Println": _print, "fmt.Printf": lambda m, a, n, line: _print(m, [_sprintf(m, a, n, line)], n, line), "fmt.Print": _print, "fmt.Sprintf": _sprintf, "fmt.Sprint": lambda m, a, n, line: "".join(m.text(x) for x in a), "errors.New": lambda m, a, n, line: Struct("error", {"0": a[0]}), "fmt.Errorf": lambda m, a, n, line: Struct("error", {"0": a[0]}),
    "strconv.Itoa": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else str(int(a[0])), "strconv.Atoi": _go_parse, "strconv.ParseFloat": lambda m, a, n, line: _go_parse(m, a, n, line, float), "strconv.ParseInt": lambda m, a, n, line: _go_parse(m, a, n, line), "strconv.FormatInt": lambda m, a, n, line: _radix(int(a[0]), int(a[1])), "math.Abs": lambda m, a, n, line: float(_abs(m, a, n, line)), "math.Sqrt": _sqrt, "math.Floor": _floor, "math.Ceil": _ceil, "math.Round": _round, "math.Trunc": _trunc, "math.Max": _extreme(1), "math.Min": _extreme(-1), "math.Pow": lambda m, a, n, line: float(_power(m.number(a[0]), m.number(a[1]))), "math.Mod": lambda m, a, n, line: math.fmod(a[0], a[1]), "math.Cbrt": lambda m, a, n, line: math.copysign(round(abs(a[0]) ** (1 / 3), 12), a[0]),
    "strings.Contains": lambda m, a, n, line: a[1] in a[0], "strings.ContainsRune": lambda m, a, n, line: str(Char(a[1])) in a[0], "strings.ContainsAny": lambda m, a, n, line: any(c in a[0] for c in a[1]), "strings.Split": lambda m, a, n, line: a[0].split(a[1]) if a[1] else list(a[0]), "strings.Fields": lambda m, a, n, line: a[0].split(), "strings.Join": lambda m, a, n, line: a[1].join(m.text(x) for x in a[0]), "strings.Repeat": lambda m, a, n, line: a[0] * min(a[1], 10_000), "strings.ToUpper": lambda m, a, n, line: a[0].upper(), "strings.ToLower": lambda m, a, n, line: a[0].lower(), "strings.TrimSpace": lambda m, a, n, line: a[0].strip(), "strings.Trim": lambda m, a, n, line: a[0].strip(a[1]), "strings.TrimPrefix": lambda m, a, n, line: a[0].removeprefix(a[1]), "strings.TrimSuffix": lambda m, a, n, line: a[0].removesuffix(a[1]),
    "strings.TrimLeft": lambda m, a, n, line: a[0].lstrip(a[1]), "strings.TrimRight": lambda m, a, n, line: a[0].rstrip(a[1]), "strings.HasPrefix": lambda m, a, n, line: a[0].startswith(a[1]), "strings.HasSuffix": lambda m, a, n, line: a[0].endswith(a[1]), "strings.Index": lambda m, a, n, line: a[0].find(a[1]), "strings.IndexRune": lambda m, a, n, line: a[0].find(str(Char(a[1]))), "strings.LastIndex": lambda m, a, n, line: a[0].rfind(a[1]), "strings.IndexByte": lambda m, a, n, line: a[0].find(str(Char(a[1]))), "strings.Count": lambda m, a, n, line: a[0].count(a[1]) if a[1] else len(a[0]) + 1, "strings.Replace": lambda m, a, n, line: a[0].replace(a[1], a[2], a[3]), "strings.ReplaceAll": lambda m, a, n, line: a[0].replace(a[1], a[2]), "strings.EqualFold": lambda m, a, n, line: a[0].lower() == a[1].lower(), "strings.Map": lambda m, a, n, line: "".join(m.text(y) for c in a[1] if (y := m.invoke(a[0], [Char(ord(c))])) != -1),
    "sort.Ints": _go_sort, "sort.Strings": _go_sort, "sort.Float64s": _go_sort, "sort.Slice": _go_slice, "sort.SliceStable": _go_slice, "slices.Sort": _go_sort, "slices.Contains": lambda m, a, n, line: m.holds(a[0], a[1]), "slices.Max": _extreme(1), "slices.Min": _extreme(-1), "slices.Reverse": lambda m, a, n, line: a[0].reverse(), "unicode.IsUpper": lambda m, a, n, line: m.text(a[0]).isupper(), "unicode.IsLower": lambda m, a, n, line: m.text(a[0]).islower(), "unicode.IsLetter": lambda m, a, n, line: m.text(a[0]).isalpha(), "unicode.IsDigit": lambda m, a, n, line: m.text(a[0]).isdigit(), "unicode.IsSpace": lambda m, a, n, line: m.text(a[0]).isspace(), "unicode.ToUpper": lambda m, a, n, line: _char(m.text(a[0]).upper()), "unicode.ToLower": lambda m, a, n, line: _char(m.text(a[0]).lower()),
}  # fmt: skip
CPP: Dict[str, Callable] = {
    "max": _extreme(1), "min": _extreme(-1), "abs": _abs, "fabs": lambda m, a, n, line: float(_abs(m, a, n, line)), "sqrt": _sqrt, "floor": _floor, "ceil": _ceil, "round": _round, "pow": _pow, "to_string": _str, "stoi": lambda m, a, n, line: _leading(m, a, line, int), "atoi": lambda m, a, n, line: _leading(m, a, line, int), "stol": lambda m, a, n, line: _leading(m, a, line, int), "stof": lambda m, a, n, line: _leading(m, a, line, float), "stod": lambda m, a, n, line: _leading(m, a, line, float), "atof": lambda m, a, n, line: _leading(m, a, line, float), "swap": None,
    "sort": _cpp_sort, "reverse": _cpp_reverse, "transform": _cpp_transform, "isdigit": lambda m, a, n, line: m.text(_char_of(a[0])).isdigit(), "isalpha": lambda m, a, n, line: m.text(_char_of(a[0])).isalpha(), "isupper": lambda m, a, n, line: m.text(_char_of(a[0])).isupper(), "islower": lambda m, a, n, line: m.text(_char_of(a[0])).islower(), "isspace": lambda m, a, n, line: m.text(_char_of(a[0])).isspace(), "isalnum": lambda m, a, n, line: m.text(_char_of(a[0])).isalnum(), "tolower": lambda m, a, n, line: _char(m.text(_char_of(a[0])).lower()), "toupper": lambda m, a, n, line: _char(m.text(_char_of(a[0])).upper()),
    "accumulate": lambda m, a, n, line: _sum(m, [_span(a)[0][_span(a)[1] : _span(a)[2]], a[2]], {}, line) if len(a) == 3 else UNKNOWN, "max_element": lambda m, a, n, line: _element(m, a, 1, line), "min_element": lambda m, a, n, line: _element(m, a, -1, line), "count": lambda m, a, n, line: sum(m.equal(x, a[2]) for x in m.iterate(_span(a)[0][_span(a)[1] : _span(a)[2]])), "find": lambda m, a, n, line: _cpp_find(m, a), "make_pair": lambda m, a, n, line: Struct("pair", {"first": a[0], "second": a[1]}), "move": lambda m, a, n, line: a[0], "strlen": _len, "gcd": _gcd, "__gcd": _gcd, "vector": lambda m, a, n, line: new(m, "vector", a, n, None, line), "string": lambda m, a, n, line: new(m, "string", a, n, None, line) if a else "", "int": lambda m, a, n, line: cast(m, "int", a[0], line), "float": lambda m, a, n, line: float(m.number(a[0])), "double": lambda m, a, n, line: float(m.number(a[0])), "malloc": None, "log": lambda m, a, n, line: _log(m, a, line), "cbrt": lambda m, a, n, line: math.copysign(round(abs(m.number(a[0])) ** (1 / 3), 12), m.number(a[0])),
}  # fmt: skip
CPP.update({f"std.{k}": v for k, v in list(CPP.items())})
RUST: Dict[str, Callable] = {
    "Vec.new": lambda m, a, n, line: [], "Vec.with_capacity": lambda m, a, n, line: [], "Vec.from": _list, "VecDeque.new": lambda m, a, n, line: [], "VecDeque.from": _list, "String.new": lambda m, a, n, line: "", "String.with_capacity": lambda m, a, n, line: "", "String.from": lambda m, a, n, line: m.text(a[0]), "String.from_utf8": lambda m, a, n, line: "".join(str(Char(x)) for x in a[0]), "String.from_utf8_lossy": lambda m, a, n, line: "".join(str(Char(x)) for x in a[0]), "HashMap.new": lambda m, a, n, line: Map(), "BTreeMap.new": lambda m, a, n, line: _ordered(Map()), "HashSet.new": lambda m, a, n, line: Bag(), "BTreeSet.new": lambda m, a, n, line: _ordered(Bag()), "HashSet.from": _set, "HashMap.from": lambda m, a, n, line: Map({hashable(k): v for k, v in a[0]}), "Box.new": lambda m, a, n, line: a[0], "Some": lambda m, a, n, line: a[0], "Ok": lambda m, a, n, line: a[0], "Err": lambda m, a, n, line: Struct("Err", {"0": a[0]}),
    "max": _extreme(1), "min": _extreme(-1), "cmp.max": _extreme(1), "cmp.min": _extreme(-1), "std.cmp.max": _extreme(1), "std.cmp.min": _extreme(-1), "print": _print, "f64.from": lambda m, a, n, line: float(a[0]), "i32.from": lambda m, a, n, line: int(a[0]), "char.from": lambda m, a, n, line: Char(a[0]), "char.from_u32": lambda m, a, n, line: Char(a[0]), "char.from_digit": lambda m, a, n, line: Char(ord(_radix(int(a[0]), int(a[1])))), "mem.swap": None, "f64.max": _extreme(1), "f64.min": _extreme(-1), "f64.abs": _abs, "i32.abs": _abs, "f64.sqrt": _sqrt, "f64.powf": lambda m, a, n, line: float(_power(m.number(a[0]), m.number(a[1]))), "f64.floor": _floor, "f64.ceil": _ceil, "f64.round": _round, "i64.pow": lambda m, a, n, line: _power(a[0], a[1]), "i32.pow": lambda m, a, n, line: _power(a[0], a[1]), "u32.pow": lambda m, a, n, line: _power(a[0], a[1]), "i32.from_str_radix": _parse, "u32.from_str_radix": _parse, "panic": lambda m, a, n, line: _panic(line),
}  # fmt: skip
PHP: Dict[str, Callable] = {
    "strlen": _len, "count": _len, "sizeof": _len, "abs": _abs, "max": _extreme(1), "min": _extreme(-1), "floor": _floor, "ceil": _ceil, "round": _round, "sqrt": _sqrt, "pow": lambda m, a, n, line: m.operate("**", a[0], a[1], line), "intval": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else int(re.match(r"\s*[-+]?\d+", a[0])[0]) if isinstance(a[0], str) and re.match(r"\s*[-+]?\d+", a[0]) else int(a[0]) if isinstance(a[0], (int, float)) else 0, "strtoupper": lambda m, a, n, line: a[0].upper(), "strtolower": lambda m, a, n, line: a[0].lower(), "trim": lambda m, a, n, line: a[0].strip(), "implode": lambda m, a, n, line: m.text(a[0]).join(m.text(x) for x in m.iterate(a[1])),
    "join": lambda m, a, n, line: m.text(a[0]).join(m.text(x) for x in m.iterate(a[1])), "explode": lambda m, a, n, line: a[1].split(a[0]), "in_array": lambda m, a, n, line: m.holds(a[1], a[0]), "array_sum": _sum, "array_map": lambda m, a, n, line: _map(m, a, n, line), "array_filter": lambda m, a, n, line: _filter(m, [a[1] if len(a) > 1 else None, a[0]], n, line), "array_reverse": _reversed, "array_keys": lambda m, a, n, line: [k for k, _ in _items(m, a[0])], "array_values": lambda m, a, n, line: [v for _, v in _items(m, a[0])], "array_merge": lambda m, a, n, line: [x for y in a for x in m.iterate(y)], "array_push": lambda m, a, n, line: a[0].extend(a[1:]), "array_pop": lambda m, a, n, line: a[0].pop() if a[0] else None, "str_repeat": lambda m, a, n, line: a[0] * a[1], "strrev": lambda m, a, n, line: a[0][::-1],
    "substr": lambda m, a, n, line: _substr(a), "strpos": lambda m, a, n, line: (lambda i: False if i < 0 else i)(a[0].find(a[1])), "str_replace": lambda m, a, n, line: a[2].replace(a[0], a[1]), "isset": lambda m, a, n, line: not any(m.is_none(x) for x in a), "empty": lambda m, a, n, line: not m.truth(a[0]), "is_null": lambda m, a, n, line: m.is_none(a[0]), "array_key_exists": lambda m, a, n, line: m.holds(a[1], a[0]), "sprintf": _sprintf, "range": lambda m, a, n, line: list(range(a[0], a[1] + 1)), "array_unique": lambda m, a, n, line: list(Bag.of(m.iterate(a[0])).values()), "str_split": lambda m, a, n, line: list(a[0]), "ctype_digit": lambda m, a, n, line: a[0].isdigit(), "is_numeric": lambda m, a, n, line: UNKNOWN if isinstance(a[0], Opaque) else isinstance(a[0], (int, float)) or bool(re.fullmatch(r"\s*[-+]?(\d+\.?\d*|\.\d+)", str(a[0]))),
}  # fmt: skip
CSHARP: Dict[str, Callable] = {
    **{k: v for k, v in JAVA.items() if k.startswith("Math.")}, "Math.Floor": _floor, "Math.Ceiling": _ceil, "Math.Abs": _abs, "Math.Max": _extreme(1), "Math.Min": _extreme(-1), "Math.Sqrt": _sqrt, "Math.Pow": _pow, "int.Parse": _parse, "Int32.Parse": _parse, "double.Parse": lambda m, a, n, line: _parse(m, a, n, line, float), "Convert.ToInt32": _parse, "string.IsNullOrEmpty": lambda m, a, n, line: m.is_none(a[0]) or a[0] == "", "string.IsNullOrWhiteSpace": lambda m, a, n, line: m.is_none(a[0]) or isinstance(a[0], str) and not a[0].strip(), "string.Join": lambda m, a, n, line: m.text(a[0]).join(m.text(x) for x in m.iterate(a[1])), "Console.WriteLine": _print, "char.IsDigit": lambda m, a, n, line: m.text(a[0]).isdigit(), "char.IsLetter": lambda m, a, n, line: m.text(a[0]).isalpha(), "char.IsUpper": lambda m, a, n, line: m.text(a[0]).isupper(), "char.ToUpper": lambda m, a, n, line: _char(m.text(a[0]).upper()), "char.ToLower": lambda m, a, n, line: _char(m.text(a[0]).lower()), "Array.Sort": _go_sort, "Array.Reverse": lambda m, a, n, line: a[0].reverse(),
}  # fmt: skip
KOTLIN: Dict[str, Callable] = {
    **JAVA, "listOf": lambda m, a, n, line: list(a), "mutableListOf": lambda m, a, n, line: list(a), "arrayListOf": lambda m, a, n, line: list(a), "arrayOf": lambda m, a, n, line: list(a), "intArrayOf": lambda m, a, n, line: list(a), "setOf": lambda m, a, n, line: Bag.of(a), "mutableSetOf": lambda m, a, n, line: Bag.of(a), "hashSetOf": lambda m, a, n, line: Bag.of(a), "mapOf": lambda m, a, n, line: Map({hashable(k): v for k, v in a}), "mutableMapOf": lambda m, a, n, line: Map({hashable(k): v for k, v in a}), "hashMapOf": lambda m, a, n, line: Map({hashable(k): v for k, v in a}), "maxOf": _extreme(1), "minOf": _extreme(-1), "println": _print, "print": _print, "sqrt": _sqrt, "abs": _abs, "downTo": lambda m, a, n, line: list(range(a[0], a[1] - 1, -1)), "emptyList": lambda m, a, n, line: [], "StringBuilder": lambda m, a, n, line: "", "IntArray": lambda m, a, n, line: [0] * int(a[0]), "require": lambda m, a, n, line: _require(m, a, line), "check": lambda m, a, n, line: _require(m, a, line),
}  # fmt: skip
RUBY: Dict[str, Callable] = {"print": _print, "Integer": _int, "Float": _float, "String": _str, "Array": _list, "Math.sqrt": _sqrt, "Hash.new": lambda m, a, n, line: _with_zero(a), "Array.new": lambda m, a, n, line: [a[1] if len(a) > 1 else None] * int(a[0]) if a else [], "Set.new": _set, "format": _sprintf, "sprintf": _sprintf, "lambda": lambda m, a, n, line: a[0], "proc": lambda m, a, n, line: a[0]}  # fmt: skip
SWIFT: Dict[str, Callable] = {"max": _extreme(1), "min": _extreme(-1), "abs": _abs, "sqrt": _sqrt, "print": _print, "Int": lambda m, a, n, line: a[0] if isinstance(a[0], int) else int(a[0]) if isinstance(a[0], float) or isinstance(a[0], str) and re.fullmatch(r"[-+]?\d+", a[0]) else None, "Double": lambda m, a, n, line: float(a[0]), "String": _str, "zip": _zip, "Array": _list, "Set": _set}  # fmt: skip
LUA: Dict[str, Callable] = {"print": _print, "tostring": _str, "tonumber": lambda m, a, n, line: tidy(float(a[0])) if re.fullmatch(r"\s*[-+]?\d+(\.\d+)?\s*", m.text(a[0])) else None, "math.floor": lambda m, a, n, line: math.floor(m.number(a[0])), "math.max": _extreme(1), "math.min": _extreme(-1), "math.abs": _abs, "math.sqrt": _sqrt, "string.format": _sprintf, "table.insert": lambda m, a, n, line: a[0].append(a[1]) if len(a) == 2 else a[0].insert(a[1] - 1, a[2])}  # fmt: skip
SHARED: Dict[str, Callable] = {
    "#pairs": lambda m, a, n, line: [(k, Char(ord(v)) if isinstance(v, str) and m.chars and isinstance(a[0], str) else v) for k, v in _items(m, a[0])], "#keys": lambda m, a, n, line: [k for k, _ in _items(m, a[0])], "#values": lambda m, a, n, line: [v for _, v in _items(m, a[0])],
    "#names": lambda m, a, n, line: [m.text(k) if isinstance(k, (int, str)) else k for k, _ in _items(m, a[0])],
}  # fmt: skip
FUNCTIONS = {"python": PYTHON, "javascript": SCRIPT_FUNCTIONS, "typescript": SCRIPT_FUNCTIONS, "tsx": SCRIPT_FUNCTIONS, "java": JAVA, "go": GO, "c": CPP, "cpp": CPP, "rust": RUST, "php": PHP, "csharp": CSHARP, "kotlin": KOTLIN, "scala": JAVA, "ruby": RUBY, "swift": SWIFT, "lua": LUA}
CONSTANTS = {
    "Math.PI": math.pi, "math.pi": math.pi, "math.Pi": math.pi, "Integer.MAX_VALUE": 2**31 - 1, "Integer.MIN_VALUE": -(2**31), "Long.MAX_VALUE": 2**63 - 1, "Long.MIN_VALUE": -(2**63), "math.inf": math.inf, "math.nan": math.nan, "Number.MAX_SAFE_INTEGER": 2**53 - 1, "Number.MIN_SAFE_INTEGER": -(2**53) + 1, "Number.EPSILON": 2.0**-52, "Double.MAX_VALUE": 1.7976931348623157e308,
    "Double.MIN_VALUE": 5e-324, "math.MaxInt64": 2**63 - 1, "math.MinInt64": -(2**63), "math.MaxInt32": 2**31 - 1, "math.MinInt32": -(2**31), "math.MaxInt": 2**63 - 1, "math.MinInt": -(2**63), "math.MaxFloat64": 1.7976931348623157e308, "int.MaxValue": 2**31 - 1, "int.MinValue": -(2**31), "i32.MAX": 2**31 - 1, "i32.MIN": -(2**31), "i64.MAX": 2**63 - 1, "i64.MIN": -(2**63), "u32.MAX": 2**32 - 1, "usize.MAX": 2**64 - 1,
    "string.npos": 2**64 - 1, "std.string.npos": 2**64 - 1, "f64.MAX": 1.7976931348623157e308, "f64.MIN": -1.7976931348623157e308, "f64.INFINITY": math.inf, "f64.NEG_INFINITY": -math.inf, "string.ascii_lowercase": "abcdefghijklmnopqrstuvwxyz", "string.ascii_uppercase": "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "string.digits": "0123456789", "Int.MAX_VALUE": 2**31 - 1, "Int.MIN_VALUE": -(2**31), "Infinity": math.inf, "NaN": math.nan, "INT_MAX": 2**31 - 1, "INT_MIN": -(2**31), "Double.POSITIVE_INFINITY": math.inf, "Double.NEGATIVE_INFINITY": -math.inf,
}  # fmt: skip


def function(m, name: str) -> Any:
    if name in CONSTANTS and "." not in name:
        return CONSTANTS[name]
    short = name.removeprefix("std.") if m.language in ("cpp", "rust") else name.removeprefix("java.util.")
    found = FUNCTIONS.get(m.language, {}).get(short) or SHARED.get(name)
    if found is None and m.language == "rust":
        found = RUST.get(".".join(short.split(".")[-2:]))
    return Native(name, found) if found else None


def constant(m, name: str) -> Any:
    if name in CONSTANTS:
        return CONSTANTS[name]
    return CONSTANTS.get(".".join(name.split(".")[-2:])) if m.language == "rust" else function(m, name)


# ---- small parts of the above ----------------------------------------------------------------------------


def _char(value: str) -> Char:
    return Char(ord(value[0])) if value else Char(0)


def _char_of(value: Any) -> Any:
    return Char(value) if isinstance(value, int) else value


def _ordered(value):
    value.ordered = True
    return value


def _object(value: Any) -> dict:
    return value.fields if isinstance(value, Struct) else value if isinstance(value, dict) else dict(enumerate(value))


def _assign(a: list) -> Any:
    for more in a[1:]:
        if isinstance(more, Opaque) or isinstance(a[0], Opaque):
            return UNKNOWN
        (a[0].fields if isinstance(a[0], Struct) else a[0]).update(_object(more) if more is not None else {})
    return a[0]


def _from(m, a: list, line: int) -> Any:
    source = a[0]
    items = [None] * int(source.get("length", 0)) if isinstance(source, dict) and not isinstance(source, Bag) and "length" in source else list(m.iterate(source.fields["of"] if isinstance(source, Struct) and source.kind == "#map" else source, line))
    return [m.invoke(a[1], [x, i][: max(1, len(getattr(a[1], "params", [1])))]) for i, x in enumerate(items)] if len(a) > 1 else [list(x) if isinstance(x, tuple) else x for x in items]


def _radix(value: int, base: int) -> str:
    if value == 0:
        return "0"
    out, left = "", abs(value)
    while left:
        out, left = "0123456789abcdefghijklmnopqrstuvwxyz"[left % base] + out, left // base
    return ("-" if value < 0 else "") + out


def _log(m, a: list, line: int) -> float:
    x = m.number(a[0], line)
    if x <= 0:
        if m.python:
            raise m.crash("ValueError#builtin", line)
        return -math.inf if x == 0 else math.nan
    base = m.number(a[1], line) if len(a) > 1 else 0
    out = math.log(x) if not base else math.log2(x) if base == 2 else math.log10(x) if base == 10 else math.log(x) / math.log(base)
    return tidy(out) if m.script else out


def _leading(m, a: list, line: int, make) -> Any:
    found = re.match(r"\s*[-+]?\d+" if make is int else r"\s*[-+]?(\d+\.?\d*|\.\d+)", a[0])
    if not found:
        raise m.crash("invalid_argument", line)
    return make(found[0])


def _substr(a: list) -> str:
    whole, start = a[0], a[1] if a[1] >= 0 else max(0, len(a[0]) + a[1])
    count = a[2] if len(a) > 2 and a[2] is not None else len(whole)
    return whole[start : start + count] if count >= 0 else whole[start:count]


def _swap(a: list) -> None:
    a[0][a[1]], a[0][a[2]] = a[0][a[2]], a[0][a[1]]


def _panic(line: int):
    from app.proof.machine import Raised

    raise Raised("panic", None, line)


def _required(m, a, line):
    if m.is_none(a[0]):
        raise m.crash("NullPointerException", line)
    return a[0]


def _require(m, a, line):
    if not m.truth(a[0]):
        raise m.crash("IllegalArgumentException", line)


def _with_zero(a: list) -> Map:
    out = Map()
    out.has_zero, out.zero = bool(a), a[0] if a else None
    if a and isinstance(a[0], Closure):
        raise TypeError("a block")
    return out


def _comparing(by: Any) -> Native:
    return Native(f"compare by {key_of(by)}", lambda m, b, n, line: _order(m, m.invoke(by, [b[0]]), m.invoke(by, [b[1]])))


def _element(m, a, sign, line):
    whole, i, j = _span(a)
    items = whole[i:j]
    if not items:
        return _at(whole, j)
    best = _extreme(sign)(m, [items], {}, line)
    return _at(whole, i + next(k for k, x in enumerate(items) if m.equal(x, best)))


def _cpp_find(m, a):
    whole, i, j = _span(a)
    items = m.iterate(whole)
    return _at(whole, next((k for k in range(i, j) if m.equal(items[k], a[2])), j))


def _arithmetic_text(source: Any) -> Any:
    """`eval` of plain arithmetic, such as "2 + 3 * 4"."""
    if not isinstance(source, str) or not re.fullmatch(r"[\d\s+\-*/().]{1,200}", source) or re.search(r"\*\*\s*\d{3}|\d{8}", source):
        return UNKNOWN
    from app.proof.ir import lower
    from app.proof.machine import Machine
    from app.proof.values import Shared, World

    module = lower("x.py", f"def f():\n    return {source}\n")
    if not module or module.broken:
        return UNKNOWN
    out = Machine(module, World(0, Shared()), 500).run(module.functions["f"], [])
    return out.value if out.kind == "gives" else UNKNOWN


def rust_format(m, value: Any, style: str) -> str:
    if style in ("?", "#?"):
        return f'"{value}"' if isinstance(value, str) else m.text(value)
    if isinstance(value, float) and "." not in style:
        style += "g" if style else ""
    if isinstance(value, float) and re.search(r"\.\d+$", style):
        style += "f"
    return format(value, style)


# ---- arithmetic --------------------------------------------------------------------------------------------


def arithmetic(m, op: str, a: Any, b: Any, line: int) -> Any:
    if op == "+":
        if isinstance(a, str) or isinstance(b, str):
            if isinstance(a, Struct) or isinstance(b, Struct):
                return UNKNOWN_text(m, a, b)
            if m.python and not isinstance(a, Opaque) and not isinstance(b, Opaque) and not (isinstance(a, str) and isinstance(b, str)):
                raise m.crash("TypeError", line)
            one, two = m.text(a), m.text(b)
            _room(one, two)
            return one + two
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple, range)):
            if m.script:
                return m.text(a) + m.text(b)
            _room(a, b)
            return a + b if type(a) is type(b) else list(a) + list(b)
        if isinstance(a, list) and m.language in ("kotlin", "scala"):
            return [*a, b]
        if isinstance(a, dict) and isinstance(b, dict) and not m.script:
            return type(a)({**a, **b})
        if isinstance(a, bytes) and isinstance(b, bytes):
            return a + b
        if isinstance(a, Opaque) and isinstance(b, (list, tuple)) or isinstance(b, Opaque) and isinstance(a, (list, tuple)):
            return m.mystery(f"{key_of(a)} + {key_of(b)}")
        if isinstance(a, Struct) and a.kind == "#at":
            return _at(a.fields["of"], a.fields["i"] + m.whole_number(b, line))
    if op == "-" and isinstance(a, Struct) and a.kind == "#at":
        return a.fields["i"] - b.fields["i"] if isinstance(b, Struct) else _at(a.fields["of"], a.fields["i"] - m.whole_number(b, line))
    if op == "*" and (isinstance(a, (str, list, tuple)) or isinstance(b, (str, list, tuple))) and not m.script:
        whole, count = (a, b) if isinstance(a, (str, list, tuple)) else (b, a)
        if isinstance(whole, (str, list, tuple)) and isinstance(count, (int, Opaque)) and not isinstance(count, float):
            count = m.whole_number(count, line)
            if len(whole) * count > 200_000:
                raise MemoryError
            return whole * count
        if isinstance(whole, list) and isinstance(count, str):
            return count.join(m.text(x) for x in whole)
        raise m.crash("TypeError", line)
    if isinstance(a, Bag) and isinstance(b, (Bag, list)):
        other = b if isinstance(b, Bag) else Bag.of(b)
        return Bag({k: v for k, v in a.items() if k in other}) if op == "&" else Bag({**a, **other}) if op == "|" else Bag({k: v for k, v in a.items() if k not in other}) if op == "-" else Bag({**{k: v for k, v in a.items() if k not in other}, **{k: v for k, v in other.items() if k not in a}})
    if isinstance(a, dict) and isinstance(b, dict) and op == "|":
        return Map({**a, **b})
    if isinstance(a, list) and isinstance(b, list) and m.language == "ruby" and op in "&|-":
        return [x for x in a if m.holds(b, x)] if op == "&" else [x for x in a if not m.holds(b, x)] if op == "-" else list(Bag.of([*a, *b]).values())
    if op == "%" and isinstance(a, str) and m.python:
        return _sprintf(m, [a, *(b if isinstance(b, tuple) else (b,))], {}, line)
    if op == "<<" and isinstance(a, list):
        a.append(b)
        return a
    if op == "<<" and isinstance(a, str) and m.language == "ruby":
        return a + m.text(b)
    if isinstance(a, bool) and isinstance(b, bool) and op in ("&", "|", "^"):
        return a & b if op == "&" else a | b if op == "|" else a ^ b
    if op in ("+", "-") and isinstance(a, Opaque) and isinstance(b, Opaque) or not isinstance(a, (int, float, Opaque)) and isinstance(b, Opaque):
        if not isinstance(a, (int, float, Opaque, str, type(None))):
            return m.mystery(f"{key_of(a)} {op} {key_of(b)}")
    x, y = m.number(a, line), m.number(b, line)
    whole = isinstance(x, int) and isinstance(y, int)
    try:
        if op == "+":
            out = x + y
        elif op == "-":
            out = x - y
        elif op == "*":
            if whole and x.bit_length() + y.bit_length() > MOST_BITS:
                raise MemoryError("a number of that size")
            out = x * y
        elif op == "/":
            if y == 0:
                if m.script or m.strict and not whole:
                    return math.nan if x == 0 or x != x else math.copysign(math.inf, x)
                raise m.crash("ZeroDivisionError", line)
            if whole and m.language not in ("python", "php", "lua", *SCRIPT):
                out = x // y if m.language == "ruby" else abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)
            else:
                out = x / y
                out = tidy(out) if m.language in ("php", *SCRIPT) else out
        elif op == "//":
            if y == 0:
                raise m.crash("ZeroDivisionError", line)
            out = x // y
        elif op in ("%", "rem", "mod"):
            if y == 0:
                if m.script or m.strict and not whole:
                    return math.nan
                raise m.crash("ZeroDivisionError", line)
            out = x % y if m.language in ("python", "ruby", "lua") else (abs(x) % abs(y)) * (1 if x >= 0 else -1) if whole else math.fmod(x, y)
            out = tidy(out) if m.script else out
        elif op == "**" or op == "^" and m.language == "lua":
            if not whole and abs(y) > 1e6:
                raise MemoryError
            if x == 0 and y < 0:
                if m.script:
                    return math.inf
                raise m.crash("ZeroDivisionError", line)
            out = _power(x, y)
            if isinstance(out, complex):
                return math.nan if m.script else UNKNOWN_number(m, x, y)
            out = tidy(out) if m.script else out
        elif op in ("&", "|", "^", "<<", ">>", ">>>", "&^", "shl", "shr", "xor", "and", "or"):
            x, y = int(x), int(y)
            if m.script:
                x, y = _wrap(x, 32), _wrap(y, 32) if op not in ("<<", ">>", ">>>") else y % 32
            if op in ("<<", ">>", ">>>", "shl", "shr") and not 0 <= y < 5_000:
                raise m.crash("ValueError#builtin", line)
            out = x & y if op in ("&", "and") else x | y if op in ("|", "or") else x ^ y if op in ("^", "xor") else x << y if op in ("<<", "shl") else x >> y if op in (">>", "shr") else x & ~y if op == "&^" else (x & 0xFFFFFFFF if m.script else x & (1 << 64) - 1 if x < 0 else x) >> y
            out = _wrap(out, 32) if m.script and op != ">>>" else out
        else:
            return m.mystery(f"{key_of(a)} {op} {key_of(b)}")
    except OverflowError:
        return math.inf
    if isinstance(out, int) and not isinstance(out, bool):
        if m.script and abs(out) >= 2**53:
            return float(out)
        if m.strict and abs(out) >= 2**63 and m.language != "scala":
            return _wrap(out) if out >= 2**64 or m.language in ("java", "csharp", "kotlin", "go") else out
        return int(out)
    return out


def UNKNOWN_text(m, a, b):
    return m.mystery(f"{key_of(a)} + {key_of(b)}")


def UNKNOWN_number(m, x, y):
    return m.mystery(f"{x} ** {y}")


# ---- methods -------------------------------------------------------------------------------------------------


def on_nothing(m, name: str, args: list, line: int) -> Any:
    """Methods that also work on a missing value, where the language has an Option."""
    if m.language in ("rust", "java"):
        if name in ("is_none", "isEmpty"):
            return True
        if name in ("is_some", "isPresent"):
            return False
        if name in ("unwrap_or", "orElse"):
            return args[0]
        if name in ("unwrap_or_else", "orElseGet", "or_else"):
            return m.invoke(args[0], [])
        if name in ("map", "and_then", "filter", "as_ref", "cloned", "copied", "ok", "flatMap", "as_deref", "as_mut", "take"):
            return None
        if name in ("unwrap", "expect") and m.language == "rust":
            raise m.crash("unwrap", line)
        if name in ("ok_or", "ok_or_else"):
            return Struct("Err", {"0": args[0]})
        if name == "unwrap_or_default":
            return 0
        if name == "ifPresent":
            return None
    if m.language == "ruby" and name in ("nil?", "to_s", "to_a", "to_i"):
        return {"nil?": True, "to_s": "", "to_a": [], "to_i": 0}[name]
    if m.language == "kotlin" and name in ("isNullOrEmpty", "isNullOrBlank"):
        return True
    return UNKNOWN


def _another(owner: Opaque) -> Opaque:
    """A copy: the same content, but changing one leaves the other alone."""
    made = Opaque(owner.key, owner.world)
    made.changed = dict(owner.changed)
    return made


def on_mystery(m, owner: Opaque, name: str, args: list, line: int) -> Any:
    """Questions about a mystery value whose answers have to fit together."""
    if name in ("length", "size", "len", "count") and not args:
        m.assumed.add(owner.key)
        return len(owner.items())
    if name in ("isEmpty", "is_empty", "empty", "empty?") and not args and m.language != "java" or name == "isEmpty":
        m.assumed.add(owner.key)
        return not owner.items()
    if name in ("is_none", "nil?"):
        return m.is_none(owner)
    if name in ("is_some", "isPresent"):
        return not m.is_none(owner)
    if name in ("clone", "to_owned", "to_vec", "copied", "cloned", "copy") and not args:
        return _another(owner)
    if name in ("iter", "into_iter", "iter_mut", "as_ref", "as_str", "borrow", "as_mut", "stream") and not args:
        return owner
    if name in ("equals", "eql?") and args:
        return m.equal(owner, args[0])
    if name == "get" and args and m.python and isinstance(args[0], str):
        found = m.mystery(f"{owner.key}[{key_of(args[0])}]")
        return (args[1] if len(args) > 1 else None) if m.is_none(found) else found
    if name in ("unwrap_or", "orElse") and args:
        return args[0] if m.is_none(owner) else owner
    if name in ("forEach", "each", "for_each") and args and isinstance(args[0], Closure):
        for x in owner.items():
            m.invoke(args[0], [x])
        return None
    if name in ("map", "filter", "some", "every", "find", "reduce", "any", "all", "select", "collect") and args and isinstance(args[0], Closure):
        if owner.missing:
            return UNKNOWN
        return method(m, owner.items(), name, args, {}, line, lambda v: None)
    return UNKNOWN


def attribute(m, owner: Any, name: str, line: int) -> Any:
    if name == "npos":
        return 2**64 - 1
    if name in ("length", "Length", "size", "Count", "count", "indices", "lastIndex", "isEmpty", "first", "last", "values", "keys", "entries") and isinstance(owner, (str, list, tuple, dict, range)):
        if name in ("length", "Length") or name in ("size", "Count", "count") and m.language in ("kotlin", "csharp", "swift", "scala") or name == "size" and m.script and isinstance(owner, Bag):
            return len(owner)
        if name == "indices":
            return range(len(owner))
        if name == "lastIndex":
            return len(owner) - 1
        if m.language == "swift":
            items = list(m.iterate(owner))
            if name == "isEmpty":
                return not items
            if name in ("first", "last"):
                return (items[0] if name == "first" else items[-1]) if items else None
        if name in ("values", "keys", "entries") and isinstance(owner, dict) and m.language == "kotlin":
            return list(owner.values()) if name == "values" else list(owner) if name == "keys" else list(owner.items())
    if isinstance(owner, tuple):
        if name.isdigit() and int(name) < len(owner):
            return owner[int(name)]
        if name in ("first", "second", "key", "value", "Key", "Value", "Item1", "Item2") and len(owner) >= 2:
            return owner[0 if name in ("first", "key", "Key", "Item1") else 1]
    if m.script:
        if isinstance(owner, (list, str)) and (callable_name := name) in ("map", "filter", "push", "includes", "join"):
            return Native(callable_name, lambda m, a, n, at: method(m, owner, name, a, n, at, lambda v: None))
        if isinstance(owner, (list, dict, str, int, float, bool)):
            return None if name not in ("prototype", "constructor", "__proto__") else UNKNOWN
    if m.python and isinstance(owner, (int, float, str, list, tuple, dict)):
        if name in ("append", "add", "get", "lower", "upper", "strip", "items", "count", "index", "real", "imag", "numerator", "denominator") or hasattr({Map: dict, Bag: set}.get(type(owner), type(owner)), name):
            return Native(name, lambda m, a, n, at: method(m, owner, name, a, n, at, lambda v: None)) if name not in ("real", "imag", "numerator", "denominator") else getattr(owner, name)
        raise m.crash("AttributeError", line)
    if isinstance(owner, float) and name in ("NaN",):
        return math.nan
    return UNKNOWN


_CHANGES_TEXT = {"append", "push_back", "push", "push_str", "insert", "pop_back", "pop", "erase", "clear", "deleteCharAt", "setCharAt", "reverse", "delete", "setLength", "replace", "concat", "remove", "upcase!", "downcase!", "strip!", "Append", "extend", "truncate", "resize", "WriteString", "WriteByte", "WriteRune", "add"}


def method(m, x: Any, name: str, a: list, n: dict, line: int, put: Callable) -> Any:
    if m.language == "rust" and not (isinstance(x, Struct) and x.kind in ("Err", "#entry")):  # an Option that holds something is that thing
        if name in ("unwrap", "expect", "unwrap_or", "unwrap_or_default", "unwrap_or_else", "ok", "ok_or", "ok_or_else", "map_err", "as_deref", "to_owned", "into", "borrow", "deref", "or", "or_else"):
            return x
        if name in ("is_some", "is_ok", "is_none", "is_err"):
            return name in ("is_some", "is_ok")
        if name in ("parse",) and isinstance(x, list) and all(isinstance(v, Char) for v in x):
            return _text_method(m, "".join(map(str, x)), name, a, n, line, put)
        if name in ("map", "and_then", "is_some_and") and not isinstance(x, (list, tuple, dict, range)):
            return m.invoke(a[0], [x])
    if m.language == "java" and name in ("orElse", "orElseGet", "orElseThrow", "isPresent", "getAsInt", "getAsDouble", "ifPresent") or m.language == "java" and name == "get" and not a and isinstance(x, (int, float, str)):
        return True if name == "isPresent" else m.invoke(a[0], [x]) if name == "ifPresent" else x
    if name in ("equals", "Equals", "eq") and a and isinstance(x, dict):
        return m.equal(x, a[0])
    if isinstance(x, Char):
        return _char_method(m, x, name, a)
    if isinstance(x, str):
        return _text_method(m, x, name, a, n, line, put)
    if isinstance(x, Bag):
        return _set_method(m, x, name, a, n, line)
    if isinstance(x, dict):
        return _map_method(m, x, name, a, n, line)
    if isinstance(x, range):
        x = list(x)
    if isinstance(x, (list, tuple)):
        return _list_method(m, x, name, a, n, line)
    if isinstance(x, (int, float)):
        return _number_method(m, x, name, a, line)
    if isinstance(x, Struct):
        return _struct_method(m, x, name, a, n, line)
    if isinstance(x, (Closure, Native)):
        if name in ("call", "apply", "accept", "test", "invoke", "Invoke", "get", "applyAsInt"):
            return m.invoke(x, a[1:] if m.script else a, line)
        if name == "reversed":
            return Native(f"compare {key_of(x)} reversed", lambda m, b, n, at: -m.number(m.invoke(x, [b[0], b[1]])))
        if name in ("thenComparing", "thenComparingInt"):
            return Native(f"compare {key_of(x)} then {key_of(a[0])}", lambda m, b, n, at: m.number(m.invoke(x, b)) or m.number(m.invoke(a[0], b) if len(getattr(a[0], "params", [1, 2])) == 2 else _order(m, m.invoke(a[0], [b[0]]), m.invoke(a[0], [b[1]]))))
    return UNKNOWN


def _char_method(m, x: Char, name: str, a: list) -> Any:
    s = str(x)
    simple = {
        "is_alphabetic": s.isalpha(), "is_ascii_alphabetic": s.isalpha(), "is_numeric": s.isnumeric(), "is_uppercase": s.isupper(), "is_ascii_uppercase": s.isupper(), "is_lowercase": s.islower(), "is_ascii_lowercase": s.islower(), "is_whitespace": s.isspace(), "is_alphanumeric": s.isalnum(), "is_ascii_digit": s.isdigit() and s.isascii(), "is_ascii_punctuation": s.isascii() and not s.isalnum() and s.isprintable() and s != " ",
        "to_ascii_uppercase": _char(s.upper()), "to_ascii_lowercase": _char(s.lower()), "to_uppercase": s.upper(), "to_lowercase": s.lower(), "to_string": s, "toString": s, "clone": x, "charValue": x, "isDigit": s.isdigit(), "isLetter": s.isalpha(), "uppercaseChar": _char(s.upper()), "lowercaseChar": _char(s.lower()), "digitToInt": int(s) if s.isdigit() else 0, "is_ascii": s.isascii(), "to_owned": x, "hashCode": int(x), "isLetterOrDigit": s.isalnum(), "isWhitespace": s.isspace(),
    }  # fmt: skip
    if name in simple:
        return simple[name]
    if name == "is_digit":
        return s.isalnum() and s.isascii() and int(s, 36) < a[0]
    if name == "to_digit":
        return int(s, 36) if s.isalnum() and s.isascii() and int(s, 36) < a[0] else None
    if name in ("equals", "eq"):
        return m.equal(x, a[0])
    if name in ("compareTo", "cmp"):
        return int(x) - int(a[0])
    if name == "eq_ignore_ascii_case":
        return s.lower() == str(a[0]).lower()
    return UNKNOWN


def _number_method(m, x: Any, name: str, a: list, line: int) -> Any:
    if name in ("toString", "to_string", "to_s", "ToString"):
        return _radix(x, int(a[0])) if a and isinstance(a[0], int) and isinstance(x, int) else m.text(x)
    if name == "toFixed":
        from decimal import ROUND_HALF_UP, Decimal

        return str(Decimal(x).quantize(Decimal(1).scaleb(-int(a[0] if a else 0)), ROUND_HALF_UP)) if math.isfinite(x) else m.text(x)
    if name in ("abs", "sqrt", "floor", "ceil", "round", "trunc"):
        return {"abs": _abs, "sqrt": _sqrt, "floor": _floor, "ceil": _ceil, "round": _round, "trunc": _trunc}[name](m, [x, *a], {}, line)
    if name in ("pow", "powi", "powf"):
        return _power(x, a[0])
    if name in ("max", "min", "coerceAtLeast", "coerceAtMost"):
        return _extreme(1 if name in ("max", "coerceAtLeast") else -1)(m, [x, a[0]], {}, line)
    if name in ("intValue", "toInt", "to_i", "longValue", "toLong"):
        return int(x)
    if name in ("doubleValue", "toDouble", "to_f", "floatValue"):
        return float(x)
    if name in ("equals", "eq", "eql?"):
        return m.equal(x, a[0])
    if name in ("compareTo", "cmp", "partial_cmp", "total_cmp"):
        return _order(m, x, a[0])
    if name in ("clone", "to_owned", "into", "unwrap", "get", "expect", "ok", "try_into", "hashCode", "as_ref"):
        return x if isinstance(x, int) or name != "hashCode" else UNKNOWN
    if name == "is_integer":
        return float(x).is_integer()
    if name == "rem_euclid":
        return x % abs(a[0])
    if name in ("is_positive", "is_negative"):
        return x > 0 if name == "is_positive" else x < 0
    if name == "signum":
        return (x > 0) - (x < 0)
    if name in ("is_nan", "isNaN"):
        return x != x
    if name == "fract":
        return x - int(x)
    if name in ("zero?", "even?", "odd?", "positive?", "negative?"):
        return {"zero?": x == 0, "even?": x % 2 == 0, "odd?": x % 2 == 1, "positive?": x > 0, "negative?": x < 0}[name]
    if name == "times":
        if not a:
            return list(range(x))
        for i in range(x):
            m.invoke(a[0], [i])
        return x
    if name in ("upto", "downto"):
        items = range(x, a[0] + 1) if name == "upto" else range(x, a[0] - 1, -1)
        for i in items:
            m.invoke(a[1], [i])
        return x
    if name in ("wrapping_add", "wrapping_sub", "wrapping_mul", "saturating_sub", "saturating_add"):
        out = x + a[0] if "add" in name else x - a[0] if "sub" in name else x * a[0]
        return max(0, out) if name == "saturating_sub" else out
    if name == "bit_length":
        return x.bit_length()
    if name in ("unwrap_or", "unwrap_or_default"):
        return x
    return UNKNOWN


def _pattern(m, x: Any) -> Optional[Any]:
    """A regular expression written in the code, if Python reads it the same way."""
    if isinstance(x, Opaque) and x.key[:1] == "/" and m.language in (*SCRIPT, "ruby"):
        body, _, flags = x.key[1:].rpartition("/")
        return re.compile(body, (re.I if "i" in flags else 0) | (re.M if "m" in flags else 0)), "g" in flags
    return None


def _test(m, given: Any) -> Callable[[str], bool]:
    """Rust: a character, a text, a list of characters or a question about a character."""
    if isinstance(given, (Closure, Native)):
        return lambda c: m.truth(m.invoke(given, [Char(ord(c))]))
    if isinstance(given, Opaque):
        return lambda c: m.truth(_char_method(m, Char(ord(c)), given.key.split(".")[-1], []))
    wanted = [str(v) for v in given] if isinstance(given, list) else [str(given)]
    return lambda c: c in wanted


def _text_method(m, x: str, name: str, a: list, n: dict, line: int, put: Callable) -> Any:
    if any(isinstance(v, Opaque) for v in a) and _pattern(m, a[0]) is None and not (m.language == "rust" and name in ("trim_matches", "split", "find", "chars", "all", "any", "contains")):
        return UNKNOWN
    first = a[0] if a else None
    word = lambda i=0: m.text(a[i])  # noqa: E731
    language = m.language
    if name in _CHANGES_TEXT and language in ("cpp", "c", "java", "rust", "ruby", "csharp", "kotlin", "go") and not (language == "ruby" and name in ("reverse", "delete", "insert", "replace")) and not (language in ("java", "kotlin", "csharp") and name in ("replace", "concat")) and not (language == "rust" and name in ("replace",)) and not (language == "java" and name == "add"):
        given, out = None, x
        if name in ("append", "push_back", "push", "push_str", "Append", "WriteString", "WriteByte", "WriteRune", "add"):
            out = x + (m.text(a[1]) * a[0] if language == "cpp" and len(a) == 2 and isinstance(a[0], int) else word())
            given = out
        elif name == "extend":
            out = x + "".join(m.text(v) for v in m.iterate(first))
        elif name in ("pop_back", "pop"):
            if not x and language != "rust":
                raise m.crash("IndexOutOfBounds", line)
            out, given = x[:-1], Char(ord(x[-1])) if x else None
        elif name == "clear":
            out = ""
        elif name in ("insert", "insert_str"):
            i = m.whole_number(first)
            if not 0 <= i <= len(x):
                raise m.crash("IndexOutOfBounds", line)
            out = given = x[:i] + word(1) + x[i:]
        elif name in ("deleteCharAt", "remove"):
            i = m.whole_number(first)
            if not 0 <= i < len(x):
                raise m.crash("IndexOutOfBounds", line)
            out = x[:i] + x[i + 1 :]
            given = out if name == "deleteCharAt" else Char(ord(x[i]))
        elif name == "delete":
            out = given = x[: a[0]] + x[a[1] :]
        elif name == "erase":
            if isinstance(first, Struct):
                return UNKNOWN
            out = given = x[: a[0]] + (x[a[0] + a[1] :] if len(a) > 1 else "")
        elif name == "setCharAt":
            out = x[: a[0]] + word(1) + x[a[0] + 1 :]
        elif name == "setLength" or name == "truncate" or name == "resize":
            out = x[: a[0]]
        elif name == "reverse":
            out = given = x[::-1]
        else:
            return UNKNOWN
        put(out)
        return given
    if name in ("length", "size", "len", "count", "bytesize") and not a:
        return len(x.encode()) if language in ("rust", "go") else len(x)
    pattern = _pattern(m, first) if a else None
    if pattern:
        found, every = pattern
        if name in ("replace", "replaceAll", "gsub", "sub"):
            repl = re.sub(r"\$(\d)", r"\\\1", a[1]) if isinstance(a[1], str) else lambda hit: m.text(m.invoke(a[1], [hit[0]]))
            return found.sub(repl, x, 0 if every or name in ("replaceAll", "gsub") else 1)
        if name == "split":
            return found.split(x)
        if name in ("match", "scan") and (every or name == "scan"):
            return found.findall(x) or (None if name == "match" else [])
        if name == "search":
            return hit.start() if (hit := found.search(x)) else -1
        return UNKNOWN
    if name in ("charAt", "at", "get", "elementAt", "ElementAt", "nth") and a:
        i = m.whole_number(first)
        if not 0 <= i < len(x):
            if m.script:
                return "" if name == "charAt" else x[i] if name == "at" and -len(x) <= i < 0 else None
            if language == "rust":
                return None
            raise m.crash("IndexOutOfBounds", line)
        return Char(ord(x[i])) if m.chars else x[i]
    if name in ("charCodeAt", "codePointAt"):
        i = m.whole_number(first) if a else 0
        return ord(x[i]) if 0 <= i < len(x) else math.nan
    if name in ("substring", "subSequence", "Substring"):
        i, j = m.whole_number(first), m.whole_number(a[1]) if len(a) > 1 else len(x)
        if m.script:
            i, j = sorted((min(max(i, 0), len(x)), min(max(j, 0), len(x))))
            return x[i:j]
        j = i + j if name == "Substring" and len(a) > 1 else j
        if not 0 <= i <= j <= len(x):
            raise m.crash("IndexOutOfBounds", line)
        return x[i:j]
    if name == "substr":
        i = m.whole_number(first)
        if language == "cpp" and i > len(x):
            raise m.crash("out_of_range", line)
        i = max(0, len(x) + i) if i < 0 else i
        return x[i : i + m.whole_number(a[1])] if len(a) > 1 else x[i:]
    if name == "slice" and m.script:
        return x[slice(*(None if v is None else m.whole_number(v) for v in (a + [None, None])[:2]))]
    if name in ("toUpperCase", "upper", "to_uppercase", "upcase", "ToUpper", "uppercase", "uppercased", "to_ascii_uppercase", "toUpperCase"):
        return x.upper()
    if name in ("toLowerCase", "lower", "to_lowercase", "downcase", "ToLower", "lowercase", "lowercased", "to_ascii_lowercase", "casefold"):
        return x.lower()
    if name in ("trim", "strip", "Trim"):
        return x.strip(first) if m.python and a and first is not None else x.strip()
    if name in ("trimStart", "trim_start", "lstrip", "stripLeading", "TrimStart"):
        return x.lstrip(*[v for v in a if isinstance(v, str)])
    if name in ("trimEnd", "trim_end", "rstrip", "stripTrailing", "TrimEnd"):
        return x.rstrip(*[v for v in a if isinstance(v, str)])
    if name == "trim_matches":
        test = _test(m, first)
        while x and test(x[0]):
            x = x[1:]
        while x and test(x[-1]):
            x = x[:-1]
        return x
    if name in ("startsWith", "startswith", "starts_with", "start_with?", "StartsWith", "hasPrefix"):
        return x.startswith(tuple(first) if isinstance(first, tuple) else word())
    if name in ("endsWith", "endswith", "ends_with", "end_with?", "EndsWith", "hasSuffix"):
        return x.endswith(tuple(first) if isinstance(first, tuple) else word())
    if name in ("contains", "includes", "include?", "Contains", "containsKey"):
        if isinstance(first, (Closure, list)):
            return any(map(_test(m, first), x))
        return word() in x
    if name in ("indexOf", "find", "index", "IndexOf"):
        if name == "find" and language == "rust":
            test = _test(m, first) if not isinstance(first, str) else None
            i = next((i for i, c in enumerate(x) if test(c)), -1) if test else x.find(first)
            return None if i < 0 else i
        i = x.find(word(), *(m.whole_number(v) for v in a[1:2]))
        if i < 0 and m.python and name == "index":
            raise m.crash("ValueError#builtin", line)
        return (2**64 - 1 if language == "cpp" else None if language == "ruby" else -1) if i < 0 else i
    if name in ("lastIndexOf", "rfind", "rindex"):
        return x.rfind(word())
    if name in ("split", "Split"):
        if m.python:
            if a and first == "":
                raise m.crash("ValueError#builtin", line)
            return x.split(*a, **n)
        if first is None:
            return x.split() if language == "ruby" else [x]
        if isinstance(first, (Closure, list)) or language == "rust" and not isinstance(first, (str, Char)):
            return "".join("\0" if _test(m, first)(c) else c for c in x).split("\0")
        gap = word()
        if language == "java":
            parts = re.split(gap, x) if re.escape(gap) != gap or gap == "" else x.split(gap)
            parts = [p for p in parts if p is not None]
            if gap == "":
                parts = list(x) or [""]
            while len(parts) > 1 and parts[-1] == "":
                parts.pop()
            return parts
        parts = x.split(gap) if gap else list(x)
        if language == "ruby":
            while parts and parts[-1] == "":
                parts.pop()
            if gap == " ":
                return x.split()
        return parts[: m.whole_number(a[1])] if m.script and len(a) > 1 and a[1] is not None else parts
    if name in ("split_whitespace", "split_ascii_whitespace"):
        return x.split()
    if name in ("splitlines", "lines"):
        return x.splitlines()
    if name in ("rsplit", "partition", "rpartition") and m.python:
        return getattr(x, name)(*a)
    if name == "join" and m.python:
        items = list(m.iterate(first, line))
        if any(not isinstance(v, (str, Opaque)) for v in items):
            raise m.crash("TypeError", line)
        return x.join(m.text(v) for v in items)
    if name in ("replace", "replaceAll", "replace_all", "Replace", "gsub", "sub", "replaceFirst", "tr", "replacen"):
        if isinstance(a[1], Closure):
            return UNKNOWN
        if language == "java" and name in ("replaceAll", "replaceFirst"):
            return re.sub(word(), re.sub(r"\$(\d)", r"\\\1", word(1)), x, 0 if name == "replaceAll" else 1)
        if language == "rust" and not isinstance(first, (str, Char)):
            test = _test(m, first)
            return "".join(word(1) if test(c) else c for c in x)
        return x.replace(word(), word(1), 1 if m.script and name == "replace" or name in ("sub", "replaceFirst") else int(a[2]) if len(a) > 2 else -1)
    if name in ("repeat", "Repeat"):
        count = m.whole_number(first)
        if count < 0:
            raise m.crash("RangeError", line)
        return x * min(count, 10_000)
    if name in ("padStart", "padEnd", "rjust", "ljust", "center", "zfill", "PadLeft", "PadRight"):
        width, fill = m.whole_number(first), m.text(a[1]) if len(a) > 1 else " "
        if name == "center":
            return x.center(width, fill)
        if name == "zfill":
            return x.zfill(width)
        gap = (fill * max(0, width))[: max(0, width - len(x))]
        return gap + x if name in ("padStart", "rjust", "PadLeft") else x + gap
    if name in ("isEmpty", "is_empty", "empty", "empty?", "isBlank", "isNullOrEmpty", "blank?"):
        return not (x.strip() if name in ("isBlank", "blank?") else x)
    if name in ("isNotEmpty", "isNotBlank"):
        return bool(x)
    if name in ("toCharArray", "chars", "ToCharArray", "bytes", "as_bytes", "into_bytes", "iter", "asIterable", "toList", "char_indices", "each_char", "to_vec"):
        items = [Char(ord(c)) for c in x] if m.chars else list(x)
        if name == "each_char" and a:
            for c in items:
                m.invoke(a[0], [c])
            return x
        return [(i, c) for i, c in enumerate(items)] if name == "char_indices" else items
    if name in ("equals", "eq", "Equals", "eql?"):
        return m.equal(x, first)
    if name in ("equalsIgnoreCase", "eq_ignore_ascii_case"):
        return isinstance(first, str) and x.lower() == first.lower()
    if name in ("compareTo", "cmp", "compare", "localeCompare", "strcmp"):
        return (x > first) - (x < first)
    if name in ("toString", "to_string", "to_owned", "clone", "as_str", "to_s", "str", "c_str", "into", "String", "trim_end_matches", "valueOf", "unwrap", "to_str", "ToString", "dup", "copy", "expect", "intern", "to_sym", "as_ref"):
        return x if name != "trim_end_matches" else UNKNOWN
    if name in ("parse", "toInt", "to_i", "toIntOrNull", "parse_int", "to_f"):
        found = re.fullmatch(r"[-+]?\d+", x)
        if name == "to_i":
            return int(hit[0]) if (hit := re.match(r"\s*[-+]?\d+", x)) else 0
        if found:
            return int(x)
        real = re.fullmatch(r"[-+]?\d+\.\d*", x)
        return float(x) if real and name in ("parse", "to_f") else Struct("Err", {"0": "parse"}) if name == "parse" else None if name.endswith("Null") else UNKNOWN
    if name in ("isdigit", "isalpha", "isalnum", "isupper", "islower", "isspace", "isnumeric", "isdecimal", "istitle", "isidentifier", "isascii", "title", "capitalize", "swapcase", "count", "removeprefix", "removesuffix", "encode", "expandtabs", "translate", "format") and m.python:
        if name == "format" and (uses_unknown(a) or n):
            return UNKNOWN
        return getattr(x, name)(*a)
    if name in ("capitalize", "swapcase", "reverse", "reversed"):
        return x[::-1] if name.startswith("rev") else getattr(x, name)()
    if name == "count":
        return x.count(word()) if isinstance(first, (str, Char)) else sum(m.truth(m.invoke(first, [Char(ord(c)) if m.chars else c])) for c in x)
    if name in ("begin", "end", "rbegin", "rend") and language == "cpp":
        return _at(x[::-1] if name[0] == "r" else x, 0 if name.endswith("begin") else len(x), put)
    if name in ("front", "back", "first", "last"):
        if not x:
            raise m.crash("IndexOutOfBounds", line)
        return Char(ord(x[0 if name in ("front", "first") else -1])) if m.chars else x[0 if name in ("front", "first") else -1]
    if name in ("matches",) and isinstance(first, str) and language == "java":
        return bool(re.fullmatch(first, x))
    if name == "concat":
        return x + "".join(m.text(v) for v in a)
    if name in ("strip_prefix", "strip_suffix"):
        gap = word()
        return (x[len(gap) :] if x.startswith(gap) else None) if name == "strip_prefix" else (x[: len(x) - len(gap)] if x.endswith(gap) else None)
    if name == "hashCode":
        out = 0
        for c in x:
            out = _wrap(31 * out + ord(c), 32)
        return out
    if name == "is_char_boundary":
        return True
    if name in ("map", "filter", "any", "all", "forEach", "for_each", "filterNot", "none"):
        return _list_method(m, m.iterate(x), name, a, n, line)
    return UNKNOWN


def _struct_method(m, x: Struct, name: str, a: list, n: dict, line: int) -> Any:
    if x.kind == "#map":  # JavaScript's Map
        whole = x.fields["of"]
        if name == "get":
            return whole.get(hashable(a[0]))
        if name == "set":
            whole[hashable(a[0])] = a[1]
            return x
        if name == "has":
            return hashable(a[0]) in whole
        if name == "delete":
            return whole.pop(hashable(a[0]), UNKNOWN) is not UNKNOWN
        if name in ("keys", "values", "entries"):
            return list(whole) if name == "keys" else list(whole.values()) if name == "values" else [[k, v] for k, v in whole.items()]
        if name == "forEach":
            for k, v in list(whole.items()):
                m.invoke(a[0], [v, k])
            return None
        if name == "clear":
            whole.clear()
            return None
    if x.kind == "#heap":
        items, by = x.fields["items"], x.fields["by"]
        best = lambda: min(range(len(items)), key=lambda i: (_by(m, by) if by is not None else order_key(m))(items[i]))  # noqa: E731
        largest = m.language == "cpp" and by is None
        if largest:
            best = lambda: max(range(len(items)), key=lambda i: order_key(m)(items[i]))  # noqa: E731
        if name in ("add", "offer", "push"):
            items.append(a[0])
            return True
        if name in ("poll", "remove", "pop"):
            return items.pop(best()) if items else None
        if name in ("peek", "top"):
            return items[best()] if items else None
        if name in ("isEmpty", "empty"):
            return not items
        if name == "size":
            return len(items)
    if x.kind == "#entry":
        whole, key = x.fields["of"], x.fields["key"]
        if name in ("or_insert", "or_default", "or_insert_with"):
            if key not in whole:
                whole[key] = a[0] if name == "or_insert" else m.invoke(a[0], []) if a else 0
            return whole[key]
        if name == "and_modify":
            return x
    if x.kind == "Err":
        if name in ("is_err", "is_ok"):
            return name == "is_err"
        if name in ("unwrap", "expect"):
            raise m.crash("unwrap", line)
        if name == "unwrap_or":
            return a[0]
        if name in ("unwrap_or_default", "ok"):
            return 0 if name != "ok" else None
        if name == "unwrap_or_else":
            return m.invoke(a[0], [x.fields.get("0")])
        if name == "map_err":
            return Struct("Err", {"0": m.invoke(a[0], [x.fields.get("0")])})
        if name in ("map", "and_then"):
            return x
    if name in ("clone", "copy") and not a:
        return copy.deepcopy(x) if not uses_unknown(x) else Struct(x.kind, dict(x.fields))
    if name in ("getMessage", "Error", "message"):
        return next(iter(x.fields.values()), "")
    if name in ("equals", "eq"):
        return m.equal(x, a[0])
    return UNKNOWN


def _set_method(m, x: Bag, name: str, a: list, n: dict, line: int) -> Any:
    if name in ("add", "insert", "append", "Add"):
        fresh = hashable(a[0]) not in x
        x.setdefault(hashable(a[0]), a[0])
        return None if m.python else x if m.script else fresh
    if name in ("contains", "has", "include?", "Contains", "member?"):
        return m.holds(x, a[0])
    if name in ("remove", "delete", "discard", "erase", "Remove"):
        if name == "remove" and m.python and hashable(a[0]) not in x:
            raise m.crash("KeyError", line)
        return x.pop(hashable(a[0]), UNKNOWN) is not UNKNOWN if not m.python else x.pop(hashable(a[0]), None) and None
    if name in ("size", "len", "length", "count") and not a:
        return len(x)
    if name in ("isEmpty", "is_empty", "empty", "empty?"):
        return not x
    if name in ("clear",):
        return x.clear()
    if name == "count":
        return int(m.holds(x, a[0]))
    if name in ("copy", "clone"):
        return Bag(x)
    if name in ("union", "intersection", "difference", "issubset", "issuperset", "isdisjoint", "symmetric_difference"):
        if name in ("issubset", "issuperset", "isdisjoint"):
            other = {hashable(v) for v in m.iterate(a[0])}
            return set(x) <= other if name == "issubset" else set(x) >= other if name == "issuperset" else not set(x) & other
        return arithmetic(m, {"union": "|", "intersection": "&", "difference": "-", "symmetric_difference": "^"}[name], x, Bag.of(m.iterate(a[0])), line)
    if name in ("addAll", "update", "retainAll", "removeAll", "containsAll", "extend"):
        other = Bag.of(m.iterate(a[0]))
        before = len(x)
        if name == "containsAll":
            return all(k in x for k in other)
        if name in ("addAll", "update", "extend"):
            x.update(other)
        else:
            for k in [k for k in x if (k in other) != (name == "retainAll")]:
                del x[k]
        return None if m.python else len(x) != before
    if name in ("find", "end", "begin") and m.language == "cpp":
        keys = m.iterate(x)
        return _at(keys, len(keys) if name == "end" else 0 if name == "begin" else next((i for i, k in enumerate(keys) if m.equal(k, a[0])), len(keys)))
    if name in ("values", "keys", "to_a"):
        return m.iterate(x)
    if name == "pop" and m.python:
        if not x:
            raise m.crash("KeyError", line)
        return UNKNOWN
    if name in ("first", "last") and m.language == "java":
        return m.iterate(x)[0 if name == "first" else -1]
    return _list_method(m, list(m.iterate(x)), name, a, n, line) if name in ("stream", "forEach", "iter", "into_iter", "map", "filter", "sorted", "toArray", "iterator", "each", "for_each", "any", "all", "cloned", "sum", "max", "min") else UNKNOWN


def _map_method(m, x: dict, name: str, a: list, n: dict, line: int) -> Any:
    key = hashable(a[0]) if a else None
    if a and isinstance(a[0], Opaque) and name in ("get", "containsKey", "contains_key", "getOrDefault", "has"):
        plain = a[0].pick()
        m.assumed.add(a[0].key)
        key = plain if plain in x else key
    if name == "get":
        if key in x:
            return x[key]
        return a[1] if len(a) > 1 else None
    if name in ("getOrDefault", "fetch"):
        return x[key] if key in x else a[1]
    if name in ("put", "set", "insert", "Add", "store"):
        old = x.get(key)
        x[key] = a[1]
        return old
    if name in ("containsKey", "contains_key", "has", "key?", "has_key?", "include?", "ContainsKey", "hasOwnProperty", "count", "contains") and a:
        return int(key in x) if name == "count" else key in x
    if name in ("containsValue", "value?"):
        return any(m.equal(v, a[0]) for v in x.values())
    keys = sorted(x, key=order_key(m)) if isinstance(x, Map) and x.ordered else list(x)
    if name in ("keySet", "keys", "Keys", "into_keys"):
        return keys
    if name in ("values", "Values", "values_mut", "into_values"):
        return [x[k] for k in keys]
    if name in ("entrySet", "items", "entries", "iter", "into_iter", "to_a", "iter_mut"):
        return [(k, x[k]) for k in keys]
    if name in ("remove", "delete", "pop", "erase", "Remove"):
        if key not in x:
            if name == "pop" and m.python and len(a) < 2:
                raise m.crash("KeyError", line)
            return a[1] if len(a) > 1 else None
        return x.pop(key)
    if name in ("size", "len", "length", "count"):
        return len(x)
    if name in ("isEmpty", "is_empty", "empty", "empty?"):
        return not x
    if name == "clear":
        return x.clear()
    if name in ("copy", "clone", "dup"):
        out = Map(x)
        out.has_zero, out.zero, out.ordered = getattr(x, "has_zero", False), getattr(x, "zero", None), getattr(x, "ordered", False)
        return out
    if name in ("setdefault", "putIfAbsent"):
        if key in x:
            return x[key]
        x[key] = a[1] if len(a) > 1 else None
        return x[key] if name == "setdefault" else None
    if name in ("update", "putAll", "merge!", "extend") and len(a) <= 1:
        if a and isinstance(a[0], Opaque):
            return UNKNOWN
        for k, v in (a[0].items() if isinstance(a[0], dict) else m.iterate(a[0])) if a else ():
            x[hashable(k)] = v
        x.update(n)
        return None
    if name == "merge" and len(a) == 3:
        x[key] = m.invoke(a[2], [x[key], a[1]]) if key in x else a[1]
        return x[key]
    if name == "merge":
        return Map({**x, **a[0]})
    if name in ("computeIfAbsent", "getOrPut"):
        if key not in x:
            x[key] = m.invoke(a[1], [a[0]] if name == "computeIfAbsent" else [])
        return x[key]
    if name in ("forEach", "each", "each_pair", "for_each"):
        for k in keys:
            m.invoke(a[0], [k, x[k]] if m.language in ("java", "ruby") else [(k, x[k])])
        return None
    if name == "entry" and m.language == "rust":
        return Struct("#entry", {"of": x, "key": key})
    if name == "most_common":
        out = sorted(x.items(), key=lambda p: -p[1])
        return out[: a[0]] if a and a[0] is not None else out
    if name in ("find", "end", "begin") and m.language == "cpp":
        pairs = [Struct("pair", {"first": k, "second": x[k]}) for k in keys]
        return _at(pairs, len(pairs) if name == "end" else 0 if name == "begin" else next((i for i, k in enumerate(keys) if k == key), len(pairs)))
    if name in ("firstKey", "lastKey"):
        return keys[0 if name == "firstKey" else -1]
    if name == "get_mut":
        return x.get(key)
    return _list_method(m, [(k, x[k]) for k in keys], name, a, n, line) if name in ("map", "filter", "any", "all", "sort_by", "max_by", "min_by", "select", "find", "sum", "sorted") else UNKNOWN


def _pick(m, a: list, item: Any, i: int, whole: Any = None) -> Any:
    """Call a function that gets one item, and in JavaScript its place too."""
    f = a[0]
    if m.script and isinstance(f, Closure):
        return m.invoke(f, [item, i, whole][: max(1, len(f.params))])
    if m.script and isinstance(f, Native):
        return m.invoke(f, [item, i] if f.name in ("parseInt",) else [item])
    return m.invoke(f, [item])


def _list_method(m, x: Any, name: str, a: list, n: dict, line: int) -> Any:
    first = a[0] if a else None
    language = m.language
    lazy = isinstance(x, tuple)
    if name in ("append", "push", "push_back", "add", "Add", "addLast", "offer", "enqueue", "Push", "Enqueue", "emplace_back") and not lazy:
        if len(a) == 2 and name == "add":
            if not 0 <= a[0] <= len(x):
                raise m.crash("IndexOutOfBounds", line)
            x.insert(a[0], a[1])
            return None
        x.extend(a if m.script or language == "ruby" else a[:1])
        return len(x) if m.script else True if language == "java" else x if language == "ruby" else None
    if name in ("size", "len", "length", "count") and not a:
        return len(x)
    if name in ("isEmpty", "is_empty", "empty", "empty?"):
        return not x
    if name in ("isNotEmpty", "any?") and not a:
        return bool(x)
    if name in ("get", "at", "elementAt", "nth", "charAt", "getOrNull", "getOrElse") and a:
        if isinstance(first, range):
            return x[first.start : first.stop] if first.stop <= len(x) else None
        i = m.whole_number(first, line)
        if name == "at" and m.script and i < 0:
            i += len(x)
        if 0 <= i < len(x):
            return x[i]
        if m.script or language in ("rust", "ruby") or name == "getOrNull":
            return None
        raise m.crash("IndexOutOfBounds", line)
    if name == "set" and len(a) == 2:
        if not 0 <= a[0] < len(x):
            raise m.crash("IndexOutOfBounds", line)
        old, x[a[0]] = x[a[0]], a[1]
        return old
    if name in ("pop", "pop_back", "removeLast", "Pop", "remove_last"):
        if name == "pop" and a and (m.python or language == "ruby"):
            i = m.whole_number(first, line)
            if not -len(x) <= i < len(x):
                raise m.crash("IndexError", line)
            return x.pop(i)
        if not x:
            if m.script or language in ("rust", "ruby", "php"):
                return None
            raise m.crash("IndexError" if m.python else "IndexOutOfBounds", line)
        out = x.pop()
        return out if language != "cpp" else None
    if name in ("shift", "popleft", "poll", "removeFirst", "dequeue", "pop_front", "Dequeue", "pollFirst"):
        if not x:
            if m.script or name in ("poll", "pollFirst") or language in ("rust", "ruby"):
                return None
            raise m.crash("IndexError" if m.python else "IndexOutOfBounds", line)
        return x.pop(0)
    if name in ("unshift", "appendleft", "addFirst", "push_front", "prepend", "offerFirst"):
        x[:0] = a
        return len(x)
    if name == "insert":
        if m.python:
            x.insert(m.whole_number(first), a[1])
        elif isinstance(first, Struct) and len(a) == 2:
            x.insert(first.fields["i"], a[1])
        elif isinstance(first, Struct) and len(a) == 3:
            whole, i, j = _span(a[1:])
            x[first.fields["i"] : first.fields["i"]] = m.iterate(whole)[i:j]
        elif isinstance(first, int):
            if first > len(x):
                raise m.crash("IndexOutOfBounds", line)
            x.insert(first, a[1])
        else:
            return UNKNOWN
        return None
    if name in ("remove", "removeAt", "RemoveAt", "delete_at", "swap_remove"):
        if m.python:
            i = next((i for i, v in enumerate(x) if m.equal(v, first)), None)
            if i is None:
                raise m.crash("ValueError#builtin", line)
            del x[i]
            return None
        if isinstance(first, int) and not isinstance(first, Char) and name != "swap_remove":
            if not 0 <= first < len(x):
                raise m.crash("IndexOutOfBounds", line)
            return x.pop(first)
        i = next((i for i, v in enumerate(x) if m.equal(v, first)), None)
        return False if i is None else bool([x.pop(i)])
    if name == "erase" and isinstance(first, Struct):
        i, j = first.fields["i"], a[1].fields["i"] if len(a) > 1 else first.fields["i"] + 1
        del x[i:j]
        return _at(x, i)
    if name in ("extend", "addAll", "extend_from_slice", "AddRange", "append_all", "extendleft"):
        if len(a) == 2:
            x[a[0] : a[0]] = m.iterate(a[1])
        else:
            more = m.iterate(first, line)
            _room(x, more)
            x.extend(more)
        return None if name != "addAll" else bool(first)
    if name in ("clear", "Clear"):
        return x.clear()
    if name in ("resize", "truncate"):
        size = m.whole_number(first)
        if size > 100_000:
            return UNKNOWN
        x[:] = x[:size] + [copy.deepcopy(a[1]) if len(a) > 1 else 0 for _ in range(size - len(x))]
        return None
    if name in ("sort", "sort_unstable", "Sort", "sortBy", "sort_by", "sort_by_key", "sort_unstable_by", "sort!", "sortWith", "sort_by!", "sortDescending"):
        items = _tolerant(m, list(x))
        by = n.get("key") or first
        if m.script and by is None:
            out = sorted(items, key=m.text)
        else:
            out = sorted(items, key=_by(m, by) if by is not None else order_key(m), reverse=m.truth(n.get("reverse", False)) or name.endswith("Descending"))
        if language == "ruby" and not name.endswith("!"):
            return out
        x[:] = out
        return x if m.script or language == "ruby" else None
    if name in ("sorted", "toSorted", "sortedBy", "sortedWith", "sortedDescending", "sortedByDescending", "OrderBy", "OrderByDescending"):
        return sorted(_tolerant(m, list(x)), key=_by(m, first) if first is not None else order_key(m), reverse="escending" in name)
    if name in ("reverse", "reversed", "rev", "toReversed", "Reverse", "asReversed", "reverse!"):
        if name in ("reverse", "Reverse", "reverse!") and language not in ("ruby",) and not lazy:
            x.reverse()
            return x if m.script else None
        return list(x)[::-1]
    if name in ("indexOf", "index", "IndexOf", "position", "find_index", "findIndex", "indexOfFirst", "lastIndexOf", "find_last_index"):
        order = range(len(x) - 1, -1, -1) if name == "lastIndexOf" else range(len(x))
        i = next((i for i in order if (m.truth(_pick(m, a, x[i], i)) if isinstance(first, (Closure, Native)) else m.equal(x[i], first))), None)
        if i is None:
            if m.python:
                raise m.crash("ValueError#builtin", line)
            return None if language in ("rust", "ruby") else -1
        return i
    if name in ("contains", "includes", "include?", "Contains"):
        return m.holds(list(x), first)
    if name == "containsAll":
        return all(m.holds(list(x), v) for v in m.iterate(first))
    if name in ("join", "joinToString", "concat") and not (name == "concat" and m.script):
        gap = m.text(first) if a else {"javascript": ",", "typescript": ",", "tsx": ",", "kotlin": ", "}.get(language, "")
        return gap.join("" if v is None and m.script else m.text(v) for v in x) if all(not isinstance(v, list) or m.script for v in x) else [w for v in x for w in v] if language == "rust" else UNKNOWN
    if name == "concat":
        return [*x, *(w for v in a for w in (v if isinstance(v, list) else [v]))]
    if name == "slice" and m.script:
        return x[slice(*(None if v is None else m.whole_number(v) for v in (a + [None, None])[:2]))]
    if name in ("subList", "GetRange", "slice"):
        i, j = (first.start, first.stop) if isinstance(first, range) else (a[0], a[1])
        if not 0 <= i <= j <= len(x):
            raise m.crash("IndexOutOfBounds", line)
        return list(x[i:j])
    if name == "splice":
        i = m.whole_number(first)
        i = max(0, len(x) + i) if i < 0 else min(i, len(x))
        count = m.whole_number(a[1]) if len(a) > 1 else len(x)
        out = x[i : i + count]
        x[i : i + count] = a[2:]
        return out
    if name in ("map", "collect", "mapToInt", "mapToObj", "mapToDouble", "mapToLong", "Select", "map!", "collect_vec") and a and not (name == "collect" and language in ("java", "rust")):
        return [_pick(m, a, v, i, x) for i, v in enumerate(x)]
    if name in ("mapIndexed", "each_with_index", "forEachIndexed"):
        flip = language == "ruby"
        out = [m.invoke(first, [v, i] if flip else [i, v]) for i, v in enumerate(x)] if a else [(v, i) for i, v in enumerate(x)]
        return out if name == "mapIndexed" or not a else None
    if name in ("filter", "select", "Where", "filterNot", "reject", "retain", "select!", "removeIf"):
        kept = [v for i, v in enumerate(x) if m.truth(_pick(m, a, v, i, x)) != (name in ("filterNot", "reject", "removeIf"))]
        if name in ("retain", "removeIf"):
            changed = len(kept) != len(x)
            x[:] = kept
            return changed if name == "removeIf" else None
        return kept
    if name in ("filter_map", "mapNotNull"):
        return [w for v in x if (w := m.invoke(first, [v])) is not None]
    if name in ("forEach", "each", "for_each", "ForEach", "onEach"):
        i = 0
        while i < len(x):
            _pick(m, a, x[i], i, x)
            i += 1
        return x if language == "ruby" else None
    if name in ("reduce", "fold", "inject", "Aggregate", "foldLeft", "reduceRight"):
        items = list(x)
        flip = isinstance(first, (Closure, Native))
        f, start = (a[0], a[1:2]) if flip else (a[1], a[:1]) if len(a) > 1 else (a[0], [])
        if language == "java" and len(a) == 1:
            start = []
        if not start:
            if not items:
                if m.script:
                    raise m.crash("TypeError", line)
                return None
            start = [items.pop(0)]
        out = start[0]
        for v in items:
            out = m.invoke(f, [out, v])
        return out
    if name in ("some", "any", "anyMatch", "any?", "Any", "every", "all", "allMatch", "all?", "All", "noneMatch", "none", "none?"):
        every = name in ("every", "all", "allMatch", "all?", "All")
        none = name in ("noneMatch", "none", "none?")
        tests = (m.truth(_pick(m, a, v, i) if a else v) for i, v in enumerate(x))
        return all(tests) if every else not any(tests) if none else any(tests)
    if name in ("find", "detect", "first", "firstOrNull", "FirstOrDefault", "findFirst", "find_map", "last", "lastOrNull", "First", "Last", "findLast", "peek", "peekFirst", "getFirst", "getLast", "front", "back", "element", "top", "next", "Peek", "peekLast", "findAny", "next_back"):
        order = list(x)[::-1] if name in ("last", "lastOrNull", "Last", "findLast", "getLast", "back", "top", "peekLast", "next_back") else list(x)
        if a and isinstance(first, (Closure, Native)):
            if name == "find_map":
                return next((w for v in order if (w := m.invoke(first, [v])) is not None), None)
            return next((v for i, v in enumerate(order) if m.truth(_pick(m, a, v, i))), None)
        if a and isinstance(first, int) and language == "ruby":
            return list(x)[:first] if name == "first" else list(x)[-first:]
        if order:
            if name in ("next", "next_back") and isinstance(x, list):
                return x.pop(0 if name == "next" else -1)
            return order[0]
        if language in ("rust", "ruby", *SCRIPT) or name in ("peek", "peekFirst", "peekLast", "firstOrNull", "lastOrNull", "findFirst", "FirstOrDefault", "findAny"):
            return None
        raise m.crash("NoSuchElement" if language != "cpp" else "IndexOutOfBounds", line)
    if name in ("sum", "Sum"):
        return _sum(m, [[m.invoke(first, [v]) for v in x] if isinstance(first, (Closure, Native)) else x], {}, line)
    if name == "product":
        out = 1
        for v in x:
            out = m.operate("*", out, v, line)
        return out
    if name in ("max", "min", "maxOrNull", "minOrNull", "Max", "Min", "max_by_key", "min_by_key", "max_by", "min_by", "maxBy", "minBy", "maxByOrNull", "minByOrNull"):
        if not x:
            return None if language in ("rust", "ruby", "java") or name.endswith("Null") else UNKNOWN
        items, sign = _tolerant(m, list(x)), 1 if name.lower().startswith("max") else -1
        key = _by(m, first) if first is not None else order_key(m)
        best = items[0]
        for v in items[1:]:
            if sign > 0 and (key(v) > key(best) or language == "rust" and not key(v) < key(best)) or sign < 0 and key(v) < key(best):
                best = v
        return best
    if name in ("average", "Average"):
        return _sum(m, [x], {}, line) / len(x) if x else None
    if name in ("flat", "flatten", "flatMap", "flat_map"):
        items = [_pick(m, a, v, i) for i, v in enumerate(x)] if name.lower().startswith("flat") and isinstance(first, (Closure, Native)) else x
        out = [w for v in items for w in (m.iterate(v) if isinstance(v, (list, tuple, Bag)) or language == "rust" and v is not None else [v] if v is not None or m.script else [])]
        return out if not (language == "ruby" and any(isinstance(v, list) for v in out)) else _list_method(m, out, "flatten", [], {}, line)
    if name in ("enumerate", "withIndex"):
        return list(enumerate(x))
    if name in ("zip",):
        return [tuple(v) for v in zip(x, m.iterate(first))]
    if name in ("take", "limit", "Take", "drop", "skip", "Skip", "takeLast", "dropLast"):
        i = m.whole_number(first)
        return list(x[:i] if name in ("take", "limit", "Take") else x[i:] if name in ("drop", "skip", "Skip") else x[max(0, len(x) - i) :] if name == "takeLast" else x[: max(0, len(x) - i)])
    if name in ("take_while", "takeWhile", "skip_while", "dropWhile"):
        i = next((i for i, v in enumerate(x) if not m.truth(m.invoke(first, [v]))), len(x))
        return list(x[:i] if name.startswith("take") else x[i:])
    if name == "step_by":
        return list(x)[:: a[0]]
    if name in ("chunks", "chunked", "each_slice", "windows", "windowed", "each_cons"):
        size = a[0]
        return [list(x[i : i + size]) for i in range(0, len(x), size)] if name in ("chunks", "chunked", "each_slice") else [list(x[i : i + size]) for i in range(len(x) - size + 1)]
    if name in ("distinct", "uniq", "dedup", "Distinct", "toSet", "to_set"):
        if name == "dedup":
            x[:] = [v for i, v in enumerate(x) if not i or not m.equal(v, x[i - 1])]
            return None
        out = Bag.of(x)
        return out if name.endswith(("Set", "set")) else list(out.values())
    if name in ("count", "Count"):
        return sum(m.truth(m.invoke(first, [v])) if isinstance(first, (Closure, Native)) else m.equal(v, first) for v in x)
    if name in ("fill",):
        x[:] = [a[0]] * len(x)
        return x
    if name == "swap" and len(a) == 2:
        if not (0 <= a[0] < len(x) and 0 <= a[1] < len(x)):
            raise m.crash("IndexOutOfBounds", line)
        x[a[0]], x[a[1]] = x[a[1]], x[a[0]]
        return None
    if name == "collect" and language == "java":
        return m.invoke(first, [list(x)])
    if name == "collect":
        return list(x)
    if name in ("begin", "end", "cbegin", "cend", "rbegin", "rend") and language == "cpp":
        return _at(x[::-1] if name[0] == "r" else x, 0 if name.endswith("begin") else len(x))
    if name in ("isPresent",):
        return True
    if name == "as_slice" or name in ("iter", "into_iter", "iter_mut", "clone", "to_vec", "copied", "cloned", "stream", "copy", "toList", "to_a", "toArray", "ToList", "ToArray", "toMutableList", "boxed", "toIntArray", "dup", "as_mut", "to_owned", "chars", "asSequence", "into_bytes", "borrow", "by_ref", "entries", "peekable", "iterator", "values", "bytes", "drain", "parallelStream", "lines", "keys"):
        if name == "entries":
            return [[i, v] for i, v in enumerate(x)]
        if name == "keys":
            return list(range(len(x)))
        return list(x) if name not in ("as_mut", "iter_mut", "by_ref", "as_slice") else x
    if name in ("equals", "eq"):
        return m.equal(x, first)
    if name == "to_string" and all(isinstance(v, (Char, str)) for v in x):
        return "".join(m.text(v) for v in x)
    if name in ("toString", "to_s"):
        return m.text(list(x))
    if name in ("getKey", "getValue") and lazy:
        return x[0 if name == "getKey" else 1]
    if name in ("is_sorted",):
        return all(not m.compare(">", p, q, line) for p, q in zip(x, x[1:]))
    if name in ("partition",):
        yes = [v for v in x if m.truth(m.invoke(first, [v]))]
        return (yes, [v for v in x if not any(v is w for w in yes)])
    if name in ("getAsInt", "get", "getAsDouble", "orElseThrow"):
        return x
    if name in ("compact",):
        return [v for v in x if v is not None]
    return UNKNOWN
