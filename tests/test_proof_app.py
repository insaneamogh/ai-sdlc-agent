"""The computed checks inside the app: an explained change, a system of repositories, and a review by a model that reads little."""

import json

import pytest

from app.config import Settings
from app.insight import lean, versions, worker
from app.insight.index import Index
from app.insight.manager import _walk
from tests.test_insight import analyse

DIFF = """diff --git a/shop.py b/shop.py
--- a/shop.py
+++ b/shop.py
@@ -1,8 +1,6 @@
 def price(user, total: float) -> float:
-    if user is None:
-        return total
     return total * user.rate
 
 
-def double(n: int) -> int:
-    return n * 2
+def double(n: int) -> int:
+    return n + n
"""


def test_a_change_says_what_it_does_differently(client):
    path, data = analyse(client, {"type": "diff", "code": DIFF})
    rows = {r["name"]: r for r in data["change"]["checks"]["functions"]}
    assert rows["price"]["blocks"] and rows["double"]["level"] == "proven" and rows["double"]["kind"] == "same"
    found = next(f for f in data["findings"] if f["rule"] == "breaks-input")
    assert found["new"] and found["severity"] == "high" and "user is missing" in found["note"]
    reading = client.get(f"{path}/reading").json()
    assert reading["functions"] == 1 and reading["settled"] == 1  # the proven one needs no model
    assert client.get("/api/v1/scoreboard").status_code == 200


def test_the_scoreboard_needs_no_account():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as stranger:
        assert stranger.get("/api/v1/scoreboard").json()["known"]


def write(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def test_one_repository_no_longer_fits_another(tmp_path):
    api = 'from fastapi import FastAPI\napp = FastAPI()\n\n@app.get("/api/users/{uid}")\ndef user(uid: int):\n    return {"fullname": "A", "email": "b"}\n\n@app.get("/api/orders")\ndef orders():\n    return []\n'
    web = "export async function load(id) {\n  const user = await fetch(`/api/users/${id}`).then((r) => r.json());\n  return user.fullname;\n}\nexport const orders = () => fetch('/api/orders');\n"
    write(tmp_path / "before", {"api/main.py": api, "web/load.js": web})
    write(tmp_path / "after", {"api/main.py": api.replace('"fullname"', '"display"').replace('"/api/orders"', '"/api/all-orders"'), "web/load.js": web})
    before, after = tmp_path / "before", tmp_path / "after"
    result, _ = worker.analyse(after, _walk(after), before=(before, _walk(before)))
    assert {(f["rule"], f["file"], f["line"]) for f in result["findings"] if f["rule"].startswith("lost-")} == {("lost-field", "web/load.js", 3), ("lost-address", "web/load.js", 5)}


def test_several_links_are_one_system(client):
    from app.api.insights import Source, recognise

    given = recognise(Source(text="acme/api#12 https://gitlab.com/acme/web\nacme/mobile"))
    assert given.type == "system" and len(given.urls) == 3
    assert client.post("/api/v1/insights", json={"source": {"type": "system", "urls": ["acme/api"]}}).status_code == 400


@pytest.mark.asyncio
async def test_a_system_keeps_each_repository_in_its_folder(tmp_path, monkeypatch):
    async def prepare(part, place, settings, session=None):
        write(place, {"repo/a.py": "x = 2\n", "before/a.py": "x = 1\n"})
        return {"title": "Two", "with": ""}

    async def create(self, source, token="", upload=None, copy=None):
        write(self.repo, {"b.js": "let y = 1;\n"})

    monkeypatch.setattr(versions, "prepare", prepare)
    monkeypatch.setattr(versions.Workspace, "create", create)
    parts = [{"type": "change", "url": "https://github.com/acme/api", "folder": "api"}, {"type": "git", "url": "https://github.com/acme/web", "folder": "web"}]
    told = await versions.prepare_system({"type": "system_change", "parts": parts}, tmp_path, Settings(_env_file=None))
    assert told["title"] == "Two" and _walk(tmp_path / "repo") == ["api/a.py", "web/b.js"] == _walk(tmp_path / "before")
    assert (tmp_path / "before/api/a.py").read_text() == "x = 1\n"


class _Model:
    """Stands in for a connected model: looks something up, then answers."""

    tokens = 321
    connection = type("C", (), {"model": "stand-in"})

    def __init__(self):
        self.prompt, self.looked = "", ""

    async def ask(self, agent, system, user, schema, check=None, tools=None):
        self.prompt, self.system = user, system
        if tools:
            self.looked = tools.run("look", {"names": ["rate_of"]})
        found = {"file": "shop.py", "line": 9, "end": 9, "quote": "return total * rate_of(user)", "title": "No limit", "kind": "bug", "severity": "medium", "why": "x", "instead": "y"}
        out = schema.model_validate({"summary": "ok", "findings": [found]})
        check(out)
        return out


@pytest.mark.asyncio
async def test_a_model_reads_the_change_and_not_the_files(tmp_path):
    rest = "".join(f"def other_{i}(a):\n    return a.value_{i} + {i}\n\n\n" for i in range(60))
    old = {"shop.py": "from rates import rate_of\n\ndef price(user, total: float) -> float:\n    return total\n\ndef double(n: int) -> int:\n    return n * 2\n\n" + rest, "rates.py": "def rate_of(user):\n    return user.rate\n\n" + rest}
    new = {**old, "shop.py": old["shop.py"].replace("    return total\n", "    return total * rate_of(user)\n").replace("n * 2", "n + n")}
    write(tmp_path / "before", old)
    write(tmp_path / "after", new)
    result, told = worker.analyse(tmp_path / "after", _walk(tmp_path / "after"), before=(tmp_path / "before", _walk(tmp_path / "before")))
    (tmp_path / "index.json").write_text(json.dumps(told))
    index, model = Index(tmp_path, tmp_path / "after"), _Model()
    found = await lean.review(model, index, result, "Use the rate", "balanced", 60_000)
    assert "rate_of(user)" in model.prompt and "other_7" not in model.prompt and "double" not in model.prompt
    assert "return user.rate" in model.looked
    assert found["reading"]["settled"] == ["double"] and found["reading"]["sent"] * 3 < found["reading"]["whole"]
    assert (found["findings"][0]["line"], found["findings"][0]["level"]) == (4, "opinion")  # the quote decides
    await lean.review(model, index, result, "Use the rate", "full", 60_000)
    assert "other_7" in model.prompt
