"""The connections that no import shows: a click that calls a function, a request that reaches a route, a query that reaches a table."""

import re
from collections import defaultdict, deque
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from app.codegraph.parser import Reference
from app.insight.project import Project, closing, in_tests
from app.insight.source import Source

VERBS = "get|post|put|patch|delete"
STRING = r"[rbuf]{0,2}(?P<quote>[\"'`])((?:(?!(?P=quote))[^\n\\]|\\.)*)(?P=quote)"


# Where a program begins, per language.
STARTS = {
    "python": r"^if __name__ == ['\"]__main__|=\s*(\w+\.)?ArgumentParser\(|^@(\w+\.)?(click\.command|command\()|=\s*typer\.Typer", "go": r"^func main\(\)",
    "rust": r"^(pub )?(async )?fn main\(\)", "c": r"^\s*int main\s*\(", "cpp": r"^\s*int main\s*\(", "java": r"public static void main", "kotlin": r"^fun main\(",
    "csharp": r"static (async )?(void|int|Task(<int>)?) Main\(", "javascript": r"process\.argv", "typescript": r"process\.argv", "swift": r"^@main", "scala": r"extends App\b|def main\(",
}  # fmt: skip


class Route(NamedTuple):
    method: str
    path: str
    file: str
    line: int
    handler: int  # a node of the graph
    lines: Optional[Tuple[int, int]] = None  # of a handler written in place


class Request(NamedTuple):
    method: str
    url: str
    file: str
    line: int
    sender: int
    route: Optional[int]  # index of the route it reaches
    sure: bool


class Event(NamedTuple):
    event: str
    label: str
    file: str
    line: int
    handlers: List[int]


class Table(NamedTuple):
    name: str
    kind: str  # table or model
    file: str
    line: int
    uses: List[Tuple[int, int, str]]  # (node, line, reads or writes)


def _parts(path: str) -> List[str]:
    """The segments of an address, with every kind of placeholder written as `*`."""
    path = re.sub(r"\$\{(?:[^{}]|\{[^}]*\})*\}", "*", path)
    path = re.sub(r"[?#].*$", "", path)
    return [("*" if re.search(r"^[:<\[{]|\*|\{", p) else p) for p in path.split("/") if p]


# ---- routes ---------------------------------------------------------------------


class _Prefixes:
    """What a router's own address is, through every place that mounts it."""

    def __init__(self, project: Project):
        self.graph, self.project = project.graph, project
        self.own: Dict[Tuple[str, str], str] = {}
        self.given: Dict[Tuple[int, str], str] = {}  # (function, its parameter) -> address
        self.mounts: Dict[str, List[Tuple[str, str, str, str]]] = defaultdict(list)  # file -> (variable or "", prefix, by file, by variable)
        for source in project.code:
            if in_tests(source.path):
                continue
            code = source.code
            if not re.search(r"Router|Blueprint|FastAPI|Flask|Hono|express|\.[Gg]roup\(|\.(use|register)\(", code):
                continue
            for m in re.finditer(r"(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)*(?:APIRouter|Blueprint|Router|FastAPI|Flask|Hono)\s*\(", code):
                inside = code[m.end() : closing(code, m.end() - 1)]
                found = re.search(r"(?:url_)?prefix\s*=\s*" + STRING, inside)
                self.own[source.path, m[1]] = found[2] if found else ""
            for m in re.finditer(r"(\w+)\s*:?=\s*(\w+)\.(?:Group|group)\(\s*" + STRING, code):  # Go
                self.own[source.path, m[1]] = self.own.get((source.path, m[2]), "") + m[4]
            if source.language == "go":
                self._go_registers(source, code)
            for m in re.finditer(r"(\w+)\.(?:include_router|register_blueprint)\s*\(", code):
                inside = code[m.end() : closing(code, m.end() - 1)]
                found = re.search(r"prefix\s*=\s*" + STRING, inside)
                constant = re.search(r"prefix\s*=\s*[\w.]*?(\w+)\s*(?:,|$)", inside)
                prefix = found[2] if found else self._constant(constant[1]) if constant else ""
                self._mount(source.path, m[1], inside.split(",")[0].strip(), prefix)
            for m in re.finditer(r"(\w+)\.(?:use|route|register)\s*\(\s*" + STRING + r"\s*,", code):
                inside = code[m.end() : closing(code, m.start() + len(m[1]) + m[0][len(m[1]) :].index("("))]
                required = re.search(r"require\(\s*['\"]([^'\"]+)", inside)
                name = inside.split(",")[-1].strip()
                self._mount(source.path, m[1], name, m[3], required[1] if required else "")

    def _go_registers(self, source: Source, code: str) -> None:
        """`users.Register(v1.Group("/users"))`: the function gets its router, and with it its address, from the caller."""
        for m in re.finditer(r"\b(?:\w+\.)?([A-Z]\w*)\(\s*(\w+)(?:\.Group\(\s*\"([^\"]*)\"\s*\))?\s*[,)]", code):
            if (source.path, m[2]) not in self.own and m[3] is None:
                continue
            for node in self.graph.by_name.get(m[1], ()):
                parameter = re.search(r"\(\s*(\w+)\s+\*?(?:\w+\.)?(?:RouterGroup|IRouter|Engine|Router|Group|Echo)\b", self.graph.symbols[node].signature)
                if parameter:
                    self.given[node, parameter[1]] = self.own.get((source.path, m[2]), "") + (m[3] or "")

    def go(self, path: str, node: int, variable: str) -> str:
        return self.given.get((node, variable), self.own.get((path, variable), ""))

    def _constant(self, name: str) -> str:
        """The text a setting such as API_V1_STR stands for."""
        for source in self.project.code:
            found = re.search(rf"\b{name}\b\s*(?::\s*\w+\s*)?=\s*[\"'](/[^\"'\n]*)[\"']", source.code)
            if found:
                return found[1]
        return ""

    def _mount(self, path: str, by: str, name: str, prefix: str, module: str = "") -> None:
        names = self.graph._names.get(path, {})
        first, _, attribute = name.partition(".")
        if module:
            files = next((f for i, f in self.graph.imports[path] if i.module == module), [])
            self.mounts.update({f: self.mounts[f] + [("", prefix, path, by)] for f in files})
        elif re.fullmatch(r"\w+", first) and first in names:
            original, files, part = names[first]
            for file in part or files:
                self.mounts[file].append((attribute or (original if original not in ("", "default") else ""), prefix, path, by))
        elif (path, first) in self.own:
            self.mounts[path].append((first, prefix, path, by))

    def of(self, path: str, variable: str, depth: int = 5) -> List[str]:
        own = self.own.get((path, variable), "")
        found = []
        for name, prefix, by_file, by in self.mounts.get(path, ()) if depth else ():
            if (not name or name == variable) and (by_file, by) != (path, variable):
                found += [above + prefix + own for above in self.of(by_file, by, depth - 1)]
        return found or [own]


