"""Understanding a codebase: the map, the way from a click to the data, the review and the documents."""

import time

import pytest


def analyse(client, source):
    answer = client.post("/api/v1/insights", json={"source": source})
    assert answer.status_code == 201, answer.text
    path = f"/api/v1/insights/{answer.json()['id']}"
    for _ in range(300):
        record = client.get(path).json()
        if record["status"] != "working":
            assert record["status"] == "done", record["error"]
            return path, client.get(f"{path}/result").json()
        time.sleep(0.1)
    raise AssertionError("the analysis did not end")


def test_the_sample_project_end_to_end(client):
    path, data = analyse(client, {"type": "demo"})
    ways = {f["title"]: [s["name"] for s in f["steps"]] for f in data["flows"] if f["complete"]}
    assert ways["Save note"] == ["Save note", "NoteForm.submit", "saveNote", "POST /api/notes", "add_note", "Notebook.add", "Store.insert_note", "notes"]
    found = {(f["rule"], f["file"], f["line"]) for f in data["findings"]}
    assert {("sql-text", "server/store.py", 27), ("swallowed-error", "server/store.py", 34), ("placeholder", "server/notebook.py", 29), ("unused-import", "server/app.py", 3)} <= found
    assert {"docker", "kubernetes", "balance", "database"} <= {c["id"] for c in data["concepts"]}
    impact = client.get(f"{path}/impact", params={"target": "Store.insert_note"}).json()
    assert {"server/notebook.py", "server/app.py"} <= set(impact["files"])
    file = client.get(f"{path}/file", params={"path": "server/store.py"}).json()
    assert {(i["module"], i["from"]) for i in file["imports"]} == {("os", "language"), ("sqlite3", "language")}
    assert "def add_note" in client.get(f"{path}/context", params={"q": "add_note"}).text
    for name in ("overview", "audit", "standards", "runbook"):
        assert client.get(f"{path}/documents/{name}.md").text.startswith("# ")
    fixes = client.post(f"{path}/fixes.md", json={"ids": [data["findings"][0]["id"]]}).text
    assert "`server/store.py:27`" in fixes and "> 27 |" in fixes and "server/app.py:3" not in fixes
    assert client.post(f"{path}/explain", json={"target": "server/store.py"}).status_code == 409  # no model connected
    assert client.get(f"{path}/file", params={"path": "../../insights.db"}).status_code == 404


@pytest.mark.parametrize("code, name, rules", [
    ("def f(a=[]):\n    a.append(1)\n    return a\n", "snippet.py", {"mutable-default"}),
    ("async function f() {\n  try { await g(); } catch (e) {}\n}\n", "snippet.js", {"swallowed-error"}),
    ("#include <string.h>\nvoid f(char *a, char *b) { strcpy(a, b); }\n", "snippet.c", {"memory-unsafe"}),
    ("fn f() -> i32 {\n    todo!()\n}\n", "snippet.rs", {"todo"}),
    ("x = 1\nassert (x == 2, 'no')\n", "snippet.py", {"assert-tuple"}),
])  # fmt: skip
def test_pasted_code_is_reviewed(client, code, name, rules):
    path, data = analyse(client, {"type": "snippet", "code": code})
    assert client.get(path).json()["name"] == name
    assert [s["status"] for s in data["change"]["steps"]] == ["added"]  # told step by step, like a change
    assert {f["rule"] for f in data["findings"]} == rules


def test_an_analysis_belongs_to_one_person(client):
    path, _ = analyse(client, {"type": "snippet", "code": "x = 1\n"})
    client.post("/api/v1/auth/signup", json={"email": "bob@example.com", "password": "another horse"})
    assert client.get(path).status_code == 404 and client.get(f"{path}/result").status_code == 404


def step(data, path):
    return next(s for s in data["change"]["steps"] if s["file"] == path)


