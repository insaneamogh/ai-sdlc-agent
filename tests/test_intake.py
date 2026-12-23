"""One box for everything: tickets from Jira, ClickUp and GitHub, and pull requests."""

import pytest

from app.services.ticket_service import find_reference, find_repo
from tests.conftest import FakeServer, reply_json, signed_in


@pytest.mark.parametrize(
    "text, expected",
    [
        ("https://github.com/acme/shop/pull/7/files#diff-1", ("github", "acme/shop#7", None, "")),
        ("Look at https://github.com/acme/shop/pull/7, please", ("github", "acme/shop#7", None, "Look at please")),
        ("acme/shop#12", ("github", "acme/shop#12", None, "")),
        ("PROJ-12", ("key", "PROJ-12", None, "")),
        ("https://acme.atlassian.net/browse/PROJ-12?focused=1", ("jira", "PROJ-12", None, "")),
        ("https://acme.atlassian.net/jira/boards/1?selectedIssue=PROJ-12", ("jira", "PROJ-12", None, "")),
        ("https://app.clickup.com/t/86abc1234", ("clickup", "86abc1234", None, "")),
        ("https://app.clickup.com/t/9001/DEV-5", ("clickup", "DEV-5", "9001", "")),
        ("https://app.clickup.com/9001/t/86abc1234?comment=3", ("clickup", "86abc1234", "9001", "")),
        ("86abc1234", ("clickup", "86abc1234", None, "")),
        ("Add UTF-8 support to the parser", None),
        ("checkout", None),
        ("See https://github.com/acme/shop and fix the cart", None),
    ],
)
def test_references(text, expected):
    found = find_reference(text)
    assert (found and (found.source, found.id, found.team, found.note)) == expected


def test_repository_links():
    assert find_repo("See https://github.com/acme/shop.git and fix it") == "acme/shop"
    assert find_repo("Code: https://github.com/acme/shop.") == "acme/shop"
    assert find_repo("no link") is None


@pytest.fixture
def clickup(monkeypatch):
    task = {
        "id": "86abc1234", "custom_id": "DEV-5", "name": "Add discounts", "status": {"status": "to do", "type": "open"},
        "markdown_description": "Code is in https://github.com/acme/shop", "url": "https://app.clickup.com/t/86abc1234",
        "custom_fields": [{"id": "f", "name": "Acceptance Criteria", "value": "20% off 100 is 80"}],
        "checklists": [{"name": "Steps", "items": [{"name": "Write it", "resolved": False}]}],
    }  # fmt: skip

    def handle(method, path, headers, body):
        path, _, query = path.partition("?")
        if headers.get("Authorization") != "pk_1":
            return reply_json({"err": "Token invalid", "ECODE": "OAUTH_025"}, 401)
        if path == "/task/DEV-5" and "team_id=2" not in query:
            return reply_json({"err": "Not found", "ECODE": "ITEM_013"}, 401)
        found = {
            "/user": {"user": {"id": 3, "username": "Ada"}},
            "/team": {"teams": [{"id": "1"}, {"id": "2"}]},
            "/task/86abc1234": task,
            "/task/DEV-5": task,
            "/task/86abc1234/comment": {"comments": [
                {"user": {"username": "Bob"}, "comment_text": "Whole percents only"},
                {"user": {"username": "Eve"}, "comment_text": "First thought"},
            ]},
            "/team/1/task": {"tasks": []},
            "/team/2/task": {"tasks": [task, {**task, "id": "x", "status": {"status": "ok", "type": "closed"}}]},
        }.get(path)  # fmt: skip
        return reply_json(found) if found else reply_json({"err": "Task not found", "ECODE": "ITEM_013"}, 404)

    server = FakeServer(handle)
    monkeypatch.setenv("CLICKUP_API_URL", server.url)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.stop()


def test_clickup(clickup, github_server):
    with signed_in() as client:
        assert (
            "ClickUp is not connected" in client.post("/api/v1/resolve", json={"input": "86abc1234"}).json()["detail"]
        )
        assert client.put("/api/v1/connections/clickup", json={"token": "pk_2"}).status_code == 502
        me = client.put("/api/v1/connections/clickup", json={"token": "pk_1"}).json()
        assert me["clickup"]["user"] == "Ada" and "pk_1" not in str(me)
        for text in ("https://app.clickup.com/t/86abc1234", "86abc1234", "DEV-5", "https://app.clickup.com/t/2/DEV-5"):
            found = client.post("/api/v1/resolve", json={"input": text}).json()
            assert (found["kind"], found["repo"], found["ticket"]["ticket_id"]) == ("ticket", "acme/shop", "DEV-5")
        ticket = found["ticket"]
        assert ticket["acceptance_criteria"] == "20% off 100 is 80" and "- [ ] Write it" in ticket["description"]
        assert ticket["description"].index("First thought") < ticket["description"].index("Whole percents only")
        assert client.post("/api/v1/resolve", json={"input": "DEV-6"}).status_code == 404
        work = client.get("/api/v1/work").json()
        assert [(i["id"], i["source"]) for i in work["items"]] == [("DEV-5", "clickup")] and not work["errors"]
        assert client.delete("/api/v1/connections/clickup").json()["clickup"] is None


def test_plain_words_and_github_issues(github_server, client):
    def resolve(text):
        return client.post("/api/v1/resolve", json={"input": text}).json()

    found = resolve("Round prices up\nIn https://github.com/acme/shop, always to a whole number.")
    assert (found["kind"], found["ticket"]["title"], found["repo"]) == ("text", "Round prices up", "acme/shop")
    found = resolve("Only for members: https://github.com/acme/shop/issues/12")
    assert (found["kind"], found["repo"], found["ticket"]["ticket_id"]) == ("ticket", "acme/shop", "acme/shop#12")
    assert found["ticket"]["description"].startswith("Only for members")
    assert client.post("/api/v1/resolve", json={"input": "https://x.atlassian.net/browse/A1-1"}).status_code == 400
