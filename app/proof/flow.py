"""Follows data from where a stranger can put it in to where it can do harm, through assignments, calls and files, in any language."""

import re
from collections import defaultdict
from typing import Callable, Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

from app.proof.ir import Function, Module, walk

_SOURCE = re.compile(
    r"^(request|req|ctx\.request|ctx|self\.request|flask\.request|c\.Request|r)\.(args|form|json|values|files|data|headers|cookies|GET|POST|query|body|params|QueryParams|query_params|path_params|FormValue|PostFormValue|Header|URL|get_json|input|param|Form|Body)\b"
    r"|^(sys|process)\.argv\b|^_(GET|POST|REQUEST|COOKIE|FILES|SERVER)\b|^(c|ctx)\.(Query|Param|PostForm|DefaultQuery|FormValue|QueryParam)$|(^|\.)(getParameter|getHeader|getQueryString)$|^(location|window\.location|document\.location)\.(search|hash|href)$|^params$|^os\.Args$"
)  # fmt: skip
_ASKED = {"input", "readline", "raw_input", "prompt", "gets"}
_CLEANS = re.compile(
    r"^(int|float|bool|len|Number|parseInt|parseFloat|Integer\.parseInt|Long\.parseLong|strconv\.\w+|intval|floatval|UUID|uuid\.UUID|isinstance|hash|abs|ord|round|Boolean|ObjectId)$"
    r"|(escape|quote|sanitiz|sanitis|secure_filename|basename|encodeURIComponent|htmlspecialchars|bleach|purify|validate|whitelist|allowlist|slugify|literal_column|hexdigest|digest|sha256|md5|hmac|check_|is_valid|model_validate|parse_obj)", re.I)  # fmt: skip


class Sink(NamedTuple):
    names: str
    title: str
    where: str  # what the danger is
    fix: str
    first_only: bool = True
    built: bool = False  # only when it was put together from pieces


SINKS = [
    Sink(r"(^|\.)(execute|executemany|executescript|executeQuery|executeUpdate|raw|query|Query|QueryRow|QueryContext|Exec|ExecContext|prepareStatement|createQuery|createNativeQuery|mysql_query|mysqli_query|\$queryRawUnsafe|\$executeRawUnsafe)$",
         "Outside data reaches a database query", "Whoever sends it can change what the query does (SQL injection).", "Pass it as a parameter, next to the query and not inside it.", True, True),
    Sink(r"^(os\.system|os\.popen|subprocess\.(run|call|check_output|check_call|Popen|getoutput)|exec|execSync|child_process\.(exec|execSync)|shell_exec|passthru|system|popen|Runtime\.getRuntime\(\)\.exec|exec\.Command|Command\.new)$",
         "Outside data reaches a command", "Characters such as `;` in it start further commands.", "Pass the program and its arguments as a list, without a shell, and only accept known values.", True, True),
    Sink(r"^(eval|exec|Function|vm\.runInNewContext|vm\.runInThisContext|setTimeout|compile|instance_eval|class_eval)$", "Outside data is run as code", "Whoever sends it controls the program.", "Look the wanted action up in a table of known ones."),
    Sink(r"^(open|io\.open|fs\.(readFile|readFileSync|writeFile|writeFileSync|createReadStream|createWriteStream|unlink|unlinkSync)|send_file|FileResponse|os\.(remove|unlink|Open|OpenFile|Create|Remove|ReadFile|WriteFile)|ioutil\.ReadFile|file_get_contents|fopen|unlink|include|require_once|new File|new FileInputStream|new FileReader|Files\.readAllBytes|File\.read|File\.open|res\.sendFile|res\.download|shutil\.rmtree)$",
         "Outside data chooses a file", "With `../` in it, files outside the folder can be read or changed (path traversal).", "Work out the full path and check that it is still inside the folder."),
    Sink(r"^(requests\.(get|post|put|delete|request|head)|httpx\.(get|post|request|stream)|urllib\.request\.urlopen|urlopen|fetch|axios|axios\.(get|post|request)|http\.(Get|Post)|got|needle|curl_init|RestTemplate\.getForObject|new URL)$",
         "Outside data chooses an address the server calls", "It can point to machines that only your server can reach (SSRF).", "Only allow hosts from a list, after resolving the address."),
    Sink(r"^(render_template_string|Markup|mark_safe|document\.write|HttpResponse|template\.HTML|Html\.Raw|dangerouslySetInnerHTML)$", "Outside data is put into a page as HTML", "A script in it runs with the visitor's login (cross-site scripting).", "Show it as text, or clean it with a sanitiser."),
    Sink(r"^(pickle\.loads?|yaml\.load|yaml\.unsafe_load|marshal\.loads|unserialize|ObjectInputStream|Marshal\.load|jsonpickle\.decode)$", "Outside data is opened in a format that can run code", "A prepared file runs commands while it is read.", "Use JSON, or `yaml.safe_load`."),
]  # fmt: skip


