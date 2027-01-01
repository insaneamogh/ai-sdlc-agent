"""Checks a change without a model: what behaves differently now, who still calls it the old way, and what cannot be told."""

import ast
import re
import symtable
import time
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from app.proof import behaviour, prove, sight
from app.proof.behaviour import Verdict
from app.proof.ir import Function, Module, lower, walk
from app.proof.values import Shared, World

SECONDS = 60  # for a whole change
MOST = 400  # functions looked at in one change
BLOCKING = {"crash", "endless"}
DIFFERENT = {"crash", "endless", "answer", "effect", "asks"}


class Caller(NamedTuple):
    file: str
    line: int
    name: str  # the changed function
    given: int
    takes: str
    text: str


def settle(old_module: Module, new_module: Module, old: Function, new: Function, seconds: float = behaviour.SECONDS) -> Verdict:
    """First tries many inputs, then lets the solver look at all of them at once. What the solver finds is computed again."""
    shared = Shared()
    found = behaviour.compare(old_module, new_module, old, new, seconds=seconds, shared=shared)
    if found.kind not in ("same", "unclear") or found.why in ("not changed", "it takes different things now"):
        return found
    try:
        proof = prove.prove(old_module, new_module, old, new, shared, seconds)
    except RecursionError:
        return found
    if proof.same:
        return found._replace(kind="same", level="proven", why="for every input")
    if proof.found:
        tried, fixed = proof.found
        shared.fixed.update(fixed)
        world = World(1, shared)
        for a in tried.args:
            if isinstance(a, prove._Later):
                a.world = world
        again = behaviour.compare(old_module, new_module, old, new, seconds=1, extra=(tried,), shared=shared, only_extra=True)
        # A list that was left unknown is less real than the many lists that were tried.
        vague = any(isinstance(a, prove._Later) and re.search(r"[\[<]|\b(list|dict|tuple|set)\b", p.type) for a, p in zip(tried.args, old.params))
        if again.kind not in ("same", "unclear") and not (vague and found.kind == "same" and found.tried > 60):
            return again._replace(tried=found.tried + 1, reached=found.reached)
    return found


def _honest(old: Module, new: Module, a: Function, b: Function, found: Verdict) -> Verdict:
    """Nothing is called the same while a part of the change is out of sight."""
    if found.kind != "same" or found.why == "not changed":
        return found
    why = sight.blind(old, new, a, b)
    if not why and found.level != "proven" and sight.rounds(a, b):
        why = "calculates in another order. It gave the same on every input tried, but rounding or overflow may differ"
    return found._replace(kind="unclear", level="none", why=f"it {why}" if not why.startswith("`") else why) if why else found


def _one(old: Module, new: Module, a: Optional[Function], b: Function, seconds: float) -> Verdict:
    if a is None and b.name.startswith("_") and not b.name.endswith("__"):
        return Verdict("new", "none", 0)  # its only callers are next to it and know what it takes
    if a is None:
        return behaviour.try_alone(new, b, min(1.0, seconds)) or Verdict("new", "none", 0)
    found = _honest(old, new, a, b, settle(old, new, a, b, seconds))
    if found.why == "it takes different things now":
        alone = behaviour.try_alone(new, b, min(1.0, seconds))
        return alone._replace(before="took other arguments") if alone else found
    return found


def _row(path: str, f: Function, v: Verdict, status: str) -> dict:
    lines = {x[1] for x in walk(f.body)}
    if "a piece of the page" in v.before and "a piece of the page" in v.after:
        v = v._replace(kind="page", before="", after="")  # drawing is for eyes, not for a comparison of texts
    # A dictionary that was made up may lack a key which every real one has. That is a question for the user, not a proof.
    guessed = "missing key" in v.after and re.search(r"= \{", v.given)
    if guessed and v.level == "proven":
        v = v._replace(level="likely")
    return {
        "file": path, "name": f.title, "line": f.line, "end": f.end, "language": f.language, "status": status, "kind": v.kind, "level": v.level, "tried": v.tried, "given": v.given, "before": v.before, "after": v.after,
        "assumed": [a.replace("#0.", "").replace("#0", "its argument") for a in v.assumed], "at": v.line or f.line, "why": v.why, "blocks": status == "changed" and v.kind in BLOCKING and v.before.startswith(("gives", "does", "leaves")) and not guessed and (v.level == "proven" or v.why == "check gone" and len(v.assumed) <= 3), "lines": len(lines), "reached": len(lines & set(v.reached)),
    }  # fmt: skip