def _named(project: Project, path: str, line: int, text: str) -> Optional[int]:
    """The symbol a handler such as `users.list` or `UserController::show` names."""
    words = re.findall(r"[A-Za-z_$][\w$]*", text)
    if not words:
        return None
    reference = Reference(-1, words[-1], words[-2] if len(words) > 1 else "", "call", line)
    node, _ = project.graph._resolve(path, project.around(path, line), reference)
    return node


def routes(project: Project) -> List[Route]:
    prefixes, found = _Prefixes(project), []

    def add(method: str, path: str, source: Source, line: int, handler: Optional[int] = None, lines=None) -> None:
        path = "/" + "/".join(p for p in path.split("/") if p)
        found.append(Route(method.upper(), path, source.path, line, project.around(source.path, line) if handler is None else handler, lines))

    for source in project.code:
        if in_tests(source.path):
            continue
        code, path, language = source.code, source.path, source.language
        if language == "python":
            for m in re.finditer(rf"@(\w+)\.({VERBS}|route|websocket|api_route)\(\s*" + STRING, code):
                line, method = source.line_at(m.start()), m[2]
                if method in ("route", "api_route"):
                    listed = re.search(r"methods\s*=\s*[\[(]([^\])]*)", code[m.end() : closing(code, code.index("(", m.start()))])
                    method = ", ".join(re.findall(r"\w+", listed[1])) if listed else "GET"
                for prefix in prefixes.of(path, m[1]):
                    add("WS" if method == "websocket" else method, prefix + "/" + m[4], source, line)
            if path.endswith("urls.py"):
                for m in re.finditer(r"\b(?:re_)?path\(\s*" + STRING + r"\s*,\s*([\w.]+)", code):
                    if m[3] != "include":
                        line = source.line_at(m.start())
                        add("ANY", re.sub(r"[\^$]|\(\?P<(\w+)>[^)]*\)", r"{\1}" if "?P" in m[2] else "", m[2]), source, line, _named(project, path, line, m[3].removesuffix(".as_view")))
        elif project.is_script(source):
            for m in re.finditer(rf"\b(\w*(?:app|router|server|api|routes?|fastify))\.({VERBS}|all)\(\s*" + STRING + r"\s*,", code, re.I):
                if not m[4].startswith(("/", "*")):
                    continue
                line, end = source.line_at(m.start()), closing(code, code.index("(", m.start()))
                last = code[m.end() : end]
                inline = re.search(r"=>|\bfunction\b", last)
                handler = None if inline else _named(project, path, line, last.split(",")[-1])
                for prefix in prefixes.of(path, m[1]):
                    add("ANY" if m[2] == "all" else m[2], prefix + m[4], source, line, handler, (line, source.line_at(end)) if inline else None)
            for m in re.finditer(r"@(Get|Post|Put|Patch|Delete)\(\s*(?:" + STRING + r")?\s*\)", code):  # NestJS
                above = re.findall(r"@Controller\(\s*(?:['\"`]([^'\"`]*))?", code[: m.start()])
                if above:
                    add(m[1], f"{above[-1]}/{m[3] or ''}", source, source.line_at(m.start()))
            here = re.search(r"(?:^|/)(?:app/(.*/)?route|pages/(api/.*?)(?:/index)?)\.[jt]sx?$", path)  # Next.js
            if here:
                address = re.sub(r"\([^)]*\)/", "", (here[1] or here[2] or "")).rstrip("/")
                exported = list(re.finditer(rf"export\s+(?:async\s+)?(?:function|const)\s+({VERBS.upper()})\b", code))
                for m in exported:
                    add(m[1], address, source, source.line_at(m.start()))
                if here[2] and not exported:
                    add("ANY", address, source, 1)
        elif language == "go":
            for m in re.finditer(rf"\b(\w+)\.(HandleFunc|Handle|{VERBS}|{VERBS.upper()}|{VERBS.title()})\(\s*" + STRING + r"\s*,\s*([^\n]+)", code):
                verb, _, address = m[4].rpartition(" ")
                if address.startswith("/"):
                    line = source.line_at(m.start())
                    method = verb or ("ANY" if m[2].startswith("Handle") else m[2])
                    add(method, prefixes.go(path, project.around(path, line), m[1]) + address, source, line, _named(project, path, line, re.split(r"\)\s*$|\)\.", m[5])[0]))
        elif language == "rust":
            for m in re.finditer(rf"#\[({VERBS})\(\s*" + STRING, code):
                add(m[1], m[3], source, source.line_at(m.end()) + 1)
            for m in re.finditer(r"\.route\(\s*" + STRING + r"\s*,", code):
                line, end = source.line_at(m.start()), closing(code, m.start() + 6)
                for verb, handler in re.findall(rf"\b({VERBS})\(\s*([\w:]+)", code[m.end() : end]):
                    add(verb, m[2], source, line, _named(project, path, line, handler))
        elif language in ("java", "kotlin"):
            base = re.search(r"@RequestMapping\(\s*(?:(?:value|path)\s*=\s*)?" + STRING + r"[^)]*\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+)?(?:open\s+)?class", code)
            for m in re.finditer(r"@(Get|Post|Put|Patch|Delete)Mapping\b(?:\(\s*(?:(?:value|path)\s*=\s*)?\{?\s*(?:" + STRING + r")?)?", code):
                add(m[1], f"{base[2] if base else ''}/{m[3] or ''}", source, source.line_at(m.start()))
        elif language == "csharp":
            base = re.search(r"\[Route\(\s*" + STRING, code)
            name = re.search(r"class\s+(\w+?)Controller", code)
            home = re.sub(r"\[controller\]", name[1].lower() if name else "", base[2]) if base else ""
            for m in re.finditer(r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\s*(?:" + STRING + r")?[^)]*\))?\]", code):
                add(m[1], f"{home}/{m[3] or ''}", source, source.line_at(m.start()))
            for m in re.finditer(r"\.Map(Get|Post|Put|Patch|Delete)\(\s*" + STRING, code):
                add(m[1], m[3], source, source.line_at(m.start()))
        elif language == "php":
            for m in re.finditer(rf"Route::({VERBS}|any)\(\s*" + STRING + r"\s*,\s*([^\n;]+)", code):
                line = source.line_at(m.start())
                add(m[1], m[3], source, line, _named(project, path, line, re.sub(r"::class", "", m[4]).split(")")[0]))
        elif language == "ruby" and path.endswith("routes.rb"):
            for m in re.finditer(rf"^\s*({VERBS})\s+" + STRING + r"(?:.*?(?:to:|=>)\s*['\"](\w+)#(\w+))?", code, re.M):
                add(m[1], m[3], source, source.line_at(m.start()), next(iter(project.graph.find(m[5])), None) if m[5] else None)
            for m in re.finditer(r"^\s*resources?\s+:(\w+)", code, re.M):
                add("ANY", m[1], source, source.line_at(m.start()))
        elif language == "r":
            for m in re.finditer(rf"(?m)^#[*']\s*@({VERBS})\s+(\S+)", source.text):
                line = source.line_at(m.start(), source.text)
                after = [n for n in project.symbols_in(path) if project.graph.symbols[n].start > line]
                add(m[1], m[2], source, line, min(after, key=lambda n: project.graph.symbols[n].start) if after else None)
    return sorted(set(found), key=lambda r: (r.path, r.method, r.file))


