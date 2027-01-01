"""The computed checks: both versions of a function on the same inputs, the solver, data flow, callers, and where they are used."""

import json
import subprocess

import httpx
import pytest

from app.config import Settings
from app.errors import SDLCError
from app.proof import check, gate, strength
from app.proof.flow import follow
from app.proof.ir import lower
from app.services import git_hosts
from bench.rewrite import rewrite


def one(path, before, after, name=None):
    rows = check.check({path: before}, {path: after})["functions"]
    return next(r for r in rows if name is None or r["name"] == name)


# An off-by-one in every language that is read, each in its own way of writing it.
LANGUAGES = [
    ("a.py", "def f(n: int) -> int:\n    return 1 if n >= 18 else 0\n", ">= 18", "> 18"),
    ("a.js", "function f(n) { return n >= 18 ? 1 : 0; }\n", ">= 18", "> 18"),
    ("a.ts", "export const f = (n: number): number => (n >= 18 ? 1 : 0);\n", ">= 18", "> 18"),
    ("a.go", "package a\nfunc F(n int) int {\n\tif n >= 18 {\n\t\treturn 1\n\t}\n\treturn 0\n}\n", ">= 18", "> 18"),
    ("A.java", "class A { int f(int n) { return n >= 18 ? 1 : 0; } }\n", ">= 18", "> 18"),
    ("a.rs", "fn f(n: i32) -> i32 { if n >= 18 { 1 } else { 0 } }\n", ">= 18", "> 18"),
    ("a.cpp", "int f(int n) { return n >= 18 ? 1 : 0; }\n", ">= 18", "> 18"),
    ("a.c", "int f(int n) { if (n >= 18) return 1; return 0; }\n", ">= 18", "> 18"),
    ("A.cs", "class A { int F(int n) { return n >= 18 ? 1 : 0; } }\n", ">= 18", "> 18"),
    ("a.php", "<?php\nfunction f(int $n): int { return $n >= 18 ? 1 : 0; }\n", ">= 18", "> 18"),
    ("a.rb", "def f(n)\n  n >= 18 ? 1 : 0\nend\n", ">= 18", "> 18"),
    ("a.kt", "fun f(n: Int): Int { return if (n >= 18) 1 else 0 }\n", ">= 18", "> 18"),
    ("a.swift", "func f(n: Int) -> Int { if n >= 18 { return 1 }\n return 0 }\n", ">= 18", "> 18"),
    ("a.scala", "object A { def f(n: Int): Int = { if (n >= 18) 1 else 0 } }\n", ">= 18", "> 18"),
    ("a.lua", "function f(n)\n  if n >= 18 then return 1 end\n  return 0\nend\n", ">= 18", "> 18"),
]


@pytest.mark.parametrize("path, code, old, new", LANGUAGES, ids=[x[0] for x in LANGUAGES])
def test_an_off_by_one_is_shown_in_every_language(path, code, old, new):
    row = one(path, code, code.replace(old, new))
    assert row["kind"] == "answer" and "18" in row["given"], row
    assert row["before"].split()[-1] == "1" and row["after"].split()[-1] == "0"


def test_a_removed_check_stops_the_change():
    before = "def f(db, uid: int):\n    user = db.find(uid)\n    if user is None:\n        return False\n    return user.name\n"
    row = one("a.py", before, before.replace("    if user is None:\n        return False\n", ""))
    assert row["blocks"] and row["kind"] == "crash" and any("is missing" in a for a in row["assumed"])


def test_an_endless_loop_stops_the_change():
    before = "def f(n: int) -> int:\n    while n > 0:\n        n -= 2\n    return n\n"
    assert one("a.py", before, before.replace("n > 0", "n != 0"))["kind"] == "endless"


