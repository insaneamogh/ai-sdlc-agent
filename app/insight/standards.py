"""How this codebase is written, measured. The same questions can be asked of an older version, to see what has changed."""

import posixpath
import re
from collections import Counter, defaultdict
from statistics import median
from typing import Dict, List, NamedTuple, Optional, Tuple

from app.insight.map import language_name
from app.insight.project import Project, in_tests
from app.insight.source import SCRIPT, Source, statements

CASES = {
    "snake_case": r"_*[a-z][a-z0-9]*(_[a-z0-9]+)*_*", "camelCase": r"_*[a-z][a-z0-9]*([A-Z][a-zA-Z0-9]*)+", "PascalCase": r"_*[A-Z][a-z0-9]+([A-Z][a-zA-Z0-9]*)*",
    "kebab-case": r"[a-z0-9]+(-[a-z0-9]+)+", "dotted.case": r"[a-z][\w]*(\.[\w]+)+",
}  # fmt: skip


class Habit(NamedTuple):
    id: str
    title: str
    rule: str  # what someone who joins should do
    share: Optional[int]  # percent of places that do it this way
    basis: str
    exceptions: Tuple[str, ...] = ()


def _case(name: str) -> str:
    return next((case for case, pattern in CASES.items() if re.fullmatch(pattern, name)), "")


def _most(counts: Counter) -> Tuple[str, int, int]:
    """(the most common, its percent, how many were counted)."""
    total = sum(counts.values())
    name, n = counts.most_common(1)[0] if total else ("", 0)
    return name, round(100 * n / total) if total else 0, total


def numbers(project: Project) -> Dict[str, float]:
    """Figures that can be compared between two versions of a project."""
    code = [s for s in project.code if not in_tests(s.path) and not project.by_tool(s) and s.language != "html"]
    lines = sum(1 for s in code for x in s.lines if x.strip()) or 1
    lengths = [f.end - f.start + 1 for s in code for f in s.functions if f.name]
    remarks = sum(c.end - c.start + 1 for s in code for c in s.comments)
    python = [f for s in code if s.language == "python" for f in _typed(s)]
    documented = [bool(project.about(n)) for s in code[:400] for n in project.symbols_in(s.path) if project.graph.symbols[n].kind in ("function", "class")]
    broad = sum(len(re.findall(r"(?m)^\s*except(\s+\(?(Base)?Exception\b[^:]*)?\s*:|\bcatch\s*(\([^)]*\))?\s*\{", s.bare)) for s in code)
    tests = sum(1 for s in project.code if in_tests(s.path) for x in s.lines if x.strip())
    return {
        "files": len(code), "lines": lines, "function_median": median(lengths) if lengths else 0, "function_long": round(100 * sum(n > 60 for n in lengths) / len(lengths), 1) if lengths else 0,
        "comments": round(100 * remarks / lines, 1), "documented": round(100 * sum(documented) / len(documented)) if documented else 0,
        "typed": round(100 * sum(python) / len(python)) if python else -1, "catch_all": round(1000 * broad / lines, 1), "tests": round(100 * tests / lines),
    }  # fmt: skip


LABELS = {
    "files": ("Code files", ""), "lines": ("Lines of code", ""), "function_median": ("Typical function", " lines"), "function_long": ("Functions over 60 lines", "%"),
    "comments": ("Comment lines per 100 lines of code", ""), "documented": ("Functions and classes with a description", "%"), "typed": ("Python functions with types", "%"),
    "catch_all": ("Catch-all error handlers per 1,000 lines", ""), "tests": ("Test lines per 100 lines of code", ""), "slop": ("Slop findings per 1,000 lines", ""),
}  # fmt: skip


def _typed(source: Source) -> List[bool]:
    found = []
    for function in source.functions:
        node = function.node.child_by_field_name("parameters")
        names = [c for c in node.named_children if source.of(c).lstrip("*").split(":")[0].split("=")[0].strip() not in ("self", "cls")] if node else []
        found.append(bool(function.node.child_by_field_name("return_type")) or bool(names) and all(c.type.startswith("typed") for c in names))
    return found


