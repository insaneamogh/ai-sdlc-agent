import json
import os
import time

import pytest

from app.config import Settings
from app.coding.sandbox import sandbox_mode
from app.main import app
from tests.streaming import call

CAN_RUN = sandbox_mode(Settings(_env_file=None)) != "off"
pytestmark = pytest.mark.skipif(not CAN_RUN, reason="no sandbox on this machine")
FIX = call("edit_file", path="calc.py", old_text="    return a - b", new_text="    return a + b")
TEST = call("run_command", command="python -m pytest -q")
DONE = call("finish", summary="Fixed add")


def start(client, project, **kw):
    r = client.post("/api/v1/sessions", json={"task": "Fix total()", "source": {"type": "local", "path": project}, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait(client, run, until=("completed", "failed", "cancelled"), timeout=45):
    end, stuck = time.time() + timeout, 0
    while time.time() < end:
        r = client.get(f"/api/v1/sessions/{run}").json()
        if r["status"] in until:
            return r
        stuck = stuck + 1 if r["status"] == "waiting" else 0
        assert stuck < 40, "the run is waiting for an approval that this test does not expect"
        time.sleep(0.05)
    raise AssertionError(f"still {r['status']}")


def events(client, run, after=0):
    text = client.get(f"/api/v1/sessions/{run}/events?after={after}").text
    return [json.loads(x[6:]) for block in text.split("\n\n") for x in block.split("\n") if x.startswith("data: {\"")]


@pytest.mark.lsp
def test_fix_a_bug_end_to_end(coder, provider, project, stranger):
    provider.script = [call("explore_code", query="total add"), FIX, TEST, DONE]
    run = start(coder, project)
    r = wait(coder, run)
    assert r["status"] == "completed", r
    assert r["result"]["outcome"] == "verified" and r["result"]["evidence"] == "python -m pytest -q"
    assert r["result"]["files"] == [{"path": "calc.py", "added": 1, "removed": 1, "status": "modified"}]
    assert "+    return a + b" in coder.get(f"/api/v1/sessions/{run}/diff").text
    assert (r["steps"], r["input_tokens"], r["cached_tokens"]) == (4, 4000, 800)
    with open(os.path.join(project, "calc.py")) as f:
        assert "a - b" in f.read()  # the user's own folder is untouched

    types = [e["type"] for e in events(coder, run)]
    assert types[0] == "user" and types[-1] == "status" and "result" in types and types.count("tool_end") == 3
    trace = coder.get(f"/api/v1/sessions/{run}/trace").json()
    root = next(s for s in trace if s["kind"] == "run")
    assert {s["kind"] for s in trace} >= {"run", "index", "llm", "tool", "check"}
    assert all(s["parent_id"] == root["id"] for s in trace if s is not root) and all(s["end_ms"] for s in trace)
    llm = next(s for s in trace if s["kind"] == "llm")
    assert "Fix total()" in coder.get(f"/api/v1/sessions/{run}/trace/{llm['id']}").json()["input"]
    graph = coder.get(f"/api/v1/sessions/{run}/graph?symbol=add").json()
    assert {n["name"] for n in graph["nodes"]} == {"add", "total"}

    other = stranger
    for path in ("", "/diff", "/trace", f"/trace/{llm['id']}", "/graph", "/events"):
        assert other.get(f"/api/v1/sessions/{run}{path}").status_code == 404
    assert other.post(f"/api/v1/sessions/{run}/messages", json={"text": "hi"}).status_code == 404
    assert other.delete(f"/api/v1/sessions/{run}").status_code == 404


def test_done_is_not_accepted_without_a_passing_check(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, DONE, TEST, DONE]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified"
    assert "No test or build has passed" in json.dumps(provider.requests[3]["messages"])


def test_describing_a_step_is_not_doing_it(coder, provider, project):
    talk = {"text": "Let me fix `add` and run the tests again."}
    provider.script = [call("read_file", path="calc.py"), talk, FIX, talk, talk, talk, TEST, {"text": "All fixed, tests pass."}]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified" and r["result"]["summary"] == "All fixed, tests pass."
    assert "only text" in json.dumps(provider.requests[4]["messages"])
    provider.script = [call("read_file", path="calc.py"), FIX] + [talk] * 5
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "stopped" and "describing" in r["result"]["reason"]


def test_a_check_goes_stale_when_code_changes_after_it(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, call("write_file", path="new.py", content="x = 1\n"), DONE,
                       call("finish", summary="s", unverified_reason="tired")]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "unverified" and r["result"]["reason"] == "tired"


@pytest.mark.lsp
def test_new_errors_are_reported_and_block_finishing(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), call("edit_file", path="calc.py", old_text="    return a - b", new_text="    return a + undefined_thing"),
                       DONE, call("edit_file", path="calc.py", old_text="undefined_thing", new_text="b"), TEST, DONE]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified"
    sent = json.dumps(provider.requests[3]["messages"])
    assert "undefined_thing\\\\\\\" is not defined" in sent or "is not defined" in sent
    assert "Your changes introduced errors" in sent


def test_unread_files_cannot_be_edited(coder, provider, project):
    provider.script = [FIX, call("read_file", path="calc.py"), FIX, TEST, DONE]
    assert wait(coder, start(coder, project))["result"]["outcome"] == "verified"
    assert "Read calc.py before changing it" in json.dumps(provider.requests[1]["messages"])


def test_wrong_folder_is_corrected(coder, provider, project):
    provider.script = [call("edit_file", path="src/calc.py", old_text="a - b", new_text="a + b"), call("code_intel", action="hover", symbol="add", path="lib/calc.py"),
                       call("finish", summary="x")]
    wait(coder, start(coder, project))
    assert json.dumps(provider.requests[2]["messages"]).count("The file is calc.py") == 2


def test_ask_mode_waits_for_the_user(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE, call("finish", summary="s", unverified_reason="not allowed to run tests")]
    run = start(coder, project, permission="edits")
    wait(coder, run, ("waiting",))
    ask = next(e for e in app.state.sessions._live[run].approvals)
    assert coder.post(f"/api/v1/sessions/{run}/approvals/{ask}", json={"allowed": False}).status_code == 200
    r = wait(coder, run)
    assert r["result"]["outcome"] == "unverified"
    assert "did not allow" in json.dumps(provider.requests[3]["messages"])
    assert coder.post(f"/api/v1/sessions/{run}/approvals/{ask}", json={"allowed": True}).status_code == 409


def test_plan_mode_changes_nothing(coder, provider, project):
    provider.script = [FIX, call("finish", summary="## Plan\nFix add")]
    r = wait(coder, start(coder, project, mode="plan"))
    assert r["result"]["outcome"] == "planned" and r["result"]["files"] == []
    assert not {t["function"]["name"] for t in provider.requests[0]["tools"]} & {"edit_file", "write_file", "run_command"}


def test_follow_up_continues_the_conversation(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(coder, project)
    first = wait(coder, run)
    provider.script = [call("write_file", path="test_more.py", content="from calc import add\n\n\ndef test_add():\n    assert add(2, 2) == 4\n"), TEST, DONE]
    assert coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Add a test for add"}).json()["status"] == "resumed"
    r = wait(coder, run)
    assert {f["path"] for f in r["result"]["files"]} == {"calc.py", "test_more.py"} and r["steps"] == first["steps"] + 3
    assert "Fix total()" in json.dumps(provider.requests[4]["messages"])


def test_cancel_keeps_the_partial_work(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, call("run_command", command="sleep 60")]
    run = start(coder, project)
    end = time.time() + 20
    while len(provider.requests) < 3 and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.3)
    assert coder.post(f"/api/v1/sessions/{run}/cancel").json()["cancelled"]
    r = wait(coder, run)
    assert r["status"] == "cancelled" and "a + b" in coder.get(f"/api/v1/sessions/{run}/diff").text

    # Carrying on must not leave the interrupted call without an answer.
    provider.script = [TEST, DONE]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Go on"})
    assert wait(coder, run)["result"]["outcome"] == "verified"
    sent = provider.requests[3]["messages"]
    asked = [c["id"] for m in sent for c in m.get("tool_calls", [])]
    assert asked == [m["tool_call_id"] for m in sent if m["role"] == "tool"]


def test_carrying_on_after_a_restart(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(coder, project)
    first = wait(coder, run)
    live = app.state.sessions._live.pop(run)  # what a restart leaves behind: the database and the workspace
    coder.portal.call(live.close)
    provider.script = [TEST, DONE, TEST, DONE]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Check it again"})
    r = wait(coder, run)
    assert r["steps"] == first["steps"] + 2 and r["result"]["files"][0]["path"] == "calc.py"
    assert "Earlier request in this workspace: Fix total()" in json.dumps(provider.requests[4]["messages"])
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Once more"})
    assert wait(coder, run)["steps"] == first["steps"] + 4


def test_long_conversations_are_condensed(coder, provider, project):
    provider.script = [{**call("read_file", path="calc.py"), "prompt_tokens": 50_000}, {"text": "Notes: total() is wrong because add subtracts"},
                       FIX, call("read_file", path="calc.py"), FIX, TEST, DONE]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified"
    after = provider.requests[2]["messages"]
    assert [m["role"] for m in after] == ["system", "user"] and "add subtracts" in after[1]["content"] and "Fix total()" in after[1]["content"]
    assert "Read calc.py before changing it" in json.dumps(provider.requests[3]["messages"])


def test_repeating_the_same_call_ends_the_run(coder, provider, project):
    provider.script = [call("search_text", pattern="zzz")] * 10
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "stopped" and "repeating" in r["result"]["reason"]


def test_bad_model_input_goes_back_to_the_model(coder, provider, project):
    provider.script = [{"calls": [("read_file", '{"path": "calc')]}, call("raed_file", path="x"), call("read_file", path="calc.py"), FIX, TEST, DONE]
    assert wait(coder, start(coder, project))["result"]["outcome"] == "verified"
    sent = json.dumps(provider.requests[2]["messages"])
    assert "not valid JSON" in sent and "Did you mean read_file" in sent


def test_provider_failure_is_explained(coder, provider, project):
    provider.script = [{"status": 404, "error": "model gone"}]
    r = wait(coder, start(coder, project))
    assert r["status"] == "failed" and "model gone" in r["error"]


def test_secrets_never_reach_events_or_traces(coder, provider, project):
    with open(os.path.join(project, "notes.txt"), "w") as f:
        f.write(f"token {provider.key}\n")
    provider.script = [call("read_file", path="notes.txt"), call("finish", summary=f"It says {provider.key}")]
    run = start(coder, project)
    r = wait(coder, run)
    everything = json.dumps(r) + json.dumps(events(coder, run))
    for s in coder.get(f"/api/v1/sessions/{run}/trace").json():
        everything += coder.get(f"/api/v1/sessions/{run}/trace/{s['id']}").text
    assert provider.key not in everything and "[redacted]" in everything


def test_pull_request_needs_a_repository(coder, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(coder, project)
    wait(coder, run)
    assert coder.post(f"/api/v1/sessions/{run}/pull-request", json={}).status_code == 409


def test_delete_removes_the_workspace(coder, provider, project):
    provider.script = [call("finish", summary="x")]
    run = start(coder, project)
    wait(coder, run)
    folder = app.state.sessions.workspace(run).dir
    assert folder.exists() and coder.delete(f"/api/v1/sessions/{run}").status_code == 204
    assert not folder.exists() and coder.get(f"/api/v1/sessions/{run}").status_code == 404