def test_the_solver_proves_and_finds_what_trying_cannot():
    before = "def f(order, vip: bool, n: int):\n    if order.total > 100 and vip:\n        return n * 2\n    return n + 1\n"
    same = "def f(order, vip: bool, n: int):\n    if not vip or order.total <= 100:\n        return 1 + n\n    return n + n\n"
    row = one("a.py", before, same)
    assert (row["kind"], row["level"], row["why"]) == ("same", "proven", "for every input")
    rare = "def f(n: int) -> bool:\n    return n % 1000 == 771\n"
    row = one("a.py", rare, rare.replace("== 771", "== 771 and n != 98771"))
    assert row["kind"] == "answer" and row["given"] == "n = 98771"


@pytest.mark.parametrize("before, after", [
    ("def f(xs):\n    return sorted(xs, key=lambda x: x.a)\n", "def f(xs):\n    return sorted(xs, key=lambda x: x.b)\n"),
    ("def f(a, b):\n    return a + b\n", "def f(a, b):\n    return b + a\n"),  # they may be texts
    ("def f(x):\n    a, e = parse(x[0])\n    return a if e is None else 0\n", "def f(x):\n    a, e = parse(x[1])\n    return a if e is None else 0\n"),
    ("def g(x):\n    return x.n * 2\n\ndef f(xs):\n    return order(xs, key=g)\n", "def g(x):\n    return x.n * 3\n\ndef f(xs):\n    return order(xs, key=g)\n"),
])  # fmt: skip
def test_nothing_is_called_proven_that_is_not(before, after):
    row = one("a.py", before, after, "f")
    assert not (row["kind"] == "same" and row["level"] == "proven")


def test_harmless_rewrites_raise_no_alarm():
    code = "def f(xs: list[int], limit: int) -> int:\n    total = 0\n    for x in xs:\n        if x > limit:\n            total += x\n    return total\n"
    new, done = rewrite("a.py", code)
    assert new != code and len(done) == 2
    assert one("a.py", code, new)["kind"] == "same"


def test_callers_that_no_longer_fit():
    old = "def area(w: int, h: int) -> int:\n    return w * h\n"
    new = "def area(w: int, h: int, unit: str) -> str:\n    return str(w * h) + unit\n"
    use = "from shapes import area\n\ndef show():\n    return area(2, 3)\n"
    other = "def area(x):\n    return x\n"
    found = check.check({"shapes.py": old}, {"shapes.py": new}, lambda: [("shapes.py", new), ("use.py", use)])["callers"]
    assert [(c["file"], c["line"], c["given"], c["takes"]) for c in found] == [("use.py", 4, 2, "takes 3")]
    # Two functions of that name: which one is meant is not known, so nothing is claimed.
    assert not check.check({"shapes.py": old}, {"shapes.py": new}, lambda: [("shapes.py", new), ("use.py", use), ("other.py", other)])["callers"]


def test_outside_data_is_followed_through_files():
    files = {
        "app.py": "from db import run\n\ndef page():\n    name = request.args.get('name')\n    return run(f\"select * from t where n = '{name}'\")\n\ndef safe():\n    n = int(request.args['n'])\n    return run('select * from t where id = ' + str(n))\n",
        "db.py": "def run(sql):\n    return conn.cursor().execute(sql).fetchall()\n",
        "files.js": "function a(req, res) { fs.readFile(req.query.name, done); }\nfunction b(req, res) { if (!ALLOWED.includes(req.query.name)) return; }\n",
    }
    modules = {p: lower(p, t) for p, t in files.items()}
    found = follow(modules, frozenset(), lambda path, line, name: ("db.py", "run") if name == "run" else None)
    assert [(f["title"], f["steps"][0]["file"], f["steps"][-1]["file"]) for f in found] == [("Outside data chooses a file", "files.js", "files.js"), ("Outside data reaches a database query", "app.py", "db.py")]


# ---- in the terminal, and as the last word of an agent ---------------------------------------------------------------