class Step(NamedTuple):
    file: str
    line: int
    what: str


class Origin(NamedTuple):
    param: int  # which parameter it came in by, or -1 for a real source
    steps: Tuple[Step, ...]
    built: bool = False  # part of a longer text now


class Reach(NamedTuple):
    """A parameter that ends up somewhere dangerous inside this function."""

    param: int
    sink: int
    steps: Tuple[Step, ...]


class Summary(NamedTuple):
    returns: FrozenSet[Origin]
    reaches: FrozenSet[Reach]


Taint = FrozenSet[Origin]
NOTHING: Taint = frozenset()


def _name(ir: tuple) -> str:
    """`a.b.c` as text, with calls in the middle written as `f()`."""
    if ir[0] == "var":
        return ir[2]
    if ir[0] == "attr":
        return f"{_name(ir[2])}.{ir[3]}"
    if ir[0] == "call":
        return f"{_name(ir[2])}()"
    if ir[0] == "index":
        return _name(ir[2])
    return "?"


class _Walker:
    def __init__(self, function: Function, module: Module, find: Callable, handler: bool):
        self.function, self.module, self.find = function, module, find
        self.names: Dict[str, Taint] = {}
        self.returns: Set[Origin] = set()
        self.reaches: Set[Reach] = set()
        self.found: List[Tuple[int, Tuple[Step, ...]]] = []
        for i, p in enumerate(function.params):
            where = Step(module.path, function.line, f"`{p.name}` comes from the request")
            simple = re.search(r"\b(int|float|bool|number|Integer|Long|UUID|Session|Depends|Request|Response|BackgroundTasks|db|date|datetime)\b", p.type) or p.default is not None and "Depends" in str(p.default)
            if handler and not simple and p.name not in ("db", "session", "request", "req", "res", "response", "next", "ctx", "self"):
                self.names[p.name] = frozenset({Origin(-1, (where,))})
            else:
                self.names[p.name] = frozenset({Origin(i, ())})

    def step(self, line: int, what: str) -> Step:
        return Step(self.module.path, line, what)

    def add(self, taint: Taint, step: Step) -> Taint:
        return frozenset(o._replace(steps=(*o.steps, step)[-9:]) if not o.steps or o.steps[-1] != step else o for o in taint)

    def e(self, x) -> Taint:
        if not isinstance(x, tuple) or not x or not isinstance(x[0], str):
            return NOTHING
        kind = x[0]
        if kind == "var":
            return self.names.get(x[2], NOTHING) or (frozenset({Origin(-1, (self.step(x[1], f"`{x[2]}` comes from outside"),))}) if _SOURCE.search(x[2]) else NOTHING)
        if kind == "attr":
            name = _name(x)
            if _SOURCE.search(name) and not self._known(x):
                return frozenset({Origin(-1, (self.step(x[1], f"`{name}` comes from outside"),))})
            return self.names.get(name, NOTHING) | (self.e(x[2]) if x[3] not in ("length", "size", "id", "status", "status_code", "method", "user") else NOTHING)
        if kind == "call":
            return self.call(x)
        if kind == "new":
            return self.reach(f"new {x[2]}", x[3], x[1], [self.e(a) for a in x[3]]) or frozenset().union(*[self.e(a) for a in x[3]], *[self.e(a) for _, a in x[4]])
        if kind == "fmt" or kind == "bin" and x[2] in ("+", "%"):
            parts = x[2] if kind == "fmt" else x[3:5]
            out = frozenset().union(*[self.e(p) for p in parts])
            mixed = any(p[0] in ("const", "fmt") and (p[0] == "fmt" or isinstance(p[2], str)) for p in parts) or len(parts) > 1
            return frozenset(o._replace(built=o.built or mixed) for o in out)
        if kind == "bin":
            return NOTHING if x[2] not in ("|", "&") else self.e(x[3]) | self.e(x[4])
        if kind in ("const", "char", "lambda", "not", "neg", "matches", "isa", "typeof", "cast"):
            return self.e(x[3]) if kind == "cast" and not re.search(r"int|float|double|long|bool", x[2]) else NOTHING
        if kind == "cond":
            return self.e(x[3]) | self.e(x[4])
        if kind == "index":
            return self.e(x[2])
        if kind == "block":
            before = set(self.returns)
            self.body(x[2])
            values = [s[2] for s in x[2] if s[0] in ("value", "expr")]
            self.returns = before | self.returns
            return self.e(values[-1]) if values else NOTHING
        if kind == "comp":
            for clause in x[4]:
                if clause[0] == "for":
                    self.put(clause[1], self.e(clause[2]))
            return self.e(x[3]) if x[2] != "dict" else self.e(x[3][0]) | self.e(x[3][1])
        if kind == "assignx":
            self.s(x[2])
            return self.e(x[2][2]) if x[2][0] == "assign" else NOTHING
        return frozenset().union(*[self.e(p) for part in x[2:] if isinstance(part, tuple) for p in ([part] if part and isinstance(part[0], str) else part)]) if len(x) > 2 else NOTHING

    def _known(self, x: tuple) -> bool:
        """`request` that this function made itself."""
        while x[0] in ("attr", "index", "call"):
            x = x[2]
        return x[0] == "var" and x[2] in self.names and not any(o.param >= 0 and not o.steps for o in self.names[x[2]])

    def call(self, x: tuple) -> Taint:
        _, line, called, args, named = x
        name = _name(called)
        given = [self.e(a) for a in args]
        extra = [self.e(v) for _, v in named]
        inside = self.e(called[2]) if called[0] == "attr" else NOTHING
        if name in _ASKED or _SOURCE.search(name) and not self._known(called):
            return frozenset({Origin(-1, (self.step(line, f"`{name}` reads what someone typed"),))})
        for a in args:
            if a[0] == "lambda":
                for p in a[2]:
                    self.names[p.name] = inside
                self.body(a[3])
        if _CLEANS.search(name):
            return NOTHING
        self.reach(name, args, line, given, named)
        target = self.find(self.module.path, line, called)
        if target:
            summary, title, offset = target
            out: Set[Origin] = set()
            for reach in summary.reaches:
                place = reach.param - offset
                taints = given[place] if 0 <= place < len(given) else NOTHING
                for o in taints:
                    if SINKS[reach.sink].built and not o.built and not any("put into a text" in s.what for s in reach.steps):
                        continue
                    self.arrive(o, reach.sink, (self.step(line, f"goes into `{title}`"), *reach.steps))
            for o in summary.returns:
                if o.param < 0:
                    out.add(o)
                elif 0 <= o.param - offset < len(given):
                    out |= {g._replace(steps=(*g.steps, self.step(line, f"goes through `{title}`"))[-9:], built=g.built or o.built) for g in given[o.param - offset]}
            return frozenset(out)
        if name.rsplit(".", 1)[-1] in ("format", "join", "concat", "sprintf", "Sprintf"):
            return frozenset(o._replace(built=True) for o in frozenset().union(inside, *given, *extra))
        if called[0] == "attr" and called[2][0] == "var" and called[3] in ("append", "push", "add", "extend", "set", "put"):
            self.names[called[2][2]] = self.names.get(called[2][2], NOTHING) | frozenset().union(*given)
            return NOTHING
        if re.search(r"(^|\.)(get|find|query|filter|first|all|one|fetch\w*|load\w*|exists|count|scalar\w*|execute)$", name) and not inside:
            return NOTHING  # what a lookup returns is not what it was asked with
        return frozenset().union(inside, *given, *extra)

    def reach(self, name: str, args: tuple, line: int, given: List[Taint], named: tuple = ()) -> Taint:
        for number, sink in enumerate(SINKS):
            if not given or not re.search(sink.names, name):
                continue
            if number == 1 and name.startswith("subprocess.") and args[0][0] == "list" and not any(k == "shell" for k, _ in named):
                continue  # a list of arguments, no shell
            if number == 1 and name in ("exec.Command", "Command.new"):
                continue
            for o in given[0]:
                if sink.built and not o.built and not (number == 1 and o.param < 0):
                    if o.param >= 0:  # the caller may have built it
                        self.arrive(o, number, (self.step(line, f"is used in `{name}`"),))
                    continue
                self.arrive(o, number, (*((self.step(line, "is put into a text"),) if sink.built and o.built else ()), self.step(line, f"is used in `{name}`")))
        return NOTHING

    def arrive(self, o: Origin, sink: int, steps: Tuple[Step, ...]) -> None:
        if o.param < 0:
            self.found.append((sink, (*o.steps, *steps)))
        elif len(o.steps) + len(steps) < 14:
            self.reaches.add(Reach(o.param, sink, (*o.steps, *steps)))

    def put(self, target: tuple, taint: Taint) -> None:
        if target[0] == "var":
            self.names[target[2]] = taint
        elif target[0] == "attr":
            self.names[_name(target)] = taint
            if target[3] in ("innerHTML", "outerHTML"):
                for o in taint:
                    self.arrive(o, 5, (self.step(target[1], f"is put into `{target[3]}`"),))
        elif target[0] == "index" and target[2][0] == "var":
            self.names[target[2][2]] = self.names.get(target[2][2], NOTHING) | taint
        elif target[0] == "list":
            for t in target[2]:
                self.put(t, taint)
        elif target[0] == "fields":
            for _, inner, _ in target[2]:
                self.put(inner, taint)

    def body(self, statements: tuple) -> None:
        for s in statements:
            self.s(s)

    def s(self, s: tuple) -> None:
        kind = s[0]
        if kind == "assign":
            taint = self.e(s[3])
            if taint and s[2][0] == "var":
                taint = self.add(taint, self.step(s[1], f"is kept in `{s[2][2]}`"))
            self.put(s[2], taint)
        elif kind == "aug":
            taint = self.e(s[4])
            if s[3][0] == "var":
                now = self.names.get(s[3][2], NOTHING)
                self.names[s[3][2]] = now | frozenset(o._replace(built=True) for o in taint)
        elif kind in ("expr", "value"):
            self.e(s[2])
        elif kind == "return":
            self.returns |= self.e(s[2])
        elif kind == "if":
            self.e(s[2])
            checked = self._checked(s[2])
            kept = dict(self.names)
            leaves = lambda b: bool(b) and b[-1][0] in ("return", "raise", "continue", "break")  # noqa: E731
            if checked and not leaves(s[3]):
                self._clean(checked)
            self.body(s[3])
            one, self.names = self.names, dict(kept)
            self.body(s[4])
            self.names = {k: (one.get(k, NOTHING) if not leaves(s[3]) else NOTHING) | (self.names.get(k, NOTHING) if not leaves(s[4]) else NOTHING) for k in {*one, *self.names}}
            if checked and leaves(s[3]):
                self._clean(checked)
        elif kind in ("while", "dowhile"):
            self.e(s[2])
            self.body(s[3])
        elif kind == "for":
            self.put(s[2], self.e(s[3]))
            self.body(s[4])
        elif kind == "cfor":
            self.body(s[2])
            self.body(s[5])
        elif kind in ("scope", "many"):
            self.body(s[2])
        elif kind == "label":
            self.s(s[3])
        elif kind == "tryexcept":
            self.body(s[2])
            for _, _, handler in s[3]:
                self.body(handler)
            self.body(s[4])
            self.body(s[5])
        elif kind == "match":
            for _, _, case in s[3]:
                self.body(case)

    def _checked(self, test: tuple) -> Set[str]:
        """Names that the condition compares with a list of allowed values, a pattern or a folder."""
        found: Set[str] = set()
        for x in walk(test):
            if x[0] == "bin" and x[2] in ("in", "notin") and x[3][0] == "var":
                found.add(x[3][2])
            elif x[0] == "call":
                name = _name(x[2]).rsplit(".", 1)[-1]
                if re.search(r"^(match|fullmatch|test|includes|has|contains|is_relative_to|startswith|startsWith|HasPrefix|isdigit|isalnum|is_\w+|valid\w*|allowed\w*|check\w*|MatchString|containsKey)$", name, re.I):
                    found |= {a[2] for a in [*x[3], *([x[2][2]] if x[2][0] == "attr" else [])] if a[0] == "var"}
        return found

    def _clean(self, names: Set[str]) -> None:
        sources = {o.steps[0] for n in names for o in self.names.get(n, ()) if o.steps}
        for name in list(self.names):
            self.names[name] = frozenset(o for o in self.names[name] if name not in names and (not o.steps or o.steps[0] not in sources))


