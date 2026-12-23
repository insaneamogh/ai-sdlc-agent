"""Reviewing a pull request: finding problems, refuting false ones, fixing and posting."""

import httpx
import pytest

from tests.conftest import REPO_FILES, SHA, Calls, FakeServer, reply_json, signed_in, tarball
from tests.test_followup import finished
from tests.test_harness import host  # noqa: F401
from tests.test_real_provider import SPEC, TESTS

HEAD = "d" * 40
LINK = "https://github.com/acme/shop/pull/7"
CHANGED = {
    **REPO_FILES,
    "shop/cart.py": "def total(prices, discount=0):\n    return sum(prices[1:]) * (100 - discount) // 100\n",
    "shop/config.py": 'KEY = "ghp_' + "a1B2" * 9 + '"\n',
}
FINDING = {
    "id": "F1", "title": "The first price is skipped", "severity": "high", "category": "bug", "path": "shop/cart.py",
    "line": 2, "explanation": "The slice starts at 1.", "failure": "total([1, 2]) is 2, not 3",
    "evidence": "reproduced", "suggestion": "Use sum(prices)",
}  # fmt: skip
WEAK = {**FINDING, "id": "F2", "title": "Negative discounts raise the price", "line": 1, "evidence": "traced"}


@pytest.fixture
def pull(monkeypatch, github_server):
    def handle(method, path, headers, body):
        path = path.split("?")[0].removeprefix("/repos/acme/shop")
        if path == "/pulls/7/reviews" and method == "POST":
            if body["comments"] and server.refuse_lines:
                return reply_json({"message": "line must be part of the diff"}, 422)
            server.posted.append(body)
            return reply_json({"html_url": f"{LINK}#review-1"})
        answers = {
            "/pulls/7": {
                "title": "Discounts", "body": "Closes #12", "state": "open", "merged": False, "html_url": LINK,
                "user": {"login": "bob"}, "base": {"sha": "e" * 40, "ref": "main"},
                "head": {"sha": HEAD, "ref": "discounts", "repo": {"full_name": server.head_repo}},
            },
            f"/compare/{'e' * 40}...{HEAD}": {"merge_base_commit": {"sha": SHA}},
            "/pulls/7/reviews": [], "/pulls/7/comments": [], "/issues/7/comments": [],
            f"/commits/{HEAD}/check-runs": {"check_runs": []},
        }  # fmt: skip
        if path in answers and "diff" not in headers.get("Accept", ""):
            return reply_json(answers[path])
        if path == f"/tarball/{HEAD}":
            return 200, {}, tarball(CHANGED)
        answer = httpx.get(
            github_server.url + (path if path == "/user" else f"/repos/acme/shop{path}"), trust_env=False
        )
        return answer.status_code, {}, answer.content

    server = FakeServer(handle)
    server.posted, server.refuse_lines, server.head_repo = [], False, "acme/shop"
    monkeypatch.setenv("GITHUB_API_URL", server.url)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("ENABLE_PR_CREATION", "true")
    yield server
    server.stop()


def judged(id_, holds):
    return {"id": id_, "holds": holds, "severity": "high" if holds else "low", "reason": "I followed the code"}


def reviewed(client, model_server, run_tests=True):
    output = {"summary": "Adds a discount but drops the first price.", "findings": [WEAK, FINDING]}
    model_server.replies += [
        {**output, "findings": [{**FINDING, "path": "shop/nothing.py"}]},
        {**output, "findings": [{**FINDING, "line": 99}]},
        *([Calls([("run_tests", {"paths": ["tests/test_cart.py"]})])] if run_tests else []),
        output,
        {"judgements": [judged("F1", True)]},
        {"judgements": [judged("F1", True), judged("F2", False)]},
    ]
    run = client.post("/api/v1/runs", json={"input": f"Careful with money {LINK}"}).json()
    return finished(client, run["request_id"])


def test_review_fix_and_post(model_server, pull, host):  # noqa: F811
    with signed_in() as client:
        run = reviewed(client, model_server)
        assert (run["error"], run["action"], run["verdict"]) == (None, "review_pull_request", "changes_requested")
        assert [f["id"] for f in run["review"]["findings"]] == ["F1"] and len(run["review"]["dismissed"]) == 1
        checks = {c["name"]: c["status"] for c in run["verification"]["checks"]}
        assert checks["secrets"] == "failed" and checks["existing_tests"] == "failed"
        assert run["linked_ticket"]["ticket_id"] == "acme/shop#12"
        prompt = model_server.requests[0][2]["messages"][1]["content"]
        for text in ("Careful with money", "Support a discount.", "+    return sum(prices[1:])", "shop/config.py:1"):
            assert text in prompt
        assert "ghp_a1B2" not in str(model_server.requests)

        url = f"/api/v1/runs/{run['request_id']}"
        assert client.post(f"{url}/pull-request").status_code == 409  # a review has nothing to push
        assert client.post(f"{url}/fix", json={"ids": ["F9"]}).status_code == 409
        pull.refuse_lines = True
        posted = client.post(f"{url}/post-review", json={"ids": ["F1"]}).json()
        assert posted["review_url"].endswith("#review-1")
        assert pull.posted[0]["event"] == "COMMENT" and pull.posted[0]["commit_id"] == HEAD
        assert "`shop/cart.py` line 2" in pull.posted[0]["body"]
        assert client.post(f"{url}/post-review", json={"ids": ["F1"]}).status_code == 409

        fixed = "def total(prices, discount=0):\n    return sum(prices) * (100 - discount) // 100"
        edited = {"changes": [{"filepath": "shop/cart.py", "action": "edited", "purpose": "Fix",
                               "implements_requirements": ["REQ-001"]}]}  # fmt: skip
        edit = ("replace_symbol", {"path": "shop/cart.py", "symbol": "total", "content": fixed})
        model_server.replies += [SPEC, Calls([edit]), edited, TESTS]
        fix = client.post(f"{url}/fix", json={"ids": ["F1"]}).json()
        fix = finished(client, fix["request_id"])
        assert (fix["error"], fix["verdict"]) == (None, "verified")
        assert (fix["context"]["base_branch"], fix["context"]["base_sha"]) == ("discounts", HEAD)
        assert "The first price is skipped" in fix["ticket"]["description"]


def test_comments_go_on_lines(model_server, pull, host):  # noqa: F811
    pull.head_repo = "stranger/shop"
    with signed_in() as client:
        run = reviewed(client, model_server, run_tests=False)
        assert run["review"]["findings"][0]["evidence"] == "traced"  # it said "reproduced", but ran nothing
        client.post(f"/api/v1/runs/{run['request_id']}/post-review", json={"ids": ["F1"]})
        (comment,) = pull.posted[0]["comments"]
        assert (comment["path"], comment["line"], comment["side"]) == ("shop/cart.py", 2, "RIGHT")
        assert run["reviewed"]["fork"] is True


def test_the_demo_does_not_pretend_to_review(pull, client):
    response = client.post("/api/v1/runs", json={"input": LINK})
    assert response.status_code == 409 and "Connect a model" in response.json()["detail"]