# ---- requests -------------------------------------------------------------------

_BASE = re.compile(r"\b(?:const|let|var)\s+\w*(?:base|url|api|host|prefix|endpoint)\w*\s*(?::\s*\w+\s*)?=\s*[^;\n]*?" + STRING, re.I)
_BASE_FIELD = re.compile(r"\bbaseUR[LI]\s*[:=]\s*[^,;\n]*?" + STRING)
_WITH_VERB = re.compile(r"\w+\(\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]\s*,\s*" + STRING)
_ADDRESS = re.compile(r"([\"'`])((?:https?://[\w.${}:-]+)?(?:/|\$\{)(?:(?!\1)[^\n\\])*)\1")


def _verb(code: str, start: int, end: int) -> str:
    before, after = code[max(0, start - 60) : start], code[end : end + 160]
    called = re.search(rf"\b({VERBS}|del)\s*(?:<[^>]*>)?\(\s*$", before, re.I)
    if called:
        return "DELETE" if called[1].lower() == "del" else called[1].upper()
    wrapped = re.search(rf"\.({VERBS})\b[^;]*\(\s*\{{[^;]*$", code[max(0, start - 500) : start])  # client.post<...>({ url: "/x" })
    if wrapped and re.search(r"\burl\s*:\s*$", before):
        return wrapped[1].upper()
    named = re.match(r"[^;]*?\bmethod\s*:\s*['\"](\w+)", after)
    if named:
        return named[1].upper()
    return "GET" if re.search(r"(EventSource|fetch|useSWR|WebSocket)\(\s*$", before) else ""


