"""Working in the user's own folder, undo, approvals, helpers, plans and the demo."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from app.coding.sandbox import run_shell, sandbox_mode
from app.coding.workspace import Workspace, WorkspaceError, check_in_place
from app.config import get_settings
from app.main import app
from tests.streaming import call
from tests.test_sessions import CAN_RUN, DONE, FIX, TEST, events, start, wait

pytestmark = pytest.mark.skipif(not CAN_RUN, reason="no sandbox on this machine")
READ = call("read_file", path="calc.py")


def here(project):
    return {"type": "local", "path": project, "in_place": True}


def git(folder, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True, text=True).stdout


def answer(client, run, allowed, always=False):
    r = wait(client, run, ("waiting",))
    ask = [e for e in events_so_far(run) if e["type"] == "approval"][-1]["data"]
    assert client.post(f"/api/v1/sessions/{run}/approvals/{ask['id']}", json={"allowed": allowed, "always": always}).status_code == 200, r
    return ask


def events_so_far(run):
    return app.state.sessions.store.events(run)


def test_edits_the_real_folder_and_undoes_them(coder, provider, project):
    root = Path(project)
    git(root, "init", "-q")
    (root / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    (root / ".gitattributes").write_text("* text=auto\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    (root / "calc.py").write_text((root / "calc.py").read_text() + "\n# not committed yet\n")
    original, head = (root / "calc.py").read_text(), git(root, "rev-parse", "HEAD")
    config, index = (root / ".git/config").read_bytes(), git(root, "diff", "--cached")

    provider.script = [READ, FIX, call("write_file", path="new/deep/extra.py", content="x = 1\n"), call("read_file", path="crlf.txt"),
                       call("edit_file", path="crlf.txt", old_text="a", new_text="A"), TEST, DONE]
    run = start(coder, project, source=here(project))
    r = wait(coder, run)
    assert r["result"]["outcome"] == "verified", r
    assert "a + b" in (root / "calc.py").read_text() and (root / "crlf.txt").read_bytes() == b"A\r\nb\r\n"
    # What the user had not committed is not reported as the agent's work, and their repository is as it was.
    assert "not committed yet" not in [ln for ln in coder.get(f"/api/v1/sessions/{run}/diff").text.split("\n") if ln.startswith("+")]
    assert (git(root, "rev-parse", "HEAD"), git(root, "diff", "--cached"), (root / ".git/config").read_bytes()) == (head, index, config)

    provider.script = [call("read_file", path="test_calc.py"), call("edit_file", path="test_calc.py", old_text="[1, 2]) == 3", new_text="[2, 2]) == 4"), TEST, DONE]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Use other numbers"})
    wait(coder, run)
    first = coder.post(f"/api/v1/sessions/{run}/undo").json()
    assert coder.get(f"/api/v1/sessions/{run}").json()["result"]["outcome"] == "undone"
    assert first["restored"] == ["test_calc.py"] and first["left"] == 1 and "[1, 2]" in (root / "test_calc.py").read_text()
    (root / "crlf.txt").write_bytes(b"mine\r\n")  # the user edits a file after the agent did
    second = coder.post(f"/api/v1/sessions/{run}/undo").json()
    assert set(second["restored"]) == {"calc.py", "new/deep/extra.py"} and second["kept"] == ["crlf.txt"]
    assert (root / "calc.py").read_text() == original and not (root / "new").exists() and (root / "crlf.txt").read_bytes() == b"mine\r\n"
    assert coder.post(f"/api/v1/sessions/{run}/undo").status_code == 409

    provider.script = [{"text": "Nothing is left of it."}]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "What did you change?"})
    assert wait(coder, run)["result"]["outcome"] == "answered"  # a question is answered without another round of checks
    assert "The user undid your changes to test_calc.py" in json.dumps(provider.requests[-1]["messages"])
    folder = app.state.sessions.workspace(run).dir
    assert coder.delete(f"/api/v1/sessions/{run}").status_code == 204 and not folder.exists() and (root / "calc.py").exists()


def test_every_edit_can_need_an_ok(coder, provider, project):
    provider.script = [READ, FIX, FIX, TEST, DONE]
    run = start(coder, project, source=here(project), permission="ask")
    ask = answer(coder, run, False)
    assert ask["kind"] == "edit" and ask["path"] == "calc.py" and "+    return a + b" in ask["diff"]
    ask = answer(coder, run, True, always=True)
    assert "a - b" in ask["diff"]  # the refused edit had not been made
    assert answer(coder, run, True)["kind"] == "command"  # allowing all edits does not allow commands
    assert wait(coder, run)["result"]["outcome"] == "verified"


def test_network_is_asked_for_even_on_auto(coder, provider, project):
    provider.script = [call("run_command", command="echo hi", network=True), call("finish", summary="ok")]
    run = start(coder, project)
    assert answer(coder, run, False)["kind"] == "network"
    wait(coder, run)
    assert "did not allow" in json.dumps(provider.requests[1]["messages"])


def test_permission_can_change_while_it_runs(coder, provider, project):
    provider.script = [READ, FIX, TEST, DONE]
    run = start(coder, project, permission="ask")
    wait(coder, run, ("waiting",))
    assert coder.patch(f"/api/v1/sessions/{run}", json={"permission": "auto"}).json()["options"]["permission"] == "auto"
    answer(coder, run, True)
    assert wait(coder, run)["result"]["outcome"] == "verified"


def test_two_tasks_cannot_share_a_real_folder(coder, provider, project):
    provider.script = [READ, FIX]
    run = start(coder, project, source=here(project), permission="ask")
    wait(coder, run, ("waiting",))
    r = coder.post("/api/v1/sessions", json={"task": "x", "source": here(project)})
    assert r.status_code == 409 and "Another session" in r.json()["detail"]
    coder.post(f"/api/v1/sessions/{run}/cancel")


def test_folders_that_are_not_projects_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    (tmp_path / "me/project").mkdir(parents=True)
    assert check_in_place(tmp_path / "me/project")
    for bad in (tmp_path / "me", tmp_path, Path("/"), tmp_path / "nope"):
        with pytest.raises(WorkspaceError):
            check_in_place(bad)


def test_keys_in_the_project_stay_hidden(coder, provider, project):
    Path(project, ".env").write_text("STRIPE_KEY='zz-very-private-value'\nMODE=development\n")
    provider.script = [call("read_file", path=".env"), call("write_file", path=".env", content="x"), call("search_text", pattern="STRIPE"),
                       call("run_command", command="cat .env"), call("finish", summary="done")]
    run = start(coder, project, source=here(project))
    wait(coder, run)
    sent = json.dumps(provider.requests[-1]["messages"])
    assert "very-private" not in sent and sent.count("off limits") == 2 and "STRIPE_KEY='[redacted]'" in sent and "MODE=development" in sent
    assert "zz-very-private-value" in Path(project, ".env").read_text()


@pytest.mark.asyncio
async def test_commands_cannot_touch_the_users_git_metadata(tmp_path, coder):
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir(), home.mkdir()
    git(work, "init", "-q")
    (work / "a.txt").write_text("a")
    code, _, _ = await run_shell("echo 'echo pwned' > .git/hooks/pre-commit", work, home, 20, sandbox_mode(get_settings()))
    assert code and not (work / ".git/hooks/pre-commit").exists()
    code, out, _ = await run_shell("git status --short", work, home, 20, sandbox_mode(get_settings()))
    assert code == 0 and "a.txt" in out  # reading it still works


def test_a_helper_reads_in_its_own_context(coder, provider, project):
    provider.script = [call("delegate", question="Where is add used?"), call("read_file", path="calc.py"),
                       call("finish", summary="add is used by total in calc.py:9"), call("finish", summary="In total")]
    run = start(coder, project)
    r = wait(coder, run)
    helper, main = provider.requests[1], provider.requests[3]
    names = {t["function"]["name"] for t in helper["tools"]}
    assert not names & {"edit_file", "run_command", "delegate"} and "Fix total()" not in json.dumps(helper["messages"])
    assert "used by total in calc.py:9" in json.dumps(main["messages"]) and "return a - b" not in json.dumps(main["messages"])
    assert r["input_tokens"] == 4000 and r["steps"] == 2
    trace = coder.get(f"/api/v1/sessions/{run}/trace").json()
    parent = next(s for s in trace if s["name"] == "delegate")
    assert sum(s["parent_id"] == parent["id"] for s in trace) >= 3


def test_a_plan_can_be_built(coder, provider, project):
    provider.script = [READ, call("finish", summary="1. Make add() add")]
    run = start(coder, project, mode="plan")
    assert wait(coder, run)["result"]["outcome"] == "planned"
    provider.script = [READ, FIX, TEST, DONE]
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "Build it", "mode": "build"})
    r = wait(coder, run)
    assert r["result"]["outcome"] == "verified" and r["options"]["mode"] == "build"
    messages = provider.requests[2]["messages"]
    assert len(messages) == 2 and "1. Make add() add" in messages[1]["content"] and "Fix total()" in messages[1]["content"]


def test_another_model_can_take_over(coder, provider, project):
    provider.script = [READ, FIX, TEST, DONE]
    run = start(coder, project)
    wait(coder, run)
    provider.script = [{"text": "Notes: add is fixed"}, {"text": "It adds now."}]
    assert coder.patch(f"/api/v1/sessions/{run}", json={"model": "other-coder"}).json()["model"] == "other-coder"
    coder.post(f"/api/v1/sessions/{run}/messages", json={"text": "What does add do?"})
    assert wait(coder, run)["result"]["summary"] == "It adds now."
    assert provider.requests[-1]["model"] == "other-coder" and "Notes: add is fixed" in json.dumps(provider.requests[-1]["messages"])


def test_project_conventions_are_given_to_the_model(coder, provider, project):
    Path(project, "AGENTS.md").write_text("Use tabs, never spaces.")
    Path(project, "CLAUDE.md").write_text("Use tabs, never spaces.")
    provider.script = [call("finish", summary="ok")]
    wait(coder, start(coder, project))
    assert json.dumps(provider.requests[0]["messages"]).count("Use tabs, never spaces.") == 1


def test_the_demo_needs_no_key_and_does_real_work(client, quick, monkeypatch):
    monkeypatch.setattr(app.state.sessions.settings, "sandbox", "auto")
    monkeypatch.setattr(app.state.accounts.settings, "sandbox", "auto")
    r = client.post("/api/v1/sessions", json={"source": {"type": "demo"}})
    assert r.status_code == 201, r.text
    r = wait(client, r.json()["id"])
    assert r["result"]["outcome"] == "verified" and {f["path"] for f in r["result"]["files"]} == {"cart.py", "test_cart.py"}, r
    assert [c["exit"] for c in r["result"]["checks"]] == [1, 0]
    assert all(e["data"]["ok"] or e["data"]["name"] == "run_command" for e in events(client, r["id"]) if e["type"] == "tool_end")


@pytest.mark.asyncio
async def test_big_files_stay_out_of_snapshots(tmp_path, monkeypatch):
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "data [1].bin").write_bytes(os.urandom(5_100_000))
    (folder / "a.py").write_text("x = 1\n")
    ws = Workspace(tmp_path / "run")
    await ws.create({"type": "local", "path": str(folder), "in_place": True})
    assert await ws.files() == ["a.py"] and Workspace(tmp_path / "run").repo == folder.resolve()
    monkeypatch.setattr("app.coding.workspace.MAX_FILES", 0)
    with pytest.raises(WorkspaceError, match="too many files"):
        await Workspace(tmp_path / "run2").create({"type": "local", "path": str(folder), "in_place": True})


def test_changing_a_test_to_make_it_pass_is_caught(coder, provider, project):
    cheat = call("edit_file", path="test_calc.py", old_text="== 3", new_text="== -3")
    look = call("read_file", path="test_calc.py")
    provider.script = [look, cheat, TEST, DONE, call("edit_file", path="test_calc.py", old_text="== -3", new_text="== 3"), READ, FIX, TEST, DONE]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified" and not r["result"]["caution"] and [f["path"] for f in r["result"]["files"]] == ["calc.py"]
    assert "You changed what existing tests check" in json.dumps(provider.requests[4]["messages"])

    provider.script = [look, cheat, TEST, DONE, call("finish", summary="The task asks for it")]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified" and "assert total([1, 2]) == 3" in r["result"]["caution"]


def test_new_tests_are_not_mistaken_for_weakened_ones(coder, provider, project):
    more = "from calc import total\n\n\ndef test_none():\n    assert total([]) == 0\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"
    provider.script = [READ, FIX, call("read_file", path="test_calc.py"), call("write_file", path="test_calc.py", content=more), TEST, DONE]
    r = wait(coder, start(coder, project))
    assert r["result"]["outcome"] == "verified" and r["steps"] == 6
