"""What the machine cannot see. When one of these is different, two versions are never called the same.

The translation into one small language drops things on purpose: `await`, locks, what `with` does at its end, number sizes,
decorators. That is fine for finding differences. It is not fine for saying that there are none, so whoever wants to say that
has to pass here first.
"""

import re
from collections import Counter
from typing import Any, List, Optional

from app.proof.ir import Function, Module, walk

SCRIPT = ("javascript", "typescript", "tsx")
SIZED = ("java", "go", "rust", "c", "cpp", "csharp", "kotlin", "swift", "scala")  # numbers have a size, and overflow
_KEYWORDS = ("python", "ruby", "kotlin", "swift", "csharp", "scala", "php")  # arguments can be given by name
_WORDS = {
    "await": "waits", "async": "is asynchronous", "yield": "gives its results one by one", "defer": "does something at its end", "synchronized": "holds a lock", "finally": "always does something at its end", "volatile": "", "unsafe": "", "atomic": "",
    "getattr": "copes with a missing attribute", "hasattr": "copes with a missing attribute", "global": "", "nonlocal": "",
}  # fmt: skip
_SIZES = re.compile(r"\b(u?int(?:8|16|32|64)?(?:_t)?|u?long|u?short|s?byte|float(?:32|64)?|double|decimal|half|[iuf](?:8|16|32|64|128|size)|Int(?:eger)?|Long|Short|Byte|Float|Double|BigInteger|BigDecimal|size_t|unsigned)\b")
_REAL = re.compile(r"\b(float\d*|double|f32|f64|number|Float|Double|decimal|Decimal)\b")
_PURE = re.compile(r"\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`")
_SAYS = {"print", "println", "printf", "console", "logger", "logging", "log", "puts", "echo", "Log", "LOG", "_logger", "_log", "slog", "debug", "info", "warn", "warning"}
_CHANGES = {"append", "add", "update", "pop", "clear", "extend", "insert", "remove", "setdefault", "discard", "push", "set", "delete", "put", "splice", "shift", "unshift", "sort", "popitem"}


def _code(f: Function) -> str:
    """The code without its texts and comments."""
    text = _PURE.sub('""', f"{f.marks}\n{f.text}")
    return re.sub(r"#[^\n]*" if f.language in ("python", "ruby") else r"//[^\n]*|/\*[\s\S]*?\*/", "", text)


def _decorators(f: Function) -> List[str]:
    return sorted(re.sub(r"\s+", " ", d) for d in re.findall(r"@[\w.]+(?:\((?:[^()]|\([^()]*\))*\))?|#\[[^\]]*\]", f.marks) if d not in ("@Override", "@override"))


def _bare(ir: Any) -> Any:
    if isinstance(ir, tuple) and ir and isinstance(ir[0], str) and len(ir) > 1 and type(ir[1]) is int:
        return (ir[0], *(_bare(x) for x in ir[2:]))
    return tuple(_bare(x) for x in ir) if isinstance(ir, tuple) else ir


def _bag(items) -> Counter:
    return Counter(repr(_bare(x)) for x in items)


def _root(x: Any) -> Optional[str]:
    while isinstance(x, tuple) and x and x[0] in ("attr", "index"):
        x = x[2]
    return x[2] if isinstance(x, tuple) and x and x[0] == "var" else None


def _keeps(f: Function, module: Module) -> Counter:
    """What it writes into values that live outside of it."""
    fixed, out = set(module.constants), []
    for x in walk(f.body):
        if x[0] in ("assign", "aug") and isinstance(x[2 if x[0] == "assign" else 3], tuple):
            target = next((p for p in x[2:] if isinstance(p, tuple) and p and p[0] in ("attr", "index")), None)
            if target and _root(target) in fixed:
                out.append(x)
        elif x[0] == "call" and x[2][0] == "attr" and x[2][3] in _CHANGES and _root(x[2]) in fixed:
            out.append(x)
    return _bag(out)