def check(before: Dict[str, str], after: Dict[str, str], everything: Optional[Callable[[], Iterable[Tuple[str, str]]]] = None, seconds: float = SECONDS, skip: Callable[[str], bool] = lambda p: False) -> dict:
    """`before` and `after`: the changed files. `everything` gives (path, text) of the whole project, to look for callers."""
    began, rows, calls = time.monotonic(), [], []
    work, signatures, cut, beside, homes = [], [], 0, [], {}
    for path in sorted(before.keys() | after.keys()):
        if skip(path) or before.get(path) == after.get(path):
            continue
        if path not in after:
            if old := _lower(path, before[path]):
                signatures += [(path, f, None) for f in old.functions.values()]
            continue
        new = _lower(path, after[path])
        if not new:
            continue
        old = _lower(path, before[path]) if path in before else None
        if old is not None:
            beside += [{"file": path, **x} for x in sight.outside(before[path], after[path], old, new)]
        if old is None:
            work += [(path, Module(path, new.language), new, None, f) for f in new.functions.values()]
            continue
        for a, b in behaviour.changed(old, new):
            work.append((path, old, new, a, b))
            if a and (a.language == "python" or _takes(a) != _takes(b)):
                signatures.append((path, a, b))
        signatures += [(path, f, None) for key, f in old.functions.items() if key not in new.functions and not any(g.name == f.name for g in new.functions.values()) and not _still_there(f.name, after[path])]
    work.sort(key=lambda w: w[3] is None)  # changed ones first: they have something to be compared with
    for number, (path, old, new, a, b) in enumerate(work):
        left = seconds - (time.monotonic() - began)
        if left <= 0 or number >= MOST:
            cut = len(work) - number
            break
        share = min(behaviour.SECONDS, max(0.3, left / max(1, min(len(work) - number, 40)) * 2))
        try:
            found = _one(old, new, a, b, share)
        except Exception as e:  # noqa: BLE001 - strange code may trip a check; that says nothing about the code, so say so and go on
            found = Verdict("unclear", "none", 0, why=f"the check itself failed on it ({type(e).__name__})")
        rows.append(_row(path, b, found, "new" if a is None else "changed"))
        if rows[-1]["blocks"] and rows[-1]["kind"] == "crash" and _always_set(new, b, found):
            rows[-1]["blocks"] = False
        homes[id(rows[-1])] = (new, b)
    _cared_for(rows, homes, everything)
    if signatures and everything:
        calls = [c._asdict() for c in _callers(signatures, everything, before, after)]
    order = {"endless": 0, "crash": 1, "answer": 2, "effect": 2, "asks": 3, "page": 4, "unclear": 5, "same": 6, "new": 7}
    rows.sort(key=lambda r: (not r["blocks"], order.get(r["kind"], 4), r["level"] != "proven", len(r["assumed"]) > 2, r["file"], r["line"]))
    changed = [r for r in rows if r["status"] == "changed"]
    return {
        "functions": rows, "callers": calls, "outside": beside, "not_checked": cut, "seconds": round(time.monotonic() - began, 1),
        "totals": {
            "changed": len(changed), "new": len(rows) - len(changed), "different": sum(r["kind"] in DIFFERENT for r in changed), "proven_same": sum(r["kind"] == "same" and r["level"] == "proven" for r in changed),
            "same": sum(r["kind"] == "same" and r["level"] != "proven" for r in changed), "unclear": sum(r["kind"] == "unclear" for r in changed), "blocking": sum(r["blocks"] for r in rows) + len(calls), "inputs": sum(r["tried"] for r in rows),
        },
    }  # fmt: skip