@pytest.fixture
def shop(tmp_path):
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    (tmp_path / "shop.py").write_text("def price(user, total: float) -> float:\n    if user is None:\n        return total\n    return total * user.rate\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    return tmp_path


@pytest.mark.parametrize("text, was, now, name", [  # each of these was once called the same for every input
    ("try:\n    import z3\nexcept ImportError:\n    z3 = None\n\n\ndef f(a: int) -> int:\n    if z3 is None:\n        return 0\n    return a + 1\n", "a + 1", "a + 2", "f"),
    ("limit = 1\n\n\ndef more():\n    global limit\n    limit = 5\n\n\ndef f(a: int) -> int:\n    return 7 if limit == 5 else 0\n", "7", "8", "f"),
    ("class A:\n    @property\n    def size(self):\n        return self.n + 1\n\n    def f(self):\n        return self.size\n", "n + 1", "n + 2", "A.f"),
    ("class A:\n    def go(self):\n        return self.n + 1\n\n    def f(self):\n        self.outside.start()\n        self.start(3)\n        return self.go()\n", "n + 1", "n + 2", "A.f"),
    ("class A:\n    def go(self):\n        return 1\n\n\nclass B:\n    def go(self):\n        return 1\n\n    def f(self):\n        return self.go()\n", "return 1\n\n    def f", "return 2\n\n    def f", "B.f"),
    ("def f(a: str) -> int:\n    if a == 'x7' + str(open('y').read()):\n        return 5\n    return 0\n", "return 5", "return 6", "f"),
])  # fmt: skip
def test_nothing_is_called_the_same_without_a_look_at_the_change(text, was, now, name):
    assert was in text
    row = one("a.py", text, text.replace(was, now, 1), name)
    assert row["kind"] != "same", row


def test_a_made_up_dictionary_does_not_stop_anyone():
    row = one("a.py", "def f(state: dict) -> dict:\n    return {'error': 1}\n", "def f(state: dict) -> dict:\n    return {'error': state['error']}\n")
    assert row["kind"] in ("crash", "answer") and row["level"] == "likely" and not row["blocks"]


def test_a_function_that_moved_is_not_gone():
    before = {"a.py": "def _run(x):\n    return x\n\n\ndef go(x):\n    return _run(x)\n", "b.py": "from a import _run\n\n\ndef more(x):\n    return _run(x)\n"}
    moved = {"a.py": "from new import run as _run\n\n\ndef go(x):\n    return _run(x)\n"}
    look = lambda after: check.check({"a.py": before["a.py"]}, after, lambda: {**before, **after}.items())["callers"]  # noqa: E731
    assert look(moved) == []
    assert len(look({"a.py": "def go(x):\n    return _run(x)\n"})) == 2  # here it really is gone
    elsewhere = {"a.py": "def go(x):\n    return x\n"}
    assert check.check({"a.py": before["a.py"]}, elsewhere, lambda: {**elsewhere, "b.py": before["b.py"].replace("from a", "from other")}.items())["callers"] == []


def test_the_check_command_and_its_exit_codes(shop, capsys):
    assert gate.command(shop, "", "", "text") == 0
    (shop / "shop.py").write_text("def price(user, total: float) -> float:\n    return total * user.rate\n")
    assert gate.command(shop, "", "", "github") == 1
    assert "::error file=shop.py,line=2" in capsys.readouterr().out
    assert gate.command(shop, "", "--output=x", "text") == 2  # an option is not a branch


def test_weak_tests_are_shown(shop):
    (shop / "top.py").write_text("def top(a):\n    return a > 10 and a != 12\n")
    (shop / "test_top.py").write_text("from top import top\nassert top(11)\n")
    found = strength.measure(gate.Change(shop), "python3 test_top.py")
    assert found["tried"] == 5 and 0 < found["noticed"] < 5 and all(m["file"] == "top.py" for m in found["missed"])
    assert (shop / "top.py").read_text().count("a > 10") == 1  # only the copy is broken


# ---- other code hosts -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("url, host", [
    ("https://gitlab.com/group/sub/app/-/merge_requests/12", "gitlab.com"), ("https://dev.azure.com/org/My%20Project/_git/app/pullrequest/7", "dev.azure.com"),
    ("https://gitlab.com.evil.example/a/b/-/merge_requests/1", None), ("https://github.com/a/b/pull/1", None),
])  # fmt: skip
def test_links_of_other_hosts(url, host):
    assert (git_hosts.parse(url) or {}).get("host") == host