def test_a_change_is_told_in_the_order_it_builds_up(client):
    path, data = analyse(client, {"type": "example"})
    change = data["change"]
    assert [s["file"] for s in change["steps"]] == ["server/store.py", "server/notebook.py", "server/app.py", "web/src/api.js", "web/src/App.jsx"]
    assert {(n["kind"], n["name"]) for n in change["news"]} == {("address", "PUT /api/notes/{note_id}/pin")}
    parts = {p["name"]: p for p in step(data, "server/store.py")["parts"]}
    assert parts["Store.set_pinned"]["status"] == "added" and parts["Store.set_pinned"]["users"] == ["Notebook.pin"]
    assert "Store" not in parts  # only what is inside it changed
    assert data["flows"][change["flows"][0]]["title"] == "Pin" and change["untested"]
    new = {(f["rule"], f["file"]) for f in data["findings"] if f["new"]}
    assert ("swallowed-error", "web/src/App.jsx") in new and ("unused-import", "server/app.py") not in new
    for question in change["questions"]:
        assert len(set(question["options"])) == 3
    assert next(q for q in change["questions"] if "set_pinned" in q["question"])["options"].index("Notebook.pin") == change["questions"][0]["right"]
    assert "## 1. `server/store.py`" in client.get(f"{path}/documents/change.md").text
    assert client.get(path).json()["made_with"] == "Claude"


def test_a_pasted_diff_says_what_behaves_differently(client):
    diff = """--- a/shop/cart.py
+++ b/shop/cart.py
@@ -1,9 +1,10 @@
 LIMIT = 10
-RATE = 2
+RATE = 3
 
-def total(prices, tax):
-    return sum(prices)
+def total(prices, voucher):
+    if not prices:
+        raise EmptyCart()
+    return sum(prices) * RATE
 
 def old():
     return total([1], 2)
 
-def gone():
-    pass
"""
    _, data = analyse(client, {"type": "auto", "text": diff})
    cart = step(data, "shop/cart.py")
    assert cart["notes"] == ["`RATE` goes from `2` to `3`."]
    parts = {p["name"]: p for p in cart["parts"]}
    said = " ".join(parts["total"]["said"])
    assert "Takes `voucher` now." in said and "No longer takes `tax`" in said and "`not prices`" in said and "stop with `EmptyCart`" in said
    assert parts["gone"]["status"] == "removed" and "old" not in parts


def test_a_project_is_compared_with_its_older_self(tmp_path):
    from app.insight.worker import analyse as run

    for side, text in (("old", "def f():\n    return 1\n"), ("now", 'def f() -> int:\n    """One."""\n    return 1\n')):
        (tmp_path / side).mkdir()
        (tmp_path / side / "a.py").write_text(text)
    result, _ = run(tmp_path / "now", ["a.py"], past=(tmp_path / "old", ["a.py"]))
    typed = next(c for c in result["standards"]["change"] if c["id"] == "typed")
    assert (typed["before"], typed["now"], result["change"]) == (0, 100, None)


def test_what_was_removed_but_is_still_used(client, tmp_path):
    from app.insight.worker import analyse as run

    for side, text in (("a", "def load(): pass\ndef keep(): pass\n"), ("b", "def keep(): pass\n")):
        (tmp_path / side).mkdir()
        (tmp_path / side / "lib.py").write_text(text)
        (tmp_path / side / "use.py").write_text("from lib import load\n\n\ndef go():\n    load()\n")
    files = ["lib.py", "use.py"]
    result, _ = run(tmp_path / "b", files, before=(tmp_path / "a", files))
    assert step(result, "lib.py")["left_behind"] == [{"name": "load", "file": "use.py", "line": 1}]


@pytest.mark.parametrize("text, kind", [
    ("https://github.com/a/b/pull/12/files", {"slug": "a/b", "pull": "12"}), ("a/b#12", {"slug": "a/b", "pull": "12"}),
    ("https://github.com/a/b/commit/0123456789", {"slug": "a/b", "commit": "0123456789"}),
    ("https://gitlab.com/g/s/b/-/commit/0123456789", {"slug": "g/s/b", "commit": "0123456789"}),
    ("https://github.com/a/b/compare/main...x/y", {"slug": "a/b", "base": "main", "head": "x/y"}),
    ("https://github.com/a/b", None), ("http://github.com/a/b/pull/1", None),
])  # fmt: skip
def test_links_to_changes(text, kind):
    from app.insight.versions import parse_change

    found = parse_change(text)
    assert found is None if kind is None else {k: v for k, v in found.items() if k != "url"} == kind


