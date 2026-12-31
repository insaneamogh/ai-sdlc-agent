"""The API in demo mode: real pipeline and real test execution, bundled model answers."""

import json

import pytest

from app.llm.demo import DemoClient
from app.main import app
from tests.conftest import signed_in


def analyze(client, **body):
    return client.post("/api/v1/analyze", json={"ticket_id": "PROJ-125", **body})


def test_health_and_config(client):
    assert client.get("/health").json()["status"] == "healthy"
    me = client.get("/api/v1/me").json()
    assert (me["is_owner"], me["default_provider"], me["can_create_pull_requests"]) == (True, "demo", False)


def test_full_pipeline_finds_a_bug_repairs_it_and_verifies(client):
    run = analyze(client).json()
    assert (run["status"], run["verdict"]) == ("completed", "verified")
    names = [s["name"] for s in run["agents"]]
    assert names[-3:] == ["Verifier", "Repair", "Verifier"]
    assert run["repairs"][0]["files_changed"] == ["rate_limiter.py"]
    assert "6 passed" in run["verification"]["checks"][-1]["output"]
    assert run["generated_code"].startswith("diff --git a/rate_limiter.py")
    assert "test_rate_limiter" in run["generated_tests"]


def test_requirements_only(client):
    run = analyze(client, action="analyze_requirements").json()
    assert len(run["requirements"]) == 5
    assert (run["status"], run["verdict"], run["files"]) == ("completed", None, [])


def test_code_without_tests_is_not_called_verified(client):
    assert analyze(client, action="generate_code").json()["verdict"] == "unverified"


def test_unknown_ticket_is_an_error_not_a_mock(client):
    response = analyze(client, ticket_id="NOPE-1")
    assert response.status_code == 404
    assert "neither Jira nor ClickUp" in response.json()["detail"]


@pytest.mark.parametrize("body", [{"action": "nonsense"}, {"ticket_id": "  "}])
def test_invalid_requests(client, body):
    assert analyze(client, **body).status_code == 422


def test_tests_only_needs_a_repository(client):
    assert analyze(client, action="generate_tests").status_code == 400


def test_demo_says_so_for_other_tickets(client):
    ticket = {"title": "Something else", "description": "Not the sample"}
    run = client.post("/api/v1/analyze/manual", json={"ticket": ticket}).json()
    assert run["status"] == "failed"
    assert "Demo mode only answers" in run["error"]