def _reaches(url: List[str], loose: bool, method: str, known: List[Tuple[int, Route, List[str]]]) -> Optional[Tuple[int, bool]]:
    """(index of the best fitting route, whether that is certain)."""
    best, score = None, 0
    for index, route, parts in known:
        if method and route.method not in ("ANY", "WS") and method not in route.method:
            continue
        tail = parts[-len(url) :] if loose and len(parts) > len(url) and url else parts
        if len(tail) != len(url):
            continue
        same = sum(a == b != "*" for a, b in zip(tail, url))
        if any(a != b and "*" not in (a, b) for a, b in zip(tail, url)) or not same and tail:
            continue
        if len(tail) < len(parts) and any(a == "*" != b for a, b in zip(tail, url)):
            continue  # a plain word against a placeholder, with the start of the address unknown
        points = same * 10 - sum((a == "*") != (b == "*") for a, b in zip(tail, url)) * 4 - (len(parts) - len(tail)) + (route.method == (method or "GET"))
        if points > score:
            best, score = (index, len(tail) == len(parts) and bool(method)), points
    return best


def requests(project: Project, known: List[Route]) -> Tuple[List[Request], Dict[str, List[Tuple[str, int]]]]:
    """(requests that reach a route of this project, outside hosts and where they are named)."""
    listed = [(i, r, _parts(r.path)) for i, r in enumerate(known)]
    declared = {(r.file, r.line) for r in known}
    found: List[Request] = []
    hosts: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    bases: Dict[str, List[str]] = {}
    for source in project.code:
        if project.is_script(source) and not in_tests(source.path):
            bases[source.path] = [m[2] for pattern in (_BASE, _BASE_FIELD) for m in pattern.finditer(source.code) if m[2].startswith(("/", "http"))]
    shared = [b for group in bases.values() for b in group]
    for source in project.code:
        code = source.text if source.language in ("html", "vue", "svelte") else source.code
        if in_tests(source.path):
            continue
        for m in re.finditer(r"[\"'`(]https?://([\w-]+(?:\.[\w-]+)+)", code):
            if not re.search(r"(^|\.)(example\.(com|org)|w3\.org|localhost|schema\.org|json-schema\.org)$|^127\.|^0\.0", m[1]):
                hosts[m[1]].append((source.path, source.line_at(m.start(), code)))
        script = project.is_script(source)
        if not script and not re.search(r"\b(requests|httpx|aiohttp|http\.Get|reqwest|HttpClient)\b", code) or not known:
            continue
        seen: Set[int] = set()
        tries = [(m.start(2), m.end(3) + 1, m[3], m[1]) for m in _WITH_VERB.finditer(code)] if script else []
        tries += [(m.start(), m.end(), m[2], "") for m in _ADDRESS.finditer(code)]
        for attribute, url in re.findall(r"\b(hx-(?:get|post|put|patch|delete)|action)=[\"'](/[^\"'\s]*)", code) if source.language == "html" else ():
            tries.append((code.index(url), code.index(url) + len(url), url, attribute[3:].upper() if attribute != "action" else "POST"))
        for start, end, url, method in tries:
            line = source.line_at(start, code)
            if start in seen or (source.path, line) in declared:
                continue
            seen.add(start)
            method = method or _verb(code, start, end)
            outside = re.match(r"https?://(?!localhost|127\.|0\.0\.0\.0|\$)[^/]*", url)
            compared = re.search(r"(==|!=|\.(startsWith|includes|endsWith|match|test)\()\s*$", code[max(0, start - 20) : start])
            if outside or compared or not method and not re.search(r"[A-Za-z]", re.sub(r"\$\{[^}]*\}", "", url)):
                continue
            url = re.sub(r"^https?://[^/]*", "", url)
            leading = re.match(r"\$\{[^}]*\}", url)
            rest = url[leading.end() :] if leading else url
            own = bases.get(source.path) or []
            hit = None
            for base in ([""] if not leading else []) + own + [b for b in shared if b not in own]:
                hit = _reaches(_parts(re.sub(r"^https?://[^/]*", "", base) + "/" + rest), False, method, listed)
                if hit:
                    break
            if not hit and (rest.startswith("/") and len(rest) > 2):
                hit = _reaches(_parts(rest), True, method, listed)
                hit = (hit[0], False) if hit else None
            if hit:
                found.append(Request(method or known[hit[0]].method, url or "/", source.path, line, project.around(source.path, line), hit[0], hit[1]))
    return found, dict(hosts)