def test_what_cannot_be_recognised_is_refused(client):
    for text in ("", "hello there"):
        assert client.post("/api/v1/insights", json={"source": {"type": "auto", "text": text}}).status_code == 400


STORY = {
    "headline": "Notes can be pinned.", "story": "A mark in the database.", "watch": [], "questions": [],
    "steps": [{"file": "server/store.py", "what": "Keeps the mark.", "why": "It has to last."}],
}  # fmt: skip


def test_the_model_tells_the_story_and_a_wrong_file_is_sent_back(client, model_server):
    model_server.replies.append("ok")  # the test of the connection
    connection = {"base_url": model_server.url + "/v1", "api_key": "k", "model": "test-model"}
    assert client.put("/api/v1/providers/custom", json=connection).status_code == 200
    model_server.replies += [{**STORY, "steps": [{**STORY["steps"][0], "file": "made/up.py"}]}, STORY]
    path, _ = analyse(client, {"type": "example"})
    for _ in range(100):
        record = client.get(path).json()
        if not record["telling"]:
            break
        time.sleep(0.05)
    story = client.get(f"{path}/result").json()["story"]
    assert story["headline"] == "Notes can be pinned." and record["untold"] == ""
    assert "made/up.py is not one of the files" in str(model_server.requests[-1][2])


def test_edits_in_a_folder_and_the_terminal(tmp_path):
    import os
    import subprocess
    import sys

    from app.config import PROJECT_ROOT

    git = ["git", "-c", "user.name=a", "-c", "user.email=a@b.c"]
    (tmp_path / "a.py").write_text("def f(x):\n    return x\n")
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "First"]):
        subprocess.run([*git, *command], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("def f(x, y):\n    return x + y\n")
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT), "DATA_DIR": str(tmp_path / "data")}
    now, first = (subprocess.run([sys.executable, "-m", "app.cli", "explain", *extra], cwd=tmp_path, env=env, capture_output=True, text=True).stdout for extra in ([], ["HEAD"]))
    assert "Takes y now." in " ".join(now.split()) and "First" in first and "new" in first


def test_a_package_that_another_one_brings(tmp_path):
    from app.insight.manager import _walk
    from app.insight.project import Project
    from app.insight.review import review
    from app.insight.wiring import Wiring

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["fastmcp==4"]\n')
    (tmp_path / "uv.lock").write_text('[[package]]\nname = "fastmcp"\n\n[[package]]\nname = "mcp-types"\n')
    (tmp_path / "a.py").write_text("from mcp_types import A\nfrom mcp_types.version import B\nimport madeup\n\nprint(A, B, madeup)\n")
    project = Project(tmp_path, _walk(tmp_path))
    found = [(f["rule"], f["severity"]) for f in review(project, Wiring(project)) if "package" in f["rule"]]
    assert sorted(found) == [("indirect-package", "low"), ("undeclared-package", "medium")]


def test_what_a_name_does_not_mean(tmp_path):
    """Found in a real project: a tool called manage.py, a switch with KEY in its name, scripts before the program."""
    from app.insight import running
    from app.insight.manager import _walk
    from app.insight.project import Project
    from app.insight.wiring import Wiring

    for name, text in {
        "app/tools/manage.py": "def rename(a):\n    return a\n",
        "app/__main__.py": "import os\n\ndef main():\n    return os.environ.get('SAFE_KEYS_ENABLED', '1'), os.environ['API_KEY']\n\nif __name__ == '__main__':\n    main()\n",
        "scripts/gen.py": "def main():\n    return 1\n\nif __name__ == '__main__':\n    main()\n",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    project = Project(tmp_path, _walk(tmp_path))
    assert not [c for c in running.commands(project) if "manage.py" in c["command"]]
    assert {v["name"]: v["secret"] for v in running.variables(project)} == {"SAFE_KEYS_ENABLED": False, "API_KEY": True}
    assert [f["title"] for f in Wiring(project).flows()] == ["Start __main__.py", "Start gen.py"]