def _says(f: Function) -> Counter:
    return _bag(x for x in walk(f.body) if x[0] == "call" and (_root(x[2]) or "") in _SAYS)


def _pairs(old: Module, new: Module, a: Function, b: Function) -> List[tuple]:
    """This function and every changed one that it leads to in the same file."""
    out, seen, todo = [(a, b)], {b.title}, [b]
    while todo and len(seen) < 80:
        f = todo.pop()
        names = {x[2] if x[0] == "var" else x[3] for x in walk(f.body) if x[0] in ("var", "attr") and isinstance(x[2] if x[0] == "var" else x[3], str)}
        for key, g in new.functions.items():
            if g.name in names and g.title not in seen and (not g.owner or g.owner == b.owner):
                seen.add(g.title)
                todo.append(g)
                before = old.functions.get(key)
                if before is not None and (before.text != g.text or before.marks != g.marks):
                    out.append((before, g))
    return out


def blind(old: Module, new: Module, a: Function, b: Function) -> str:
    """Why nobody may say that `a` and `b` do the same, or nothing. In words that follow the name of a function."""
    for one, two in _pairs(old, new, a, b):
        why = _blind(old, new, one, two)
        if why:
            return why if two is b else f"`{two.name}`, which it calls, {why}"
    return ""


def _kind(text: str) -> str:
    """`Optional[List[int]]` and `list[int] | None` are the same type."""
    text = re.sub(r"\s|typing\.|[\"']", "", text)
    text = re.sub(r"\bOptional\[(.*)\]$", r"\1|None", re.sub(r"\bUnion\[(.*)\]$", lambda m: m[1].replace(",", "|"), text))
    return re.sub(r"\b(List|Dict|Tuple|Set|Type|FrozenSet)\b", lambda m: m[0].lower(), text)


def _blind(old: Module, new: Module, a: Function, b: Function) -> str:
    if a.text == b.text and a.marks == b.marks:
        return ""
    if _decorators(a) != _decorators(b):
        gone, come = [d for d in _decorators(a) if d not in _decorators(b)], [d for d in _decorators(b) if d not in _decorators(a)]
        return " and ".join(p for p in (f"lost {', '.join(gone)[:80]}" if gone else "", f"got {', '.join(come)[:80]}" if come else "") if p) + ", and what that does cannot be computed"
    for p, q in zip(a.params, b.params):
        if a.language in _KEYWORDS and p.name != q.name and not p.name.startswith("_") and p.name not in ("self", "this"):
            return f"calls its argument `{q.name}` now, not `{p.name}`: a call that gives it by name fails"
        if _bare(p.default) != _bare(q.default):
            return f"has another default for `{q.name}`"
        if _kind(p.type) != _kind(q.type) and (p.type and q.type or a.language in SIZED):
            return f"takes another type for `{q.name}`"
    if a.language in SIZED and re.sub(r"\s", "", a.returns) != re.sub(r"\s", "", b.returns):
        return "gives back another type"
    one, two = _code(a), _code(b)
    count = lambda pattern, text: len(re.findall(pattern, text))  # noqa: E731
    for word, does in _WORDS.items():
        was, now = count(rf"\b{word}\b", one), count(rf"\b{word}\b", two)
        if was != now:
            return f"uses `{word}` {'less' if now < was else 'more'} than before" + (f" (that is how it {does})" if does else "") + ", and what that changes cannot be computed"
    scoped = {"python": r"\bwith\b", "csharp": r"\b(?:using|lock)\b", "java": r"\btry\s*\("}.get(a.language)
    if scoped and count(scoped, one) != count(scoped, two):
        return "opens or locks something for part of its work differently, and what happens at the end of that cannot be computed"
    if a.language == "go" and count(r"(?<![\w.])go\s+[\w(]", one) != count(r"(?<![\w.])go\s+[\w(]", two):
        return "starts work in the background differently"
    handlers = lambda f: Counter(n for x in walk(f.body) if x[0] == "tryexcept" for names, _, _ in x[3] for n in (names or ("everything",)))  # noqa: E731
    if handlers(a) != handlers(b):
        return "catches other errors than before"
    if a.language in SCRIPT:
        for sign, what in ((r"[=!]==(?!=)", "`===`"), (r"(?<![=!<>])[=!]=(?!=)", "`==`"), (r"\?\.", "`?.`")):
            if count(sign, one) != count(sign, two):
                return f"uses {what} differently, which matters for null and mixed types"
    if a.language in ("java", "kotlin") and count(r"\bequals\s*\(", one) != count(r"\bequals\s*\(", two):
        return "compares with `equals` in one version and by identity in the other"
    if a.language == "python" and count(r"\bis\b", one) != count(r"\bis\b", two):
        return "uses `is` differently"
    if a.language in SIZED and Counter(_SIZES.findall(one)) != Counter(_SIZES.findall(two)):
        return "uses other sizes of numbers, and those decide where they overflow or get cut"
    lazy = lambda f: sum(x[0] == "comp" and x[2] not in ("list", "dict", "set") for x in walk(f.body))  # noqa: E731
    if a.language == "python" and lazy(a) != lazy(b):
        return "makes its items one by one in another way"
    if _keeps(a, old) != _keeps(b, new):
        return "keeps something outside of itself differently, for the next call"
    if _says(a) != _says(b):
        return "prints or logs something else. The rest did the same on every input tried"
    return ""