# ---- what the user does -----------------------------------------------------------


def _label(code: str, at: int) -> str:
    """What a person would call the element whose attribute is at `at`. A form goes by the name of its button."""
    if re.match(r"(on|@|\()\s*submit", code[at : at + 10], re.I):
        button = re.search(r"type=[\"']submit[\"']", code[at : at + 6_000])
        if button:
            at += button.start()
    start = max(code.rfind("<", 0, at), 0)
    while start and not re.match(r"<[A-Za-z]", code[start : start + 2]):  # `a < b` inside an attribute
        start = code.rfind("<", 0, start)
    tag = re.match(r"<([\w.-]+)", code[start:])
    end = start
    while end < min(len(code), start + 3_000):
        if code[end] == "{":
            end = closing(code, end)
        elif code[end] == ">" and code[end - 1] != "=":
            break
        end += 1
    inside = code[start:end]
    text = re.sub(r"\{[^{}]*\}|<[^>]*>", " ", code[end + 1 : end + 200].split("</")[0]) if code[end - 1 : end] != "/" else ""
    choices = re.findall(r"[?:]\s*['\"`]([^'\"`{}$]{2,40})['\"`]", code[end + 1 : end + 300].split("</")[0])  # the last is usually the calm state
    named = re.search(r"\b(?:aria-label|label|title|placeholder|value)=(?:\{)?[\"'`]([^\"'`{}]{2,60})", inside)
    words = " ".join(text.split())
    if re.search(r"[A-Za-z]{2}", words) and len(words) < 60 and not re.search(r"[=;{}()]", words):
        return words
    return named[1] if named else choices[-1] if choices else {"form": "Send the form", "input": "Type in the field", "div": "The page"}.get(tag[1] if tag else "div", f"the {tag[1] if tag else ''} element")


def events(project: Project) -> List[Event]:
    found = []
    for source in project.code:
        if not project.is_script(source) or in_tests(source.path):
            continue
        code = source.text if source.language in ("html", "vue", "svelte") else source.code
        spots = []
        for m in re.finditer(r"\bon([A-Z]\w+)=\{", code):
            end = closing(code, m.end() - 1)
            spots.append((m.start(), m[1].lower(), code[m.end() : end], True))
        for m in re.finditer(r"(?:\bon|@|v-on:|\(|\bon:)(click|submit|change|input|keydown|keyup)(?:\.\w+)*\)?=[\"'{]([^\"'}]+)", code):
            spots.append((m.start(), m[1], m[2], True))
        for m in re.finditer(r"([\w$.]+|\))\.addEventListener\(\s*['\"](\w+)['\"]\s*,\s*([^\n]+)", code):
            spots.append((m.start(), m[2], m[3].rstrip(");"), False))
        for at, event, text, element in spots:
            if event not in ("click", "submit", "change", "input", "drop", "keydown", "select", "doubleclick", "press", "changetext"):
                continue
            line, handlers = source.line_at(at, code), []
            called = re.findall(r"(?:([\w$]+)\??\.)?([\w$]+)\s*(?:[(),]|$)", text.strip())
            for receiver, name in called:
                node, _ = project.graph._resolve(source.path, project.around(source.path, line), Reference(-1, name, receiver, "call", line))
                if node is not None and node not in handlers:
                    handlers.append(node)
            if handlers:
                found.append(Event(event, _label(code, at) if element else "the page", source.path, line, handlers))
    return found