@pytest.mark.asyncio
async def test_pull_requests_of_other_hosts():
    def answer(request):
        path = request.url.path
        if path.endswith("/merge_requests/12"):
            assert request.headers["PRIVATE-TOKEN"] == "gl"
            return httpx.Response(200, json={"title": "Faster", "diff_refs": {"base_sha": "a" * 40, "head_sha": "b" * 40}})
        if path.endswith("/pullrequests/7"):
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"title": "Azure", "lastMergeSourceCommit": {"commitId": "c" * 40}, "lastMergeTargetCommit": {"commitId": "d" * 40}})
        if "/mergebases" in path:
            return httpx.Response(200, json={"value": [{"commitId": "e" * 40}]})
        return httpx.Response(203, text="<html>sign in</html>")

    settings, wire = Settings(_env_file=None).model_copy(update={"git_tokens": {"gitlab.com": "gl", "dev.azure.com": "az"}}), httpx.MockTransport(answer)
    found = await git_hosts.describe(git_hosts.parse("https://gitlab.com/g/app/-/merge_requests/12"), settings, wire)
    assert (found["before"], found["after"], found["url"]) == ("a" * 40, "b" * 40, "https://gitlab.com/g/app")
    found = await git_hosts.describe(git_hosts.parse("https://dev.azure.com/org/p/_git/app/pullrequest/7"), settings, wire)
    assert (found["before"], found["after"], found["url"]) == ("e" * 40, "c" * 40, "https://dev.azure.com/org/p/_git/app")
    with pytest.raises(SDLCError, match="Connect Azure DevOps"):
        await git_hosts.whoami("dev.azure.com", "bad", "org", wire)


def test_strange_code_ends_in_time():
    """Objects in a circle, and numbers and texts that double with every round."""
    circle = "def f(a, b, c):\n    a.x, a.y, a.z = b, c, a\n    b.x, b.y, b.z = c, a, b\n    c.x, c.y, c.z = a, b, c\n    return a.n + 1\n"
    grows = "def f(n: int, s: str) -> int:\n    k = 7\n    for _ in range(10_000):\n        k, s = k * k, s + s\n    return k\n"
    for code, old, new in ((circle, "+ 1", "+ 2"), (grows, "k = 7", "k = 9")):
        assert check.check({"a.py": code}, {"a.py": code.replace(old, new)})["seconds"] < 12


def test_what_is_missing_is_not_of_a_kind():
    """From a real commit of requests that was stopped by mistake."""
    before = "def f(jar, new):\n    if not isinstance(jar, Jar):\n        raise ValueError('no')\n    if new:\n        try:\n            jar.update(new)\n        except AttributeError:\n            jar.set(new)\n    return jar\n"
    after = before.replace("        try:\n            jar.update(new)\n        except AttributeError:\n            jar.set(new)\n", "        jar.set_all(new)\n")
    assert not one("a.py", before, after)["blocks"]


def test_deleted_module_with_a_surviving_import(shop):
    source = (shop / "shop.py").read_text()
    use = shop / "use.py"
    use.write_text("from shop import price\nprint(price(None, 3))\n")
    (shop / "shop.py").unlink()
    found = gate.look(gate.Change(shop))
    assert found["totals"]["blocking"] == 1 and found["callers"][0]["file"] == "use.py"
    (shop / "moved.py").write_text(source)
    use.write_text("from moved import price\nprint(price(None, 3))\n")
    assert not gate.look(gate.Change(shop))["callers"]
    (shop / "shop.py").write_text("from moved import price\n")
    use.write_text("from shop import price\nprint(price(None, 3))\n")
    assert not gate.look(gate.Change(shop))["callers"]