def habits(project: Project) -> List[Habit]:
    code = [s for s in project.code if not in_tests(s.path) and not project.by_tool(s) and s.language != "html"]
    if not code:
        return []
    found: List[Habit] = []
    main, _ = Counter({name: sum(len(s.lines) for s in code if language_name(s.path) == name) for name in {language_name(s.path) for s in code}}).most_common(1)[0]
    group = [s for s in code if language_name(s.path) == main]

    indents: Counter = Counter()
    odd = defaultdict(list)
    for source in group:
        steps = Counter()
        before = 0
        for line in source.lines:
            if line.strip():
                lead = line[: len(line) - len(line.lstrip())]
                if lead.startswith("\t"):
                    steps["tabs"] += 1
                elif len(lead) > before and len(lead) - before in (2, 4, 8):
                    steps[f"{len(lead) - before} spaces"] += 1
                before = len(lead)
        if steps:
            style = steps.most_common(1)[0][0]
            indents[style] += 1
            odd[style].append(source.path)
    style, share, total = _most(indents)
    if style:
        found.append(Habit("indent", "Indentation", f"Indent {main} with {style}.", share, f"{total} files", tuple(p for k, v in odd.items() if k != style for p in v)[:5]))

    widths = sorted(len(x) for s in group for x in s.lines if x.strip())
    if widths:
        limit = next((n for n in (80, 88, 100, 120, 140, 160) if widths[int(len(widths) * 0.99)] <= n), 0)
        if limit:
            found.append(Habit("width", "Line length", f"Keep lines within {limit} characters.", round(100 * sum(w <= limit for w in widths) / len(widths)), f"{len(widths):,} lines"))

    for languages, title in (({"python"}, "Python"), (SCRIPT | {"vue", "svelte"}, "JavaScript and TypeScript"), ({"go"}, "Go"), ({"rust"}, "Rust"), ({"java", "kotlin", "csharp"}, "Java, Kotlin and C#"), ({"c", "cpp"}, "C and C++"), ({"r"}, "R"), ({"ruby"}, "Ruby"), ({"php"}, "PHP")):
        some = [s for s in code if s.language in languages]
        functions, classes, files, where = Counter(), Counter(), Counter(), defaultdict(list)
        for source in some:
            for node in project.symbols_in(source.path):
                symbol = project.graph.symbols[node]
                case = _case(symbol.name)
                if symbol.kind in ("function", "method") and not symbol.name.startswith("__"):
                    parent = project.graph.parent(node)
                    if languages & SCRIPT and symbol.name[:1].isupper() or parent is not None and project.graph.symbols[parent].name == symbol.name:
                        continue  # a component or a constructor
                    if case and re.search(r"[A-Z_]", symbol.name.strip("_")):  # one lowercase word fits every style
                        functions[case] += 1
                        where[case].append(f"{source.path}:{symbol.start} {symbol.name}")
                elif symbol.kind in ("class", "interface") and case:
                    classes[case] += 1
            stem = source.name.split(".")[0]
            if _case(stem) and not (stem.islower() and stem.isalpha()):
                files[_case(stem)] += 1
        case, share, total = _most(functions)
        if total >= 5:
            found.append(Habit(f"functions-{title}", f"Function names in {title}", f"Name functions in {case}.", share, f"{total} names", tuple(x for k, v in where.items() if k != case for x in v)[:5]))
        case, share, total = _most(files)
        if total >= 5 and share >= 60:
            found.append(Habit(f"files-{title}", f"File names in {title}", f"Name files in {case}.", share, f"{total} files"))

    for languages, title in (({"python"}, "Python"), (SCRIPT, "JavaScript and TypeScript")):
        quotes: Counter = Counter()
        for source in code:
            if source.language in languages:
                quotes["double"] += len(re.findall(r'(?<![\w"\'\\=])"(?:[^"\n\'\\]){1,80}"(?!")', source.code))
                quotes["single"] += len(re.findall(r"(?<![\w\"'\\=])'(?:[^'\n\"\\]){1,80}'(?!')", source.code))
        kind, share, total = _most(quotes)
        if total >= 20:
            found.append(Habit(f"quotes-{title}", f"Quotes in {title}", f"Write text in {kind} quotes.", share, f"{total:,} texts"))
    scripts = [s for s in code if s.language in SCRIPT]
    if scripts:
        ends = Counter("with" if x.rstrip().endswith(";") else "without" for s in scripts for x in s.code_lines if re.search(r"^\s*(const|let|import|return)\b.*[\w)'\";]\s*$", x))
        kind, share, total = _most(ends)
        if total >= 20:
            found.append(Habit("semicolons", "Semicolons", f"End statements {kind} a semicolon.", share, f"{total:,} lines"))

    typed = [t for s in code if s.language == "python" for t in _typed(s)]
    if len(typed) >= 5:
        share = round(100 * sum(typed) / len(typed))
        found.append(Habit("types", "Types in Python", "Give parameters and results a type." if share >= 50 else "Types are optional here. Most functions have none.", share if share >= 50 else 100 - share, f"{len(typed)} functions"))
    about = [(project.about(n), project.graph.label(n)) for s in code[:400] for n in project.symbols_in(s.path) if project.graph.symbols[n].kind in ("function", "class") and not project.graph.symbols[n].name.startswith("_")]
    if len(about) >= 5:
        share = round(100 * sum(bool(a) for a, _ in about) / len(about))
        found.append(Habit("docs", "Descriptions", "Start a public function or class with a sentence on what it does." if share >= 50 else "Names carry the meaning. Descriptions are kept for what is not obvious.", share if share >= 50 else 100 - share, f"{len(about)} functions and classes"))
    lengths = [(f.end - f.start + 1) for s in code for f in s.functions if f.name]
    if len(lengths) >= 5:
        lengths.sort()
        usual = lengths[int(len(lengths) * 0.9)]
        found.append(Habit("size", "Size of a function", f"Keep a function under about {max(10, round(usual / 10) * 10)} lines. Half of them have at most {round(median(lengths))}.", 90, f"{len(lengths)} functions"))
    relative = Counter()
    for source in code:
        for item, files in project.graph.imports.get(source.path, ()):
            if files and source.language in ("python", *SCRIPT):
                relative["relative" if item.module.startswith(".") else "absolute"] += 1
    kind, share, total = _most(relative)
    if total >= 5:
        found.append(Habit("imports", "Imports inside the project", f"Use {kind} paths, such as `{_example(project, kind)}`.", share, f"{total} imports"))

    tests = [s for s in project.code if in_tests(s.path)]
    if tests:
        folders = Counter(next((f for f in s.path.split("/")[:-1] if f.lower() in ("tests", "test", "__tests__", "spec", "e2e")), "") for s in tests)
        folder, share, total = _most(folders)
        frameworks = Counter(name for s in tests for name, pattern in {"pytest": r"\bimport pytest|^def test_", "unittest": r"unittest\.TestCase", "Vitest": r"from ['\"]vitest", "Jest": r"\bjest\.|@jest", "Playwright": r"@playwright/test", "Go testing": r"\*testing\.T", "JUnit": r"org\.junit", "testthat": r"test_that\("}.items() if re.search(pattern, s.text, re.M))
        place = f"Put tests in `{folder}/`" if folder else "Put tests next to the code they check"
        using = f" and write them with {frameworks.most_common(1)[0][0]}" if frameworks else ""
        found.append(Habit("tests", "Tests", f"{place}{using}.", share, f"{total} test files"))
    return found