# ---- data -----------------------------------------------------------------------

_SQL = re.compile(r"\b(FROM|JOIN|INTO|UPDATE|CREATE TABLE(?: IF NOT EXISTS)?|DELETE FROM)\s+[\"`\[]?((?:\w+\.)?[A-Za-z_]\w*)")
_MODELS = {
    "python": r"class\s+(\w+)\((?:[^)]*\b(?:Base|DeclarativeBase|db\.Model|models\.Model|Document|table\s*=\s*True)\b[^)]*)\)\s*:",
    "java": r"@Entity\b[\s\S]{0,300}?class\s+(\w+)", "kotlin": r"@Entity\b[\s\S]{0,300}?class\s+(\w+)",
    "typescript": r"@Entity\([\s\S]{0,300}?class\s+(\w+)", "ruby": r"class\s+(\w+)\s*<\s*(?:ApplicationRecord|ActiveRecord::Base)",
    "php": r"class\s+(\w+)\s+extends\s+(?:Model|Authenticatable)\b", "csharp": r"DbSet<(\w+)>",
}  # fmt: skip


def tables(project: Project) -> List[Table]:
    made: Dict[str, Tuple[str, str, int]] = {}  # name -> (kind, file, line)
    uses: Dict[str, List[Tuple[int, int, str]]] = defaultdict(list)
    models: Dict[str, int] = {}
    for source in project.sources.values():
        if in_tests(source.path):
            continue
        sql = source.path.endswith((".sql", ".prisma"))
        if not sql and source.path not in project.graph.facts:
            continue
        code = source.code.upper() if source.path.endswith(".sql") else source.code
        for m in _SQL.finditer(code):
            name, line = source.code[m.start(2) : m.end(2)].split(".")[-1].lower(), source.line_at(m.start())
            if m[1].startswith("CREATE"):
                if name not in made:
                    made[name] = ("table", source.path, line)
            elif not sql and (m[1] != "UPDATE" or re.match(r"[\"`\]]?\s+SET\b", code[m.end() :])):
                around = code[max(0, m.start() - 400) : m.end() + 40]
                if m[1] in ("INTO", "UPDATE", "DELETE FROM") or re.search(r"\b(SELECT|DELETE)\b", around):
                    reads = m[1] in ("FROM", "JOIN") and not re.search(r"DELETE\s+$", around[:-40][-12:])
                    uses[name].append((project.around(source.path, line), line, "reads" if reads else "writes"))
        if "prisma." in code and project.is_script(source):
            for m in re.finditer(r"\bprisma\.(\w+)\.(\w+)\(", source.code):
                line = source.line_at(m.start())
                uses[m[1].lower()].append((project.around(source.path, line), line, "reads" if re.match(r"find|count|aggregate|groupBy", m[2]) else "writes"))
        if source.path.endswith(".prisma"):
            for m in re.finditer(r"(?m)^model\s+(\w+)\s*\{", source.code):
                made[m[1].lower()] = ("model", source.path, source.line_at(m.start()))
        language = "typescript" if source.language == "tsx" else source.language
        found = [(m[1], m.start(1)) for m in re.finditer(_MODELS[language], source.code)] if language in _MODELS else []
        found += [(m[1], m.start(1)) for m in re.finditer(r"mongoose\.model(?:<[^>]*>)?\(\s*['\"](\w+)", source.code)]
        for name, at in found:
            if language == "python" and name in ("Base", "Model"):
                continue
            node = next((n for n in project.graph.by_name.get(name, ()) if project.graph.symbols[n].kind == "class"), None)
            path = project.graph.files[node] if node is not None else source.path
            made[name.lower()] = ("model", path, project.graph.symbols[node].start if node is not None else source.line_at(at))
            if node is not None:
                models[name.lower()] = node
    for name, node in models.items():
        for edge in project.graph.into.get(node, ()):
            if edge.kind != "inherit" and not in_tests(project.graph.files[edge.target]):
                uses[name].append((edge.target, edge.line, "uses"))
    result = []
    for name, (kind, path, line) in made.items():
        if kind == "table" and not uses.get(name) and any(name in (f"{m}s", f"{m}es", f"{m[:-1]}ies", m) for m in models):
            continue  # the table behind a model that is already listed
        label = project.graph.symbols[models[name]].name if name in models else name
        result.append(Table(label, kind, path, line, sorted(set(uses.get(name, ())))))
    return sorted(result, key=lambda t: (-len(t.uses), t.name))


