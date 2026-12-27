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
    assert {f["rule"] for f in data["findings"]} == rules


def test_an_analysis_belongs_to_one_person(client):
    path, _ = analyse(client, {"type": "snippet", "code": "x = 1\n"})
    client.post("/api/v1/auth/signup", json={"email": "bob@example.com", "password": "another horse"})
    assert client.get(path).status_code == 404 and client.get(f"{path}/result").status_code == 404