def _example(project: Project, kind: str) -> str:
    for path, items in project.graph.imports.items():
        for item, files in items:
            if files and not in_tests(path) and item.module.startswith(".") == (kind == "relative") and item.module.strip("."):
                return item.module
    return ""


def examples(project: Project, limit: int = 3) -> List[dict]:
    """Functions that show the house style: documented, used from several places, and short enough to read at once."""
    best = []
    for source in project.code:
        if in_tests(source.path) or project.by_tool(source) or source.language == "html":
            continue
        for function in source.functions:
            size, body = function.end - function.start + 1, statements(function.body)
            node = project.around(source.path, function.start)
            if not 6 <= size <= 28 or len(body) < 3 or not function.name or project.graph.symbols[node] is None:
                continue
            users = len({project.graph.files[e.target] for e in project.graph.into.get(node, ()) if not in_tests(project.graph.files[e.target])})
            if project.about(node) and users:
                best.append((min(users, 4), -abs(size - 14), source.path, function))
    best.sort(key=lambda b: (-b[0], -b[1], b[2]))
    chosen, seen = [], set()
    for _, _, path, function in best:
        if path not in seen and len(chosen) < limit:
            seen.add(path)
            text = "\n".join(project.sources[path].lines[function.start - 1 : function.end])
            chosen.append({"file": path, "line": function.start, "name": function.name, "code": text, "language": posixpath.splitext(path)[1].lstrip(".")})
    return chosen


def compare(before: Dict[str, float], now: Dict[str, float]) -> List[dict]:
    return [{"id": k, "title": LABELS[k][0], "unit": LABELS[k][1], "before": before[k], "now": now[k]} for k in LABELS if k in before and k in now and not (before[k] == now[k] == -1)]
