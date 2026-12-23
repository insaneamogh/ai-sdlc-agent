"""The pipeline against a repository and a model, both served over HTTP."""

import json

import pytest

from tests.conftest import signed_in

SPEC = {
    "context_summary": "Shop cart totals.",
    "requirements": [
        {
            "id": "REQ-001",
            "type": "functional",
            "description": "Apply a percentage discount to the total",
            "priority": "high",
        }
    ],
}
CODE = {
    "changes": [
        {
            "filepath": "shop/cart.py", "action": "modify", "purpose": "Discounts", "implements_requirements": ["REQ-001"],
            "edits": [{"search": "def total(prices):\n    return sum(prices)", "replace": "def total(prices, discount=0):\n    return sum(prices) * (100 - discount) / 100"}],
        }
    ]
}  # fmt: skip
TESTS = {
    "testing_framework": "pytest", "framework_evidence": "tests/test_cart.py",
    "files": [{"filepath": "tests/test_discount.py", "content": "from shop.cart import total\n\n\ndef test_discount():\n    assert total([100], 10) == 90\n"}],
    "tests": [{"name": "test_discount", "description": "10% off", "covers_requirements": ["REQ-001"]}],
}  # fmt: skip
BODY = {"ticket_id": "acme/shop#12", "github_repo": "https://github.com/acme/shop"}


def test_changes_a_repository_and_opens_a_pull_request(model_server, github_server, monkeypatch):
    for name, value in {"RUN_GENERATED_TESTS": "true", "ENABLE_PR_CREATION": "true", "GITHUB_TOKEN": "t"}.items():
        monkeypatch.setenv(name, value)
    bad_edit = {"changes": [{**CODE["changes"][0], "edits": [{"search": "not in the file", "replace": ""}]}]}
    model_server.replies += [SPEC, bad_edit, CODE, TESTS]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
        assert (run["error"], run["verdict"]) == (None, "verified")
        assert "\n-    return sum(prices)\n" in run["generated_code"]
        assert "\n+    return sum(prices) * (100 - discount) / 100\n" in run["generated_code"]
        assert run["usage"]["input_tokens"] == 40
        url = f"/api/v1/runs/{run['request_id']}/pull-request"
        assert client.post(url).json() == {"url": "https://github.com/acme/shop/pull/7"}
        assert client.post(url).status_code == 409

    prompts = [body["messages"] for _, _, body in model_server.requests]
    assert "Support a discount." in prompts[0][1]["content"]  # the ticket
    assert "return sum(prices)" in prompts[1][1]["content"]  # the repository
    assert "was not found" in prompts[2][-1]["content"]  # why the first edit was rejected
    posts = {path: body for method, path, body in github_server.requests if method == "POST"}
    assert [e["path"] for e in posts["/repos/acme/shop/git/trees"]["tree"]] == [
        "shop/cart.py",
        "tests/test_discount.py",
    ]
    assert posts["/repos/acme/shop/pulls"]["draft"] is True


def test_model_code_is_not_run_without_a_sandbox(model_server, github_server, monkeypatch):
    monkeypatch.setattr("app.services.sandbox.available", lambda: False)
    model_server.replies += [SPEC, CODE, TESTS]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
    assert run["verdict"] == "unverified"
    assert "no sandbox" in run["verification"]["checks"][-1]["summary"]


def test_a_change_that_cannot_be_repaired_stays_failed(model_server, github_server, monkeypatch):
    monkeypatch.setenv("RUN_GENERATED_TESTS", "true")
    monkeypatch.setenv("ENABLE_PR_CREATION", "true")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    wrong = {"changes": [{**CODE["changes"][0], "edits": [{"search": "sum(prices)", "replace": "0"}]}]}
    model_server.replies += [SPEC, wrong, TESTS, "no", "no", "no"]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json=BODY).json()
        assert (run["status"], run["verdict"]) == ("completed", "failed")
        assert "no usable reply" in run["repair_error"]
        assert client.post(f"/api/v1/runs/{run['request_id']}/pull-request").status_code == 409


@pytest.mark.parametrize("status, message, expected", [(401, "bad key", "API key"), (404, "no model", "test-model")])
def test_provider_errors_are_readable(model_server, status, message, expected):
    model_server.replies += [(status, message)]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={"ticket_id": "PROJ-124"}).json()
    assert run["status"] == "failed" and expected in run["error"]


def test_adapts_to_servers_without_optional_parameters(model_server):
    model_server.replies += [
        (400, "Unsupported parameter: 'max_completion_tokens'"),
        (400, "Unsupported value: 'temperature'"),
        "Sure!\n```json\n" + json.dumps(SPEC) + "\n```",
    ]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={"ticket_id": "PROJ-124", "action": "analyze_requirements"}).json()
    assert run["status"] == "completed"
    last = model_server.requests[-1][2]
    assert "max_tokens" in last and "temperature" not in last


def test_shrinks_the_context_when_the_model_cannot_hold_it(model_server, github_server, monkeypatch):
    monkeypatch.setenv("MAX_CONTEXT_CHARS", "8000")
    model_server.replies += [(400, "maximum context length is 10 tokens"), SPEC]
    with signed_in() as client:
        run = client.post("/api/v1/analyze", json={**BODY, "action": "analyze_requirements"}).json()
    assert run["status"] == "completed"
