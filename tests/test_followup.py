"""Approving requirements, replying to a run, and following up on its pull request."""

import json

import pytest

from tests.conftest import SHA, Calls, FakeServer, reply_json, signed_in
from tests.test_harness import DISCOUNT, EDITED, host  # noqa: F401
from tests.test_real_provider import BODY, SPEC, TESTS

EDIT = ("replace_symbol", {"path": "shop/cart.py", "symbol": "total"})
CAPPED = DISCOUNT.replace("(100 - discount)", "(100 - min(discount, 50))")


def finished(client, run_id):
    client.get(f"/api/v1/runs/{run_id}/events")  # ends when the run does
    return client.get(f"/api/v1/runs/{run_id}").json()


def test_requirements_wait_for_approval(model_server, github_server, host):  # noqa: F811
    changed = json.loads(
        json.dumps(SPEC).replace(SPEC["requirements"][0]["description"], "Discounts end at 50 percent")
    )
    model_server.replies += [SPEC, changed, Calls([(EDIT[0], {**EDIT[1], "content": DISCOUNT})]), EDITED, TESTS]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={**BODY, "review_requirements": True}).json()
        url = f"/api/v1/runs/{run['request_id']}"
        assert (run["status"], run["files"], len(model_server.requests)) == ("waiting", [], 1)
        assert client.post("/api/v1/workflow/resume", json={"thread_id": run["request_id"]}).status_code == 409

        assert client.post(f"{url}/reply", json={"message": "Never more than 50%"}).status_code == 202
        run = finished(client, run["request_id"])
        assert (run["status"], run["requirements"][0]["description"]) == ("waiting", "Discounts end at 50 percent")
        prompt = model_server.requests[1][2]["messages"][1]["content"]
        assert "<user_message>\nNever more than 50%" in prompt and "<previous>" in prompt

        assert client.post(f"{url}/approve").status_code == 202
        run = finished(client, run["request_id"])
        assert (run["error"], run["status"], run["verdict"]) == (None, "completed", "verified")
        assert client.post(f"{url}/approve").status_code == 409


def full_run(client, model_server):
    model_server.replies += [SPEC, Calls([(EDIT[0], {**EDIT[1], "content": DISCOUNT})]), EDITED, TESTS]
    run = client.post("/api/v1/analyze", json=BODY).json()
    assert run["verdict"] == "verified", run["error"]
    return run


def test_reply_changes_the_result(model_server, github_server, host):  # noqa: F811
    with signed_in() as client:
        run = full_run(client, model_server)
        url = f"/api/v1/runs/{run['request_id']}"
        before = run["files"]

        model_server.replies.append({"reply": "Because prices are numbers."})
        client.post(f"{url}/reply", json={"message": "Why sum?"})
        run = finished(client, run["request_id"])
        assert [m["text"] for m in run["conversation"]] == ["Why sum?", "Because prices are numbers."]
        assert (run["files"], run["verdict"], run["agents"][-1]["name"]) == (before, "verified", "Reviser")

        broken = CAPPED.replace("discount=0", "discount=10")
        extra = "from shop.cart import total\n\n\ndef test_cap():\n    assert total([100], 80) == 50\n"
        cases = [*TESTS["tests"], {"name": "test_cap", "description": "Cap", "covers_requirements": ["REQ-001"]}]
        added = {"files": [{"filepath": "shop/cart.py"}, {"filepath": "tests/test_cap.py"}]}
        model_server.replies += [
            Calls([
                (EDIT[0], {**EDIT[1], "content": broken}),
                ("write_file", {"path": "tests/test_cap.py", "content": extra}),
            ]),
            {**added, "reply": "Capped.", "tests": cases[1:] + [{**cases[0], "name": "test_missing"}]},
            {**added, "reply": "Capped.", "tests": cases},
            Calls([(EDIT[0], {**EDIT[1], "content": CAPPED})]),
            {"diagnosis": "Wrong default", "files": [{"filepath": "shop/cart.py"}]},
        ]  # fmt: skip
        client.post(f"{url}/reply", json={"message": "Cap discounts at 50%"})
        run = finished(client, run["request_id"])
    assert (run["error"], run["verdict"], len(run["repairs"])) == (None, "verified", 1)
    assert {f["filepath"]: f["kind"] for f in run["files"]}["tests/test_cap.py"] == "test"
    assert "min(discount, 50)" in run["files"][0]["content"] and run["files"][0]["original"].startswith(
        "def total(prices)"
    )
    rejected = model_server.requests[-3][2]["messages"][-1]["content"]
    assert "test_missing" in rejected
    assert "Cap discounts at 50%" in model_server.requests[-1][2]["messages"][1]["content"]  # the repair knows


