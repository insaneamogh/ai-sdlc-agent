import json
import os
import stat
import time

import pytest

from app.config import get_settings
from app.harness import runner
from app.harness.sandbox import sandbox_mode
from tests.conftest import call

pytestmark = pytest.mark.skipif(sandbox_mode() == "off", reason="no sandbox on this machine")
FIX = call("edit_file", path="calc.py", old_text="    return a - b", new_text="    return a + b")
TEST = call("run_command", command="python -m pytest -q")
DONE = call("finish", summary="Fixed add")


def start(client, project, **kw):
    r = client.post("/api/v1/runs", json={"task": "Fix total()", "source": {"type": "local", "path": project}, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait(client, run, until=("completed", "failed", "cancelled"), timeout=45):
    end, stuck = time.time() + timeout, 0
    while time.time() < end:
        r = client.get(f"/api/v1/runs/{run}").json()
        if r["status"] in until:
            return r
        stuck = stuck + 1 if r["status"] == "waiting" else 0
        assert stuck < 40, "the run is waiting for an approval that this test does not expect"
        time.sleep(0.05)
    raise AssertionError(f"still {r['status']}")


def events(client, run, after=0):
    text = client.get(f"/api/v1/runs/{run}/events?after={after}").text
    return [json.loads(x[6:]) for block in text.split("\n\n") for x in block.split("\n") if x.startswith("data: {\"")]


@pytest.mark.lsp
def test_fix_a_bug_end_to_end(keyed, provider, project, new_client):
    provider.script = [call("explore_code", query="total add"), FIX, TEST, DONE]
    run = start(keyed, project)
    r = wait(keyed, run)
    assert r["status"] == "completed", r
    assert r["result"]["outcome"] == "verified" and r["result"]["evidence"] == "python -m pytest -q"
    assert r["result"]["files"] == [{"path": "calc.py", "added": 1, "removed": 1, "status": "modified"}]
    assert "+    return a + b" in keyed.get(f"/api/v1/runs/{run}/diff").text
    assert (r["steps"], r["input_tokens"], r["cached_tokens"]) == (4, 4000, 800)
    with open(os.path.join(project, "calc.py")) as f:
        assert "a - b" in f.read()  # the user's own folder is untouched

    types = [e["type"] for e in events(keyed, run)]
    assert types[0] == "user" and types[-1] == "status" and "result" in types and types.count("tool_end") == 3
    trace = keyed.get(f"/api/v1/runs/{run}/trace").json()["spans"]
    root = next(s for s in trace if s["kind"] == "run")
    assert {s["kind"] for s in trace} >= {"run", "index", "llm", "tool", "check"}
    assert all(s["parent_id"] == root["id"] for s in trace if s is not root) and all(s["end_ms"] for s in trace)
    llm = next(s for s in trace if s["kind"] == "llm")
    assert "Fix total()" in keyed.get(f"/api/v1/runs/{run}/trace/{llm['id']}").json()["input"]
    graph = keyed.get(f"/api/v1/runs/{run}/graph?symbol=add").json()
    assert {n["name"] for n in graph["nodes"]} == {"add", "total"}

    other = new_client()
    for path in ("", "/diff", "/trace", f"/trace/{llm['id']}", "/graph", "/events"):
        assert other.get(f"/api/v1/runs/{run}{path}").status_code == 404
    assert other.post(f"/api/v1/runs/{run}/messages", json={"text": "hi"}).status_code == 404
    assert other.delete(f"/api/v1/runs/{run}").status_code == 404


def test_done_is_not_accepted_without_a_passing_check(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, DONE, TEST, DONE]
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "verified"
    assert "No test or build has passed" in json.dumps(provider.requests[3]["messages"])


def test_describing_a_step_is_not_doing_it(keyed, provider, project):
    talk = {"text": "Let me fix `add` and run the tests again."}
    provider.script = [call("read_file", path="calc.py"), talk, FIX, talk, talk, talk, TEST, {"text": "All fixed, tests pass."}]
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "verified" and r["result"]["summary"] == "All fixed, tests pass."
    assert "only text" in json.dumps(provider.requests[4]["messages"])
    provider.script = [call("read_file", path="calc.py"), FIX] + [talk] * 5
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "stopped" and "describing" in r["result"]["reason"]


def test_a_check_goes_stale_when_code_changes_after_it(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, call("write_file", path="new.py", content="x = 1\n"), DONE,
                       call("finish", summary="s", unverified_reason="tired")]
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "unverified" and r["result"]["reason"] == "tired"


@pytest.mark.lsp
def test_new_errors_are_reported_and_block_finishing(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), call("edit_file", path="calc.py", old_text="    return a - b", new_text="    return a + undefined_thing"),
                       DONE, call("edit_file", path="calc.py", old_text="undefined_thing", new_text="b"), TEST, DONE]
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "verified"
    sent = json.dumps(provider.requests[3]["messages"])
    assert "undefined_thing\\\\\\\" is not defined" in sent or "is not defined" in sent
    assert "Your changes introduced errors" in sent


def test_unread_files_cannot_be_edited(keyed, provider, project):
    provider.script = [FIX, call("read_file", path="calc.py"), FIX, TEST, DONE]
    assert wait(keyed, start(keyed, project))["result"]["outcome"] == "verified"
    assert "Read calc.py before changing it" in json.dumps(provider.requests[1]["messages"])


def test_wrong_folder_is_corrected(keyed, provider, project):
    provider.script = [call("edit_file", path="src/calc.py", old_text="a - b", new_text="a + b"), call("code_intel", action="hover", symbol="add", path="lib/calc.py"),
                       call("finish", summary="x")]
    wait(keyed, start(keyed, project))
    assert json.dumps(provider.requests[2]["messages"]).count("The file is calc.py") == 2


def test_ask_mode_waits_for_the_user(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE, call("finish", summary="s", unverified_reason="not allowed to run tests")]
    run = start(keyed, project, permission="edits")
    wait(keyed, run, ("waiting",))
    ask = next(e for e in runner.manager._live[run].approvals)
    assert keyed.post(f"/api/v1/runs/{run}/approvals/{ask}", json={"allowed": False}).status_code == 200
    r = wait(keyed, run)
    assert r["result"]["outcome"] == "unverified"
    assert "did not allow" in json.dumps(provider.requests[3]["messages"])
    assert keyed.post(f"/api/v1/runs/{run}/approvals/{ask}", json={"allowed": True}).status_code == 409


def test_plan_mode_changes_nothing(keyed, provider, project):
    provider.script = [FIX, call("finish", summary="## Plan\nFix add")]
    r = wait(keyed, start(keyed, project, mode="plan"))
    assert r["result"]["outcome"] == "planned" and r["result"]["files"] == []
    assert not {t["function"]["name"] for t in provider.requests[0]["tools"]} & {"edit_file", "write_file", "run_command"}


def test_follow_up_continues_the_conversation(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(keyed, project)
    first = wait(keyed, run)
    provider.script = [call("write_file", path="test_more.py", content="from calc import add\n\n\ndef test_add():\n    assert add(2, 2) == 4\n"), TEST, DONE]
    assert keyed.post(f"/api/v1/runs/{run}/messages", json={"text": "Add a test for add"}).json()["status"] == "resumed"
    r = wait(keyed, run)
    assert {f["path"] for f in r["result"]["files"]} == {"calc.py", "test_more.py"} and r["steps"] == first["steps"] + 3
    assert "Fix total()" in json.dumps(provider.requests[4]["messages"])


def test_cancel_keeps_the_partial_work(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, call("run_command", command="sleep 60")]
    run = start(keyed, project)
    end = time.time() + 20
    while len(provider.requests) < 3 and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.3)
    assert keyed.post(f"/api/v1/runs/{run}/cancel").json()["cancelled"]
    r = wait(keyed, run)
    assert r["status"] == "cancelled" and "a + b" in keyed.get(f"/api/v1/runs/{run}/diff").text

    # Carrying on must not leave the interrupted call without an answer.
    provider.script = [TEST, DONE]
    keyed.post(f"/api/v1/runs/{run}/messages", json={"text": "Go on"})
    assert wait(keyed, run)["result"]["outcome"] == "verified"
    sent = provider.requests[3]["messages"]
    asked = [c["id"] for m in sent for c in m.get("tool_calls", [])]
    assert asked == [m["tool_call_id"] for m in sent if m["role"] == "tool"]


def test_carrying_on_after_a_restart(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(keyed, project)
    first = wait(keyed, run)
    live = runner.manager._live.pop(run)  # what a restart leaves behind: the database and the workspace
    keyed.portal.call(live.close)
    provider.script = [TEST, DONE, TEST, DONE]
    keyed.post(f"/api/v1/runs/{run}/messages", json={"text": "Check it again"})
    r = wait(keyed, run)
    assert r["steps"] == first["steps"] + 2 and r["result"]["files"][0]["path"] == "calc.py"
    assert "Earlier request in this workspace: Fix total()" in json.dumps(provider.requests[4]["messages"])
    keyed.post(f"/api/v1/runs/{run}/messages", json={"text": "Once more"})
    assert wait(keyed, run)["steps"] == first["steps"] + 4


def test_long_conversations_are_condensed(keyed, provider, project):
    provider.script = [{**call("read_file", path="calc.py"), "prompt_tokens": 50_000}, {"text": "Notes: total() is wrong because add subtracts"},
                       FIX, call("read_file", path="calc.py"), FIX, TEST, DONE]
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "verified"
    after = provider.requests[2]["messages"]
    assert [m["role"] for m in after] == ["system", "user"] and "add subtracts" in after[1]["content"] and "Fix total()" in after[1]["content"]
    assert "Read calc.py before changing it" in json.dumps(provider.requests[3]["messages"])


def test_repeating_the_same_call_ends_the_run(keyed, provider, project):
    provider.script = [call("search_text", pattern="zzz")] * 10
    r = wait(keyed, start(keyed, project))
    assert r["result"]["outcome"] == "stopped" and "repeating" in r["result"]["reason"]


def test_bad_model_input_goes_back_to_the_model(keyed, provider, project):
    provider.script = [{"calls": [("read_file", '{"path": "calc')]}, call("raed_file", path="x"), call("read_file", path="calc.py"), FIX, TEST, DONE]
    assert wait(keyed, start(keyed, project))["result"]["outcome"] == "verified"
    sent = json.dumps(provider.requests[2]["messages"])
    assert "not valid JSON" in sent and "Did you mean read_file" in sent


def test_provider_failure_is_explained(keyed, provider, project):
    provider.script = [{"status": 404, "error": "model gone"}]
    r = wait(keyed, start(keyed, project))
    assert r["status"] == "failed" and "model gone" in r["error"]


def test_secrets_never_reach_events_or_traces(keyed, provider, project):
    with open(os.path.join(project, "notes.txt"), "w") as f:
        f.write(f"token {provider.key}\n")
    provider.script = [call("read_file", path="notes.txt"), call("finish", summary=f"It says {provider.key}")]
    run = start(keyed, project)
    r = wait(keyed, run)
    everything = json.dumps(r) + json.dumps(events(keyed, run))
    for s in keyed.get(f"/api/v1/runs/{run}/trace").json()["spans"]:
        everything += keyed.get(f"/api/v1/runs/{run}/trace/{s['id']}").text
    assert provider.key not in everything and "[redacted]" in everything


def test_requirements_step(keyed, provider, project):
    spec = {"requirements": [{"id": "REQ-001"}]}
    provider.script = [{"text": json.dumps(spec)}, {"text": json.dumps(spec)}, call("finish", summary="answer")]
    run = start(keyed, project, requirements=True)
    r = wait(keyed, run)  # an unusable list is reported and the task still goes ahead
    assert r["status"] == "completed" and any(e["type"] == "notice" for e in events(keyed, run))


def test_pull_request_needs_a_repository(keyed, provider, project):
    provider.script = [call("read_file", path="calc.py"), FIX, TEST, DONE]
    run = start(keyed, project)
    wait(keyed, run)
    assert keyed.post(f"/api/v1/runs/{run}/pull-request", json={}).status_code == 409


def test_delete_removes_the_workspace(keyed, provider, project):
    provider.script = [call("finish", summary="x")]
    run = start(keyed, project)
    wait(keyed, run)
    folder = runner.workspace_for(run).dir
    assert folder.exists() and keyed.delete(f"/api/v1/runs/{run}").status_code == 204
    assert not folder.exists() and keyed.get(f"/api/v1/runs/{run}").status_code == 404


@pytest.mark.asyncio
async def test_spannercg_is_asked_only_for_listed_repositories(tmp_path, monkeypatch):
    from app.codegraph import spannercg
    stub = tmp_path / "spannercg"
    stub.write_text('#!/bin/sh\n[ "$OPENAI_API_KEY$APP_SECRET_KEY" = "" ] || exit 9\necho "args: $*"\n')
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    s = get_settings()
    monkeypatch.setattr(s, "spannercg_enabled", True)
    monkeypatch.setattr(s, "spannercg_bin", str(stub))
    monkeypatch.setattr(s, "spannercg_repos", "acme/pay")
    assert spannercg.available_for("Acme/pay") and not spannercg.available_for("acme/secret") and not spannercg.available_for(None)
    out = await spannercg.explore("acme/pay", "--path / x")
    assert out == "args: explore --no-daemon --repo acme/pay --max-files 8 -- --path / x"
    stub.write_text("#!/bin/sh\necho 'No shared instance' >&2; exit 1\n")
    with pytest.raises(RuntimeError, match="No shared instance"):
        await spannercg.explore("acme/pay", "x")