def parse_sse(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def test_stream_and_replay(client):
    events = parse_sse(client.post("/api/v1/analyze/stream", json={"ticket_id": "PROJ-125"}).text)
    assert events[0]["event"] == "workflow_start"
    assert events[-1]["event"] == "workflow_complete"
    assert events[-1]["result"]["verdict"] == "verified"
    url = f"/api/v1/runs/{events[0]['thread_id']}/events"
    assert [e["seq"] for e in parse_sse(client.get(url).text)] == [e["seq"] for e in events]
    resumed = client.get(url, headers={"Last-Event-ID": str(events[-2]["seq"])}).text
    assert [e["event"] for e in parse_sse(resumed)] == ["workflow_complete"]


def test_runs_survive_a_restart():
    with signed_in() as client:
        run_id = analyze(client).json()["request_id"]
    with signed_in() as client:
        assert client.get("/api/v1/runs").json()[0]["request_id"] == run_id
        assert client.get(f"/api/v1/workflow/{run_id}/state").json()["verdict"] == "verified"
        assert client.get(f"/api/v1/workflow/{run_id}/history").json()["history_count"] > 10
        patch = client.get(f"/api/v1/runs/{run_id}/patch").text
        assert patch.count("diff --git") == 2


def test_failed_run_resumes_where_it_stopped(client, monkeypatch):
    original = DemoClient.ask

    async def broken(self, agent, *args, **kwargs):
        if agent == "TestGenerator":
            raise RuntimeError("boom")
        return await original(self, agent, *args, **kwargs)

    monkeypatch.setattr(DemoClient, "ask", broken)
    run = analyze(client).json()
    assert run["status"] == "failed" and "boom" in run["error"]
    assert run["agents"][-1]["status"] == "failed"

    monkeypatch.setattr(DemoClient, "ask", original)
    run_id = run["request_id"]
    assert client.post("/api/v1/workflow/resume", json={"thread_id": run_id}).json()["status"] == "running"
    client.get(f"/api/v1/runs/{run_id}/events")  # returns when the run ends
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["verdict"] == "verified"
    trace = client.get(f"/api/v1/runs/{run_id}/trace").json()
    assert [c["name"] for c in trace].count("RequirementAnalyzer") == 1
    assert client.post("/api/v1/workflow/resume", json={"thread_id": run_id}).status_code == 409


def test_run_cut_off_by_a_crash_becomes_resumable():
    with signed_in() as client:
        run_id = analyze(client).json()["request_id"]
        store = app.state.runs.store
        store.save({**store.get(run_id), "status": "running"})
    with signed_in() as client:
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "interrupted"


def test_unknown_run(client):
    for path in ("runs/x", "runs/x/events", "status/x", "workflow/x/history", "runs/x/patch"):
        assert client.get(f"/api/v1/{path}").status_code == 404


def test_pull_requests_are_off_by_default(client):
    run_id = analyze(client).json()["request_id"]
    assert client.post(f"/api/v1/runs/{run_id}/pull-request").status_code == 409


def test_other_endpoints(client):
    assert len(client.get("/api/v1/agents").json()["agents"]) == 7
    assert "graph TD" in client.get("/api/v1/workflow/diagram").json()["diagram"]
    assert client.get("/api/v1/tickets/PROJ-124").json()["source"] == "sample"
    assert client.get("/api/v1/jira/test").json() == {"configured": False, "connected": False}


@pytest.mark.parametrize("finish,limit", [(False, 2), (True, 2), (True, 1)])
def test_steering_during_final_reply(client, monkeypatch, finish, limit):
    from app.coding.demo import DemoClient as Coder
    from app.coding.model import Reply, ToolCall

    manager = app.state.sessions
    seen = []

    async def reply(self, system, history, *args):
        seen.append(history[-1]["content"])
        if len(seen) == 1:
            assert await manager.message(manager.get(run), "Also check tax") == "steered"
        calls = [ToolCall("done", "finish", {"summary": "Plan"})] if finish else []
        return Reply(text="Plan", tool_calls=calls)

    async def drive():
        nonlocal run
        run = await manager.start(manager.accounts.local_user(), "Plan", {"type": "demo"}, {"mode": "plan"})
        await manager._live[run].task

    run = None
    monkeypatch.setattr(Coder, "complete", reply)
    monkeypatch.setattr(manager.settings, "max_session_steps", limit)
    client.portal.call(drive)
    result = manager.get(run)["result"]
    assert len(seen) == limit
    if limit == 1:
        assert result["outcome"] == "stopped" and "limit" in result["reason"]
        client.portal.call(manager._live.pop(run).close)
        client.portal.call(manager.message, manager.get(run), "Continue")
        from tests.test_sessions import wait
        assert wait(client, run)["status"] == "completed"
        assert len(seen) == 2 and "Also check tax" in seen[-1]
    else:
        assert "Also check tax" in seen[-1] and result["outcome"] == "planned"


def test_cancel_before_session_starts(client):
    manager = app.state.sessions

    async def cancel():
        run = await manager.start(manager.accounts.local_user(), "Plan", {"type": "demo"}, {})
        assert await manager.cancel(run)
        return run

    run = client.portal.call(cancel)
    row = manager.get(run)
    assert row["status"] == "cancelled" and row["finished_at"] and not manager.busy(run)
    last = manager.store.events(run)[-1]
    assert last["type"] == "status" and last["data"]["status"] == "cancelled"