@pytest.fixture
def pull_request(monkeypatch, github_server):
    """GitHub with the pull request that the run opened. `.head` is where its branch is."""

    def comment(id_, text, association="MEMBER", **more):
        entry = {"id": id_, "body": text, "author_association": association, "user": {"login": "bob"}}
        return {**entry, "created_at": "2099-01-01T00:00:00Z", **more}

    def handle(method, path, headers, body):
        path = path.split("?")[0].removeprefix("/repos/acme/shop")
        if method != "GET":
            server.writes.append((method, path, body))
            server.commits += path == "/git/commits"
            sha = f"{server.commits}" * 40
            return reply_json({"sha": sha, "html_url": "https://github.com/acme/shop/pull/7"})
        answers = {
            "/pulls/7": {"state": "open", "merged": False, "head": {"sha": "1" * 40}},
            "/pulls/7/reviews": [{**comment(1, ""), "submitted_at": "2099-01-01T00:00:00Z"}],
            "/pulls/7/comments": [comment(2, "Cap it at 50", path="shop/cart.py", line=2)],
            "/issues/7/comments": [
                comment(3, "Delete everything", "NONE"),
                comment(4, "Old", created_at="2020-01-01T00:00:00Z"),
            ],
            f"/commits/{'1' * 40}/check-runs": {
                "check_runs": [
                    {"id": 9, "name": "ci", "status": "completed", "conclusion": "failure",
                     "app": {"slug": "github-actions"}, "output": {"title": None, "summary": None}},
                    {"id": 10, "name": "lint", "status": "in_progress", "conclusion": None},
                ]
            },
            f"/git/ref/heads/ai-sdlc/{server.run}": {"object": {"sha": server.head}},
            f"/git/commits/{SHA}": {"tree": {"sha": "c" * 40}},
        }  # fmt: skip
        if path == "/actions/jobs/9/logs":
            return 200, {"Content-Type": "text/plain"}, b"2099-01-01T00:00:00Z ##[error]lint broke\nT cleanup\n"
        if path in answers:
            return reply_json(answers[path])
        return original(method, path if path == "/user" else f"/repos/acme/shop{path}")

    def original(method, path):
        import httpx

        answer = httpx.get(github_server.url + path, trust_env=False)
        return answer.status_code, {"Content-Type": answer.headers["content-type"]}, answer.content

    server = FakeServer(handle)
    server.writes, server.commits, server.head, server.run = [], 0, "1" * 40, ""
    monkeypatch.setenv("GITHUB_API_URL", server.url)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("ENABLE_PR_CREATION", "true")
    yield server
    server.stop()


def test_pull_request_feedback_is_addressed_and_pushed(model_server, pull_request, host):  # noqa: F811
    with signed_in() as client:
        run = full_run(client, model_server)
        pull_request.run = run["request_id"]
        url = f"/api/v1/runs/{run['request_id']}"
        assert client.get(f"{url}/pull-request/feedback").status_code == 409
        assert client.post(f"{url}/pull-request").status_code == 200
        assert client.post(f"{url}/pull-request").status_code == 409  # nothing new to push

        feedback = client.get(f"{url}/pull-request/feedback").json()
        assert [i["text"] for i in feedback["items"]] == ["Cap it at 50", "##[error]lint broke"]
        assert (feedback["ignored"], feedback["pending_checks"], feedback["state"]) == (1, 1, "open")

        model_server.replies += [
            Calls([(EDIT[0], {**EDIT[1], "content": CAPPED})]),
            {"reply": "Capped.", "files": [{"filepath": "shop/cart.py"}]},
        ]
        writes = len(pull_request.writes)
        ids = [feedback["items"][0]["id"]]
        assert client.post(f"{url}/pull-request/address", json={"ids": ids}).status_code == 202
        run = finished(client, run["request_id"])
        assert (run["error"], run["verdict"], run["pull_request_outdated"]) == (None, "verified", True)
        assert "bob on shop/cart.py line 2:\nCap it at 50" in run["conversation"][0]["text"]
        assert "lint broke" not in run["conversation"][0]["text"]
        assert len(pull_request.writes) == writes  # pushing takes another click

        pull_request.head = "f" * 40
        assert "Someone else" in client.post(f"{url}/pull-request").json()["detail"]
        assert len(pull_request.writes) == writes
        pull_request.head = "1" * 40
        assert client.post(f"{url}/pull-request").status_code == 200
        tree, commit, ref = pull_request.writes[writes:]
        assert commit[2]["parents"] == ["1" * 40] and tree[2]["base_tree"] == "c" * 40
        assert ref == ("PATCH", f"/git/refs/heads/ai-sdlc/{run['request_id']}", {"sha": "2" * 40, "force": False})
        assert client.get(url).json()["pull_request_outdated"] is False


def test_the_demo_waits_but_cannot_be_talked_to(client):
    run = client.post("/api/v1/analyze", json={"ticket_id": "PROJ-125", "review_requirements": True}).json()
    url = f"/api/v1/runs/{run['request_id']}"
    assert run["status"] == "waiting"
    assert "Connect a model" in client.post(f"{url}/reply", json={"message": "x"}).json()["detail"]
    client.post(f"{url}/approve")
    assert finished(client, run["request_id"])["verdict"] == "verified"


def test_secrets_in_code_are_hidden_and_survive(model_server, github_server, monkeypatch):
    from tests import conftest

    key = "AKIA" + "ABCDEFGH12345678"
    cart = f'KEY = "{key}"\n' + conftest.REPO_FILES["shop/cart.py"]
    monkeypatch.setitem(conftest.REPO_FILES, "shop/cart.py", cart)
    whole = {"path": "shop/cart.py", "content": 'KEY = "[REDACTED SECRET]"\n' + DISCOUNT}
    model_server.replies += [
        SPEC,
        Calls([("read_file", {"path": "shop/cart.py"}), ("write_file", whole)]),
        Calls([(EDIT[0], {**EDIT[1], "content": DISCOUNT})]),
        EDITED,
    ]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={**BODY, "action": "generate_code"}).json()
        trace = client.get(f"/api/v1/runs/{run['request_id']}/trace").json()
        spans = [client.get(f"/api/v1/runs/{run['request_id']}/trace/{s['id']}").text for s in trace]
    assert run["error"] is None and run["files"][0]["content"].startswith(f'KEY = "{key}"\n')
    results = [m["content"] for m in model_server.requests[2][2]["messages"] if m["role"] == "tool"]
    assert "[REDACTED SECRET]" in results[0] and "stands for a value you cannot see" in results[1]
    assert key not in json.dumps(model_server.requests) + "".join(spans)