# ---- from a click to the database ---------------------------------------------------


class Step(NamedTuple):
    kind: str  # click, function, request, route, table
    name: str
    file: str
    line: int
    sure: bool
    detail: str = ""


class Wiring:
    def __init__(self, project: Project):
        self.project = project
        self.routes = routes(project)
        self.requests, self.hosts = requests(project, self.routes)
        self.events = events(project)
        self.tables = tables(project)
        self._sent: Dict[int, List[int]] = defaultdict(list)
        for i, r in enumerate(self.requests):
            self._sent[r.sender].append(i)
        self._touched: Dict[int, List[Tuple[int, int, str]]] = defaultdict(list)
        for i, table in enumerate(self.tables):
            for node, line, how in table.uses:
                self._touched[node].append((i, line, how))

    def _mutations(self, node: int) -> Iterator[int]:
        """React Query keeps the real call elsewhere: `const save = useMutation({ mutationFn: api.save })`, then `save.mutate()`."""
        graph, path, symbol = self.project.graph, self.project.graph.files[node], self.project.graph.symbols[node]
        source = self.project.sources[path]
        if not symbol or "useMutation(" not in source.code:
            return
        text = "\n".join(source.code_lines[symbol.start - 1 : symbol.end])
        for name in re.findall(r"\b(\w+)\.mutate(?:Async)?\b", text):
            made = re.search(rf"\b{name}\s*=\s*useMutation\(", source.code)
            inside = source.code[made.end() : closing(source.code, made.end() - 1)] if made else ""
            called = re.search(r"\bmutationFn\s*:\s*([\s\S]{1,400})", inside)
            line = source.line_at(made.start()) if made else 0
            for receiver, function in re.findall(r"(?:([\w$]+)\.)?([\w$]+)\s*[(,}]", called[1]) if called else ():
                found, _ = graph._resolve(path, self.project.around(path, line), Reference(-1, function, receiver, "call", line))
                if found is not None:
                    yield found
                    break

    def _next(self, node: int, lines: Optional[Tuple[int, int]] = None) -> Iterator[Tuple[tuple, int]]:
        """What happens after `node`: (how, next node). `lines` limits it to a function written in place."""
        within = (lambda line: lines[0] <= line <= lines[1]) if lines else (lambda line: True)
        for i in self._sent.get(node, ()):
            if within(self.requests[i].line):
                yield ("request", i), self.routes[self.requests[i].route].handler
        for after in self._mutations(node):
            yield ("call", True, 0), after
        edges = sorted(self.project.graph.out.get(node, ()), key=lambda e: (not e.certain, e.line))
        guards = self.guards(node)
        for edge in edges:
            symbol = self.project.graph.symbols[edge.target]
            if symbol and symbol.name in guards:
                continue
            if symbol and symbol.kind in ("function", "method") and within(edge.line) and not in_tests(self.project.graph.files[edge.target]):
                yield ("call", edge.certain, edge.line), edge.target
            elif symbol and symbol.kind == "class" and edge.kind == "call" and within(edge.line):
                for name in ("__init__", "constructor"):
                    if name in self.project.graph._members[edge.target]:
                        yield ("call", edge.certain, edge.line), self.project.graph._members[edge.target][name]

    def guards(self, node: int) -> List[str]:
        """What FastAPI runs before a route, such as checking who is signed in."""
        return re.findall(r"\bDepends\(\s*(?:\w+\.)*(\w+)", self.project.head(node)) if self.project.graph.symbols[node] else []

    def _trace(self, start: int, lines=None, depth: int = 14) -> Tuple[List[Tuple[tuple, int]], Optional[Tuple[int, int, str]]]:
        """(the shortest way that gets furthest, the table at its end). Reaching a table beats reaching a route."""
        came: Dict[int, Tuple[Optional[int], tuple]] = {start: (None, ("start",))}
        queue, crossed, furthest, table = deque([(start, 0)]), {start: 0}, start, None
        while queue and len(came) < 1_500:
            node, far = queue.popleft()
            limits = lines if node == start else None
            if came[node][1][0] == "request":
                limits = self.routes[self.requests[came[node][1][1]].route].lines
            touched = [t for t in self._touched.get(node, ()) if not limits or limits[0] <= t[1] <= limits[1]]
            if touched and (table is None or crossed[node] > crossed[furthest]):
                furthest, table = node, touched[0]
                if crossed[node] or not any(self._sent.values()):
                    break
            elif table is None and crossed[node] > crossed[furthest]:
                furthest = node
            if far >= depth:
                continue
            for how, after in self._next(node, limits):
                if after not in came:
                    came[after] = (node, how)
                    crossed[after] = crossed[node] + (how[0] == "request")
                    queue.append((after, far + 1))
        way, node = [], furthest
        while node is not None:
            before, how = came[node]
            way.append((how, node))
            node = before
        return way[::-1], table

    def _steps(self, way, table) -> List[Step]:
        graph, steps = self.project.graph, []
        for how, node in way:
            symbol, path = graph.symbols[node], graph.files[node]
            name = graph.label(node).split(" (")[0]
            if how[0] == "request":
                request = self.requests[how[1]]
                route = self.routes[request.route]
                steps.append(Step("request", f"{request.method} {route.path}", request.file, request.line, request.sure, "The browser sends a request to the server"))
                steps.append(self._route_step(route, node))
            else:
                steps.append(Step("function", name, path, symbol.start if symbol else 1, how[0] == "start" or how[1], self.project.about(node)))
        if table:
            index, line, does = table
            found = self.tables[index]
            steps.append(Step("table", found.name, steps[-1].file, line, True, {"reads": "Reads from", "writes": "Writes to"}.get(does, "Uses") + f" the {found.name} {found.kind}"))
        return steps

    def _route_step(self, route: Route, node: int) -> Step:
        symbol, first = self.project.graph.symbols[node], ", ".join(self.guards(node))
        name = self.project.graph.label(node).split(" (")[0] if symbol else f"{route.method} {route.path}"
        about = self.project.about(node) if symbol else ""
        return Step("route", name, route.file, route.line, True, " ".join(x for x in (about or f"Answers {route.method} {route.path}.", f"Runs first: {first}." if first else "") if x))

    def _starts(self) -> List[dict]:
        """What a program does first, in order, for projects that are run rather than visited."""
        graph, found = self.project.graph, []
        for source in self.project.code:
            begins = STARTS.get(source.language)
            m = re.search(begins, source.code, re.M) if begins and not in_tests(source.path) else None
            if not m:
                continue
            line = source.line_at(m.end())
            node = self.project.around(source.path, line)
            edges = [e for e in graph.out.get(node, ()) if graph.symbols[e.target] and graph.symbols[e.target].kind in ("function", "method", "class") and e.kind == "call"]
            edges = [e for e in edges if graph.symbols[node] or e.line >= line]
            if edges:
                name = graph.label(node).split(" (")[0]
                steps = [Step("start", name, source.path, line, True, self.project.about(node) or "Where the program begins.")]
                for edge in sorted(edges, key=lambda e: e.line)[:10]:
                    symbol = graph.symbols[edge.target]
                    steps.append(Step("function", graph.label(edge.target).split(" (")[0], graph.files[edge.target], symbol.start, edge.certain, self.project.about(edge.target)))
                found.append({"title": f"Start {source.name}", "start": "run", "steps": [s._asdict() for s in steps], "worth": 0 if _HELPER.search(source.path) else 1})
        return found

    def flows(self, limit: int = 60) -> List[dict]:
        """What happens after each thing a person can do, best traced first."""
        found, seen = [], set()
        for event in self.events:
            best: List[Step] = []
            for handler in event.handlers:
                steps = self._steps(*self._trace(handler))
                if _worth(steps) > _worth(best):
                    best = steps
            key = (event.label, tuple((s.kind, s.name) for s in best))
            if len(best) < 2 and not _worth(best) or key in seen:
                continue
            seen.add(key)
            click = Step("click", event.label, event.file, event.line, True, f"on{event.event}")
            found.append({"title": event.label, "start": event.event, "steps": [click._asdict(), *(s._asdict() for s in best)], "worth": _worth(best)})
        reached = {(s["file"], s["line"]) for f in found for s in f["steps"] if s["kind"] == "route"}
        for route in self.routes:
            if (route.file, route.line) in reached:
                continue
            steps = self._steps(*self._trace(route.handler, route.lines))
            name = f"{route.method} {route.path}"
            first = self._route_step(route, route.handler)
            found.append({"title": name, "start": "request", "steps": [first._asdict(), *(s._asdict() for s in steps[1:])], "worth": _worth(steps)})
        found += self._starts()
        found.sort(key=lambda f: (-f["worth"], len(f["steps"])))
        return [{k: v for k, v in f.items() if k != "worth"} | {"complete": f["worth"] >= 3} for f in found[:limit]]


_HELPER = re.compile(r"(^|/)(scripts?|tools?|evals?|bench\w*|examples?|docs?|hack|ci|\.github)/", re.I)


def _worth(steps: List[Step]) -> int:
    kinds = {s.kind for s in steps}
    return 2 * ("table" in kinds) + ("request" in kinds)