def follow(modules: Dict[str, Module], handlers: Set[Tuple[str, int]] = frozenset(), link: Optional[Callable[[str, int, str], Optional[Tuple[str, str]]]] = None, rounds: int = 4) -> List[dict]:
    """Every way from outside data to a dangerous place. `link(file, line, name)` says which function of another file is called there."""
    summaries: Dict[Tuple[str, str], Summary] = {}
    by_name: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for path, module in modules.items():
        for key, f in module.functions.items():
            by_name[path, f.name].append(key)

    def find(path: str, line: int, called: tuple):
        name = called[2] if called[0] == "var" else called[3] if called[0] == "attr" else ""
        if not name:
            return None
        here = by_name.get((path, name), [])
        place = (path, here[0]) if len(here) == 1 and (called[0] == "var" or modules[path].functions[here[0]].owner) else link(path, line, name) if link else None
        if not place or place not in summaries:
            return None
        return summaries[place], modules[place[0]].functions[place[1]].title, 0

    results: Dict[tuple, dict] = {}
    for turn in range(rounds):
        moved = False
        for path, module in modules.items():
            for key, f in module.functions.items():
                walker = _Walker(f, module, find, any((path, line) in handlers for line in range(f.line, f.line + 1 + f.marks.count("\n") + 1)))
                try:
                    walker.body(f.body)
                except RecursionError:
                    continue
                made = Summary(frozenset(list(walker.returns)[:12]), frozenset(sorted(walker.reaches, key=lambda r: len(r.steps))[:12]))
                old = summaries.get((path, key))
                if old is None or {(o.param, o.built) for o in old.returns} != {(o.param, o.built) for o in made.returns} or {(r.param, r.sink) for r in old.reaches} != {(r.param, r.sink) for r in made.reaches}:
                    summaries[path, key] = made
                    moved = True
                for sink, steps in walker.found:
                    first, last = steps[0], steps[-1]
                    where = (sink, first.file, first.line, last.file, last.line)
                    if where not in results or len(steps) < len(results[where]["steps"]):
                        results[where] = {"title": SINKS[sink].title, "why": SINKS[sink].where, "instead": SINKS[sink].fix, "steps": [s._asdict() for s in dict.fromkeys(steps)], "function": f.title}
        if not moved:
            break
    return sorted(results.values(), key=lambda r: (r["title"], r["steps"][-1]["file"], r["steps"][-1]["line"]))