def _still_there(name: str, text: str) -> bool:
    """A function that is gone may live on under the same name: imported from its new home, or assigned."""
    n = rf"(?<![.\w]){re.escape(name)}\b"
    return bool(re.search(rf"(?m)\bas\s+{n}|^\s*(?:from\s+\S+\s+|pub\s+)?(?:import|use|using)\b(?:\s*[({{][^)}}]*|[^\n({{]*(?:[({{][^)}}]*)?){n}|^\s*(?:const|let|var|val|final|static)?\s*{n}\s*(?::[^\n=]+)?:?=(?!=)", text))


def _always_set(module: Module, f: Function, found: Verdict) -> bool:
    """`self.x is missing` is no real case when the class sets it at the start and never takes it away."""
    gone = [m[1] for a in found.assumed if (m := re.search(r"(?:self|this)\.(\w+) is (?:missing|empty)", a))]
    if not gone or not f.owner:
        return False
    plain = lambda gs: re.sub(r"\s*\.\s*", ".", "\n".join(g.text for g in gs))  # noqa: E731
    mine = [g for g in module.functions.values() if g.owner == f.owner]
    code, start = plain(mine), plain(g for g in mine if g.name in ("__init__", "constructor", f.owner))
    return all(re.search(rf"(?:self|this)\.{n}\s*(?::[^=\n]+)?=(?!=)", start) and not re.search(rf"(?:self|this)\.{n}\s*(?::[^=\n]+)?=\s*(None|null|undefined)\b|del self\.{n}\b", code) for n in gone)


def _cared_for(rows: List[dict], homes: dict, everything: Optional[Callable]) -> None:
    """A check that moved from a function to all who call it: worth a question, and no reason to stop anybody."""
    texts = None
    for row in rows:
        if not row["blocks"] or row["kind"] != "crash":
            continue
        module, f = homes[id(row)]
        users = [r for r in rows if r is not row and homes[id(r)][0] is module and any(x[0] == "call" and (x[2][0] == "var" and x[2][2] == f.name or x[2][0] == "attr" and x[2][3] == f.name) for x in walk(homes[id(r)][1].body))]
        inside = [g for g in module.functions.values() if g is not f and any(x[0] == "call" and (x[2][0] == "var" and x[2][2] == f.name or x[2][0] == "attr" and x[2][3] == f.name) for x in walk(g.body))]
        if not inside or len(users) < len(inside) or any(u["kind"] != "same" for u in users):
            continue
        if texts is None:
            texts = list(everything()) if everything else []
        if not any(p != row["file"] and re.search(rf"\b{re.escape(f.name)}\b", t) for p, t in texts):
            row["blocks"], row["cared"] = False, True


def _lower(path: str, text: str) -> Optional[Module]:
    if len(text) > 1_500_000:
        return None
    try:
        return lower(path, text)
    except RecursionError:
        return None


def _takes(f: Function) -> Tuple[int, int, bool]:
    plain = [p for p in f.params if not p.kind]
    return (sum(p.default is None and not _may_be_left_out(p.type, f.language) for p in plain), len(plain), any(p.kind for p in f.params))


def _may_be_left_out(kind: str, language: str) -> bool:
    return language in ("typescript", "tsx") and kind.endswith("?")


# In these a call with too few or too many arguments is not an error by itself.
_LOOSE = {"javascript", "typescript", "tsx", "lua", "php", "ruby", "c", "bash"}