@pytest.mark.parametrize("before,after,args,broken", [
    ("x", "y", "x=1", True), ("x", "y", "1", False), ("*, x", "*, y", "x=1", True),
    ("x", "*, x", "1", True), ("x", "x, /", "x=1", True), ("x", "**kwargs", "x=1", False),
    ("x", "y, **kwargs", "x=1", True), ("x", "y=0, **kwargs", "x=1", False),
    ("x", "y", "**values", False), ("x", "y", "other=1", False),
])
def test_python_keyword_callers(before, after, args, broken):
    old, new = [f"def charge({params}):\n    return 1\n" for params in (before, after)]
    use = f"from lib import charge\ndef pay():\n    return charge({args})\n"
    found = check.check({"lib.py": old}, {"lib.py": new}, lambda: [("lib.py", new), ("pay.py", use)])
    assert found["totals"]["blocking"] == int(broken)


def test_only_calls_bound_to_the_import_block():
    old = "def charge(x): return x\n"
    new = "def charge(x, y): return x + y\n"
    use = """from lib import charge
def callback(charge): return charge(1)
def local():
    charge = lambda x: x
    return charge(1)
def outer(charge):
    def inner(): return charge(1)
    return inner()
def real(): return charge(1)
import lib
def qualified(): return lib.charge(1)
def unbound(lib): return lib.charge(1)
"""
    result = check.check({"lib.py": old}, {"lib.py": new}, lambda: [("lib.py", new), ("use.py", use)])
    assert [(c["file"], c["line"]) for c in result["callers"]] == [("use.py", 9), ("use.py", 11)]


@pytest.mark.parametrize("home,use,extra,broken", [
    ("src/lib.py", "from lib import charge\ncharge(1)", {}, True),
    ("backend/app/x.py", "from app.x import charge\ncharge(1)", {}, True),
    ("backend/app/x.py", "import app.x\napp.x.charge(1)", {}, True),
    ("lib.py", "def run():\n    charge(1)\n    from lib import charge", {}, False),
    ("src/lib.py", "from lib import charge\ncharge(1)", {"other/lib.py": "x = 1"}, False),
    ("pkg/core.py", "from pkg import charge\ncharge(1)", {"pkg/__init__.py": "from .core import charge"}, True),
    ("pkg/core.py", "from pkg import charge\ncharge(1)", {"pkg/__init__.py": "from .other import charge"}, False),
    ("lib.py", "def run():\n    from lib import charge\n    return charge(1)", {}, True),
    ("lib.py", "def run():\n    from lib import charge\n    charge = print\n    charge(1)", {}, False),
])
def test_python_imported_callers(home, use, extra, broken):
    old, new = [f"def charge({args}): return x\n" for args in ("x", "x, y")]
    result = check.check({home: old}, {home: new}, lambda: {home: new, "use.py": use, **extra}.items())
    assert [(c["file"], c["takes"]) for c in result["callers"]] == ([("use.py", "takes 2")] if broken else [])


@pytest.mark.parametrize("receiver,base,lines", [
    ("self", "", [3]), ("cls", "", [5, 8]), ("self", "(Other)", []), ("cls", "(Other)", []),
])
def test_python_method_callers(receiver, base, lines):
    decorator = "@classmethod\n    " if receiver == "cls" else ""
    old = f"""class A{base}:
    {decorator}def charge({receiver}, x): return x
    {decorator}def run({receiver}): return {receiver}.charge(1)
    def unrelated(self, other): return other.charge(1)
    @classmethod
    def via_class(cls): return cls.charge(1)
    def rebound(self):
        self = other
        return self.charge(1)
"""
    new = old.replace(", x)", ", x, y)")
    result = check.check({"lib.py": old}, {"lib.py": new}, lambda: [("lib.py", new)])
    assert [(c["line"], c["given"], c["takes"]) for c in result["callers"]] == [(line, 1, "takes 2") for line in lines]
