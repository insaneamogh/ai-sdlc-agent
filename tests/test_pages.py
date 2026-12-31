"""How browsers may keep the web UI."""

import gzip

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import Pages


def test_an_update_reaches_people_who_have_the_page_already(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("old")
    (tmp_path / "assets" / "index-abc.js").write_text("1")
    app = FastAPI()
    app.mount("/", Pages(directory=tmp_path, html=True))
    client = TestClient(app)

    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"  # keep it, but ask each time
    same = client.get("/", headers={"If-None-Match": page.headers["etag"]})
    assert same.status_code == 304 and same.headers["cache-control"] == "no-cache"
    (tmp_path / "index.html").write_text("a newer page")
    assert client.get("/", headers={"If-None-Match": page.headers["etag"]}).text == "a newer page"

    assert "immutable" in client.get("/assets/index-abc.js").headers["cache-control"]
    missing = client.get("/assets/gone.js")
    assert missing.status_code == 404 and "cache-control" not in missing.headers


def test_large_files_travel_compressed_when_the_browser_can(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "engine-abc.wasm").write_bytes(b"plain" * 100)
    (tmp_path / "assets" / "engine-abc.wasm.gz").write_bytes(gzip.compress(b"plain" * 100))
    app = FastAPI()
    app.mount("/", Pages(directory=tmp_path, html=True))
    client = TestClient(app)
    for encoding, packed in (("gzip", True), ("identity", False)):
        got = client.get("/assets/engine-abc.wasm", headers={"Accept-Encoding": encoding})
        assert got.content == b"plain" * 100
        assert (got.headers.get("content-encoding") == "gzip") is packed
        assert got.headers["content-type"] == "application/wasm"
        assert "immutable" in got.headers["cache-control"] and got.headers["vary"] == "Accept-Encoding"