def rounds(a: Function, b: Function) -> bool:
    """Whether the change rearranges arithmetic that a proof over exact numbers would get wrong: decimals are rounded, and
    numbers with a size overflow."""
    def of(f: Function, signs: tuple) -> list:
        return [x for x in walk(f.body) if x[0] == "bin" and x[2] in signs]

    turned = lambda f: of(f, ("<", ">", "<=", ">=", "==", "!=")) + [x for x in walk(f.body) if x[0] == "un" and x[2] in ("not", "!")]  # noqa: E731
    sums = lambda f: of(f, ("+", "-", "*", "/", "//", "%", "<<", "**"))  # noqa: E731
    decimals = any(_REAL.search(p.type) for f in (a, b) for p in f.params) or any(x[0] == "const" and type(x[2]) is float or x[0] == "bin" and x[2] == "/" for f in (a, b) for x in walk(f.body))
    anything = b.language in SCRIPT and any(not p.type for p in b.params)  # undefined is neither smaller nor bigger
    if (decimals or anything) and _bag(turned(a)) != _bag(turned(b)):  # a value that is not a number is neither smaller nor bigger nor equal
        return True
    if _bag(sums(a)) == _bag(sums(b)):
        return False
    if a.language in SIZED or decimals:
        return True
    untyped = {p.name for p in b.params if not p.type}  # nobody says that these are whole numbers
    return any(_root(side) in untyped for f in (a, b) for x in sums(f) for side in x[3:5])


# ---- what is not in any function ---------------------------------------------------------------------------------------


def outside(before: str, after: str, old: Optional[Module], new: Module) -> List[dict]:
    """[{line, text, was}] for changed lines that belong to no function: settings of a class, what it extends, imports."""

    def rest(text: str, module: Optional[Module]) -> List[tuple]:
        inside: set = set()
        for f in module.functions.values() if module else ():
            inside.update(range(f.line, f.end + 1))
        lines = []
        for n, line in enumerate(text.split("\n"), 1):
            plain = line.strip()
            if n not in inside and plain and not plain.startswith(("#", "//", "/*", "*", "@", '"""', "'''")) and re.search(r"\w", plain):
                lines.append((n, re.sub(r"\s+", " ", plain).rstrip(",;")))
        return lines

    was, now = rest(before, old), rest(after, new)
    left = Counter(t for _, t in was)
    left.subtract(Counter(t for _, t in now))
    out = [{"line": n, "text": t[:200], "was": False} for n, t in now if left[t] < 0]
    out += [{"line": n, "text": t[:200], "was": True} for n, t in was if left[t] > 0]
    return out[:40]