def _python_params(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return {}
    params = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.decorator_list:
            params[node.name] = node.args
        elif isinstance(node, ast.ClassDef) and _plain_class(node):
            for method in node.body:
                if _receiver(method):
                    args = method.args
                    (args.posonlyargs or args.args).pop(0)  # Python supplies the receiver
                    params[f"{node.name}.{method.name}"] = args
    return params


def _plain_class(node):
    return not node.decorator_list and not node.keywords and all(isinstance(b, ast.Name) and b.id == "object" for b in node.bases)


def _receiver(node):
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    args = node.args.posonlyargs + node.args.args
    if not args or len(args) <= len(node.args.defaults):
        return None
    if args[0].arg == "self" and not node.decorator_list:
        return "self"
    if args[0].arg == "cls" and len(node.decorator_list) == 1:
        decorator = node.decorator_list[0]
        if isinstance(decorator, ast.Name) and decorator.id == "classmethod":
            return "cls"


def _mismatch(params, call):
    """Bind a concrete call without running any default values or annotations."""
    positional = params.posonlyargs + params.args
    count = len(call.args)
    required = len(positional) - len(params.defaults)
    if count > len(positional) and not params.vararg:
        return f"takes at most {len(positional)} positional arguments"
    bound = {p.arg for p in positional[:count]}
    keywords = {p.arg for p in params.args + params.kwonlyargs}
    for keyword in call.keywords:
        if keyword.arg not in keywords:
            if params.kwarg:
                continue
            return f"does not accept the keyword '{keyword.arg}'"
        if keyword.arg in bound:
            return f"gets '{keyword.arg}' twice"
        bound.add(keyword.arg)
    needed = positional[:required] + [p for p, d in zip(params.kwonlyargs, params.kw_defaults) if d is None]
    for p in needed:
        if p.arg not in bound:
            if not call.keywords and not params.kwonlyargs and required == len(positional) and not params.vararg:
                return f"takes {required}"
            return f"needs '{p.arg}'"
    return ""


def _imports(tree, scope, path, resolve):
    imports = {}
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for alias in node.names:
            local = alias.asname or alias.name
            root = local.split(".")[0]
            if root not in scope.get_identifiers():
                continue
            symbol = scope.lookup(root)
            if local in imports or symbol.is_assigned() or symbol.is_parameter():
                imports[local] = (None, None, node.lineno)
            elif isinstance(node, ast.Import):
                imports[local] = (resolve(alias.name), None, node.lineno)
            else:
                module = node.module or ""
                if node.level:
                    parts = path.split("/")[:-node.level]
                    module = ".".join(parts + [module])
                imports[local] = (resolve(module, bool(node.level)), alias.name, node.lineno)
    return imports


def _bound_calls(tree, scope, path, resolve, globals_=None, owner=None):
    imports = _imports(tree, scope, path, resolve)
    if globals_ is None:
        globals_ = imports
    children = {(s.get_name(), s.get_lineno()): s for s in scope.get_children()}
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            child = children.get((node.name, node.lineno))
            if child:
                cls = tree.name if isinstance(tree, ast.ClassDef) and _plain_class(tree) else None
                yield from _bound_calls(node, child, path, resolve, globals_, cls)
        elif not isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            todo.extend(ast.iter_child_nodes(node))
        if not isinstance(node, ast.Call):
            continue
        attr = isinstance(node.func, ast.Attribute)
        target = node.func.value if attr else node.func
        parts = []
        while isinstance(target, ast.Attribute):
            parts.append(target.attr)
            target = target.value
        if not isinstance(target, ast.Name) or target.id not in scope.get_identifiers():
            continue
        local = ".".join([target.id, *reversed(parts)])
        symbol = scope.lookup(target.id)
        if attr and owner and local == _receiver(tree) and not symbol.is_assigned() and not symbol.is_imported():
            yield node, path, node.func.attr, owner
        elif symbol.is_global() or symbol.is_imported():
            bindings = globals_ if symbol.is_global() else imports
            if local not in bindings:
                if symbol.is_global() and not attr:
                    yield node, path, local, None
                continue
            module, name, line = bindings[local]
            if bindings is imports and node.lineno < line:
                continue
            if module and attr == (name is None):
                yield node, module, node.func.attr if attr else name, None


def _python_calls(path, source, names, defined, params, resolve, exports):
    try:
        tree = ast.parse(source)
        scope = symtable.symtable(source, path, "exec")
    except (SyntaxError, ValueError, RecursionError):
        return
    lines = source.splitlines()
    for call, module, name, owner in _bound_calls(tree, scope, path, resolve):
        if not owner:
            module, name = exports.get((module, name), (module, name))
        if name not in names or defined.get(name, 0) > 1:
            continue
        home, old, new = names[name]
        if old.language != "python" or module != home or (old.owner or None) != owner:
            continue
        if owner and call.func.value.id == "cls" and old.receiver != "cls":
            continue
        name = old.title
        if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
            continue
        given = len(call.args) + len(call.keywords)
        previous, current = params[home]
        if name not in previous or _mismatch(previous[name], call):
            continue
        if new is None:
            takes = "no longer exists"
        elif name not in current or not (takes := _mismatch(current[name], call)):
            continue
        yield Caller(path, call.lineno, old.title, given, takes, lines[call.lineno - 1].strip()[:200])


def _callers(signatures: list, everything: Callable, before, after) -> List[Caller]:
    """Calls that do not fit what the function takes now."""
    names = {a.name: (path, a, b) for path, a, b in signatures if (len(a.name) > 2 or a.language == "python") and a.language not in _LOOSE}
    if not names:
        return []
    homes = {path for path, old, _ in names.values() if old.language == "python"}
    params = {p: (_python_params(before[p]), _python_params(after.get(p, ""))) for p in homes}
    for name, (path, old, new) in list(names.items()):
        if old.language == "python" and new:
            previous, current = params[path]
            if old.title not in previous or old.title not in current or ast.dump(previous[old.title]) == ast.dump(current[old.title]):
                del names[name]
    if not names:
        return []
    found, defined = [], {}
    word = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
    pages, paths = [], set(homes)
    for p, t in everything():
        if p.endswith(".py"):
            paths.add(p)
        if word.search(t):
            pages.append((p, t))
    exact, suffix = {}, {}
    for p in paths:
        module = p[:-3].removesuffix("/__init__").replace("/", ".")
        exact[module] = p if module not in exact else None
        while module:
            suffix[module] = p if module not in suffix else None
            module = module.partition(".")[2]

    def resolve(module, relative=False):
        return (exact if relative else suffix).get(module)

    exports = {}
    for p, t in pages:
        if p.endswith("/__init__.py"):
            try:
                imports = _imports(ast.parse(t), symtable.symtable(t, p, "exec"), p, resolve)
            except (SyntaxError, ValueError, RecursionError):
                continue
            exports.update({(p, local): (module, name) for local, (module, name, _) in imports.items()})

    modules = {p: m for p, t in pages if (m := _lower(p, t))}
    for m in modules.values():
        for f in m.functions.values():
            if f.name in names:
                defined[f.name] = defined.get(f.name, 0) + 1
    for path, source in pages:
        m = modules.get(path)
        if not m:
            continue
        if m.language == "python":
            found.extend(_python_calls(path, source, names, defined, params, resolve, exports))
            continue
        text = source.split("\n")
        for f in m.functions.values():
            for x in walk(f.body):
                if x[0] != "call":
                    continue
                name = x[2][2] if x[2][0] == "var" else x[2][3] if x[2][0] == "attr" else ""
                if name not in names or defined.get(name, 0) > 1:  # two functions of that name: nobody knows which one is meant
                    continue
                home, old, new = names[name]
                if m.language != old.language or any(a[0] == "spread" for a in x[3]) or any(k == "**" for k, _ in x[4]):
                    continue
                if new is None and (defined.get(name, 0) or x[2][0] == "attr"):
                    continue
                if x[2][0] == "var" and path != home and not re.search(rf"(import|use|include|require)[^\n]*\b{re.escape(name)}\b|import \*", "\n".join(text)) and m.language == "rust":
                    continue
                if x[2][0] == "attr" and not old.owner and m.language not in ("go",) and not re.search(rf"import[^\n]*\b{re.escape(home.rsplit('/', 1)[-1].split('.')[0])}\b", "\n".join(text)):
                    continue
                if new is None and path != home and _from_elsewhere(name, home, "\n".join(text)):
                    continue
                given = len(x[3]) + len(x[4])
                need, most, many = _takes(new) if new else (0, 0, False)
                was = _takes(old)
                fitted = was[0] <= given and (was[2] or given <= was[1])
                if fitted and (new is None or given < need or given > most and not many):
                    takes = "no longer exists" if new is None else f"takes {need}" + (f" to {most}" if most != need else "") if not many else f"takes at least {need}"
                    found.append(Caller(path, x[1], old.title, given, takes, text[x[1] - 1].strip()[:200] if x[1] <= len(text) else ""))
    return sorted(set(found))[:60]


def _from_elsewhere(name: str, home: str, text: str) -> bool:
    """Whether a Python file imports that name from a module that is not `home`."""
    stem = home.rsplit("/", 1)[-1].split(".")[0]
    parts = home.split("/")
    found = re.findall(rf"(?m)^\s*from\s+([\w.]+)\s+import\s+(?:\([^)]*\b{re.escape(name)}\b|[^\n(]*\b{re.escape(name)}\b)", text)
    return bool(found) and not any(m.split(".")[-1] in (stem, *parts[-2:-1], "") for m in found)


def sentence(row: dict) -> str:
    """One result in plain words."""
    when = f"With {row['given']}" if row["given"] else "Without arguments" if not row["assumed"] else "In some cases"
    few = row["assumed"][:3]
    when += f", when {', '.join(few)}" + (f" and {len(row['assumed']) - 3} more things hold" if len(row["assumed"]) > 3 else "") if few else ""
    if row["status"] == "new":
        return f"{when}, `{row['name']}` {row['after']}."
    return f"{when}, `{row['name']}` {_past(row['before'])}. Now it {row['after']}."


def _past(text: str) -> str:
    for now, then in (("gives ", "gave "), ("stops ", "stopped "), ("does ", "did "), ("leaves ", "left "), ("asks ", "asked "), ("never finishes", "never finished")):
        if text.startswith(now):
            return then + text[len(now) :]
    return text


def _brief(text: str, most: int = 360) -> str:
    return text if len(text) <= most else text[:most].rstrip() + " […]"


def report(result: dict, limit: int = 12) -> str:
    """For an agent or a terminal: what to fix first, then what to confirm."""
    say, rows = [], result["functions"]
    must = [r for r in rows if r["blocks"]]
    if must or result["callers"]:
        say.append("Must be fixed (computed, not guessed):")
        say += [f"- {r['file']}:{r['at']} {sentence(r)}" for r in must[:limit]]
        say += [f"- {c['file']}:{c['line']} calls `{c['name']}` with {c['given']}, but it {c['takes']}: {c['text']}" for c in result["callers"][:limit]]
    ask = [r for r in rows if not r["blocks"] and r["kind"] in DIFFERENT and r["status"] == "changed"]
    fails = [r for r in rows if r["status"] == "new" and r["kind"] in BLOCKING]
    if ask:
        say.append("Behaves differently now. For each one: is that what was asked for? If not, fix it:")
        say += [f"- {r['file']}:{r['at']} [{r['level']}] {_brief(sentence(r))}" for r in ask[:limit]]
        if len(ask) > limit:
            say.append(f"- and {len(ask) - limit} more")
    if fails:
        say.append("New functions that fail on an input their types allow:")
        say += [f"- {r['file']}:{r['at']} {sentence(r)}" for r in fails[:4]] + ([f"- and {len(fails) - 4} more"] if len(fails) > 4 else [])
    drawn = [r["name"] for r in rows if r["kind"] == "page"]
    if drawn:
        say.append(f"Draws something else now, so look at it: {', '.join(drawn[:12])}" + (f" and {len(drawn) - 12} more" if len(drawn) > 12 else ""))
    dark = [r for r in rows if r["kind"] == "unclear" and r["status"] == "changed"]
    if dark:
        say.append("Could not be computed, so read these yourself:")
        say += [f"- {r['file']}:{r['line']} `{r['name']}`: {r['why'] or 'it could not be followed'}" for r in dark[:limit]] + ([f"- and {len(dark) - limit} more"] if len(dark) > limit else [])
    beside = result.get("outside") or []
    if beside:
        say.append("Changed outside of functions, where nothing is computed:")
        say += [f"- {x['file']}:{x['line']} {'gone: ' if x['was'] else ''}{x['text'][:140]}" for x in beside[:limit]] + ([f"- and {len(beside) - limit} more lines"] if len(beside) > limit else [])
    t = result["totals"]
    calm = [f"{t['proven_same']} proven to do the same for every input" if t["proven_same"] else "", f"{t['same']} did the same on every input tried" if t["same"] else "", f"{t['unclear']} could not be checked this way" if t["unclear"] else "", f"{result['not_checked']} not reached in time" if result["not_checked"] else ""]
    line = ", ".join(c for c in calm if c)
    say.append(f"{t['changed']} changed and {t['new']} new functions, {t['inputs']} inputs computed in {result['seconds']} s, no model used." + (f" Of the changed ones, {line}." if line else ""))
    return "\n".join(say)
