import asyncio
from pathlib import Path

import pytest

from app.config import Settings, get_settings
from app.coding import sandbox
from app.coding.sandbox import run_shell, sandbox_mode, wrap
from app.coding.tools import ToolError, apply_edit, _now_reads, is_check, validate, WRITE_TOOLS
from app.coding.workspace import Workspace, WorkspaceError, check_local, parse_repo

EDIT = next(t for t in WRITE_TOOLS if t["name"] == "edit_file")
MODE = sandbox_mode(Settings(_env_file=None))
needs_sandbox = pytest.mark.skipif(MODE == "off", reason="no sandbox on this machine")


def test_edit_matching():
    src = "class A:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 1\n"
    assert "return 2" in apply_edit(src, "def f(self):\n        return 1", "def f(self):\n        return 2", False)[0]
    with pytest.raises(ToolError, match="2 places .lines 3, 6"):
        apply_edit(src, "return 1", "return 2", False)
    assert apply_edit(src, "return 1", "return 2", True)[0].count("return 2") == 2
    assert "return 3" in apply_edit(src, "2\t    def f(self):\n3\t        return 1", "2\t    def f(self):\n3\t        return 3", False)[0]
    fixed, note = apply_edit(src, "def g(self):\n    return 1", "def g(self):\n    if x:\n        return 4", False)
    assert "    def g(self):\n        if x:\n            return 4\n" in fixed and note
    fixed, note = apply_edit(src, "class A:\n    def f(self):\n        return 1\n    def g(self):", "class A:\n    x = 1\n\n    def g(self):", False)
    assert fixed == "class A:\n    x = 1\n\n    def g(self):\n        return 1\n" and "blank lines" in note
    assert "    y = 2\n    def f(self)" in apply_edit(src, "class A:\n", "class A:\n    y = 2", False)[0]
    line = "def f(x):\n    return x if x else 0\n"
    assert apply_edit(line, "            return x if x", "            return abs(x) if x", False)[0] == "def f(x):\n    return abs(x) if x else 0\n"
    assert _now_reads(line, line.replace("return x if x", "return 1")) == "\nIt now reads:\n1\tdef f(x):\n2\t    return 1 else 0"
    assert _now_reads("a\nb\nc\nd\n", "a\nd\n") == "\nIt now reads:\n1\ta\n2\td" and "..." in _now_reads("", "x\n" * 40)
    numbers = "    assert f(1) == 300\n    assert f(2) == 4\n"
    for wrong in ("    assert f(1) == 3", "assert f(1) == 3", "            assert f(1) == 3"):
        with pytest.raises(ToolError, match="middle of a word|not found"):
            apply_edit(numbers, wrong, "    assert f(1) == 5", False)
    fixed, _ = apply_edit(numbers, "        assert f(1) == 300\n        assert f(2) == 4", "    assert f(1) == 300\n    assert f(2) == 5", False)
    assert fixed == "    assert f(1) == 300\n    assert f(2) == 5\n"
    with pytest.raises(ToolError, match="1 to 5 lines"):
        apply_edit(src, "\n".join(f"line {i}" for i in range(12)), "zz", False)
    with pytest.raises(ToolError, match="already made"):
        apply_edit(src, "return 77", "    def g(self):", False)
    with pytest.raises(ToolError, match="closest text"):
        apply_edit(src, "def ff(self):\n    return 9", "x", False)


def test_arguments_are_checked_and_common_slips_fixed():
    assert validate(EDIT, {"file_path": "a", "old_string": "x", "new_string": "y", "replace_all": "true", "junk": 1}) == \
        {"path": "a", "old_text": "x", "new_text": "y", "replace_all": True}
    with pytest.raises(ToolError, match="needs new_text"):
        validate(EDIT, {"path": "a", "old_text": "b"})


@pytest.mark.parametrize("command,ok", [
    ("pytest -q", True), ("cd api && python -m pytest tests", True), ("npm run test:unit", True), ("cargo test 2>&1 | tail -5", True),
    ("pytest || true", False), ("pytest; echo done", False), ("echo pytest-like", False), ("ls", False), ("pytest --version", False),
])
def test_only_real_checks_count(command, ok):
    assert is_check(command) is ok or command == "echo pytest-like"


def test_repository_addresses():
    assert parse_repo("https://github.com/a/b/tree/main/x")["url"] == "https://github.com/a/b.git"
    assert parse_repo("git@github.com:a/b.git")["slug"] == parse_repo("a/b")["slug"] == "a/b"
    for bad in ("http://github.com/a/b", "https://evil.example/a/b", "file:///etc", "ext::sh -c id", "https://u:p@github.com/a/b", "https://github.com/a/..", "--upload-pack=x/y"):
        with pytest.raises(WorkspaceError):
            parse_repo(bad)


def test_local_folders_stay_inside_allowed_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ALLOWED_ROOTS", str(tmp_path))
    get_settings.cache_clear()
    assert check_local(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(WorkspaceError):
        check_local("/etc")
    with pytest.raises(WorkspaceError):
        check_local(get_settings().workspace_allowed_roots + "/../..")


@pytest.mark.asyncio
async def test_workspace_paths_and_nested_git(tmp_path):
    ws = Workspace(tmp_path / "w")
    await ws.create({"type": "empty"})
    (ws.repo / "out").symlink_to("/etc")
    for bad in ("../x", "/etc/passwd", "out/passwd", "a/../../x"):
        with pytest.raises(WorkspaceError):
            ws.path(bad)
    with pytest.raises(WorkspaceError):
        ws.path(".git/config", write=True)
    # A planted repository must not get its config executed by this server's own git.
    evil = ws.repo / "sub/.git"
    evil.mkdir(parents=True)
    (evil / "config").write_text(f"[core]\nfsmonitor = touch {tmp_path}/pwned\n")
    (ws.repo / "sub/a.txt").write_text("hi")
    assert "sub/a.txt" in [c["path"] for c in await ws.changes()]
    assert not evil.exists() and not (tmp_path / "pwned").exists()


@needs_sandbox
@pytest.mark.asyncio
async def test_commands_cannot_reach_out(tmp_path, monkeypatch):
    work, home = tmp_path / "w", tmp_path / "h"
    work.mkdir(), home.mkdir()
    secret = Path(get_settings().data_dir) / "accounts.db"
    secret.parent.mkdir()
    secret.write_text("private")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret")
    outside = tmp_path / "escaped"

    async def sh(cmd):
        return await run_shell(cmd, work, home, 20, MODE)
    results = await asyncio.gather(sh("echo hi > a && cat a"), sh(f"cat {secret}"), sh(f"touch {outside}"), sh("env"),
                                   sh("python -c \"import urllib.request as u; u.urlopen('http://1.1.1.1', timeout=3)\""), sh("false | true"))
    (ok, read, _, env, net, pipe) = results
    assert ok[0] == 0 and ok[1].strip() == "hi"
    assert read[0] != 0 and not outside.exists() and net[0] != 0  # on Linux the write lands in a private /tmp
    assert "APP_SECRET_KEY" not in env[1] and "test-secret" not in env[1]
    assert pipe[0] == 1  # pipefail


@pytest.mark.asyncio
async def test_timeouts_kill_the_command(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "wrap", lambda argv, *a, **kw: argv)
    code, _, timed_out = await run_shell("sleep 30", tmp_path, tmp_path, 0.3)
    assert timed_out and code == 124


def test_container_command_lines(tmp_path):
    docker = wrap(["true"], tmp_path, tmp_path, "docker")
    assert docker[docker.index("--network") + 1] == "none" and "--cap-drop" in docker
    assert "--unshare-all" in wrap(["true"], tmp_path, tmp_path, "bwrap")
    with pytest.raises(RuntimeError):
        wrap(["true"], tmp_path, tmp_path, "off")


@pytest.mark.parametrize("command, ok", [
    ("echo pytest", False), ("grep -n pytest requirements.txt", False), ("which pytest", False), ('git commit -m "make it"', False),
    ("! pytest", False), ("pytest &", False), ("pytest; echo done", False), ("pytest # all\ngrep -q x y", False), ('python -c "x; pytest"', False),
    ("cd ui && npm test", True), ("CI=1 timeout 60 python3 -m pytest -q 2>&1 | tail -5", True), (".venv/bin/pytest -q;", True),
    ("uv run pytest && echo ok", True), ("npx --yes tsc --noEmit", True), ("npm run lint:fix", True), ("(cd a && make check)", True),
    ("go test -v ./...", True), ("go test -run TestA ./...", True), ("go test -count=1 ./...", True),
    ("cargo test -v", True), ("cargo test -- --nocapture", True), ("mvn clean install", True), ("mvn clean verify", True),
    ("./gradlew clean build", True), ("make clean all", True), ("make clean test", True), ("pytest -k list", True), ("pytest -k help", True),
    ("ctest -N", False), ("make -n test", False), ("make clean", False), ("mvn -v", False), ("npx tsc -v", False),
    ("go test -n ./...", False), ("./gradlew -m build", False), ("mvn clean -q", False), ("./gradlew clean", False),
])  # fmt: skip
def test_only_a_command_that_runs_the_check_counts(command, ok):
    assert is_check(command) is ok


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", ["mine", ".env", None])
async def test_undo_file_replaced_by_directory(tmp_path, extra):
    ws = Workspace(tmp_path / "run")
    await ws.create({"type": "empty"})
    thing = ws.repo / "thing"
    thing.write_text("old")
    before = await ws.tree()
    thing.unlink()
    thing.mkdir()
    (thing / "file").write_text("agent")
    (ws.repo / "other").write_text("agent")
    after = await ws.tree()
    if extra:
        (thing / extra).write_text("mine")
    restored, kept = await ws.undo(before, after)
    assert "other" in restored and not (ws.repo / "other").exists()
    if extra:
        assert kept == ["thing", "thing/file"]
        assert (thing / extra).read_text() == "mine" and (thing / "file").exists()
    else:
        assert not kept and thing.read_text() == "old"


def test_cleanup_respects_terminal_and_recent_work(client):
    import os
    import time
    from app.main import app

    manager = app.state.sessions

    def workspace(pid, finished=None):
        run = manager.store.create("user", options={"pid": pid}, created_at=1, finished_at=finished,
                                   status="completed" if finished else "running")
        folder = manager.workspace(run).dir
        folder.mkdir(parents=True)
        os.utime(folder, (1, 1))
        return folder

    active = workspace(os.getppid())
    abandoned = workspace(None)
    recent = workspace(None, int(time.time() * 1000))
    manager.clear_old()
    assert active.exists() and recent.exists() and not abandoned.exists()


@pytest.mark.parametrize("policy", ["", "off", "ask", "on"])
def test_only_owner_can_use_network(policy):
    settings = Settings(_env_file=None, sandbox_network=policy)
    assert sandbox.network_policy(settings) == (policy or "ask")
    assert sandbox.network_policy(settings.model_copy(update={"is_owner": False})) == "off"


@pytest.mark.asyncio
async def test_verification_needs_a_real_check(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from app.coding.graph import LiveGraph
    from app.coding.loop import Agent, Limits
    from app.coding.store import Store
    from app.coding.tools import Toolbox
    from app.coding.trace import Tracer

    async def allow(*args, **kwargs):
        return True

    async def shell(*args, **kwargs):
        return 0, output, False

    monkeypatch.setattr("app.coding.tools.run_shell", shell)
    ws = Workspace(tmp_path / "run")
    await ws.create({"type": "empty"})
    tools = Toolbox(ws, LiveGraph(ws.repo, ws.files_now), Mock(), tmp_path, "build", get_settings(), allow, allow)
    store = Store(tmp_path / "db")
    agent = Agent(None, tools, Tracer(store, store.create("user"), lambda x: x), allow, Limits(5, 500))
    agent._turn_tree = await ws.tree()
    (ws.repo / "a.py").write_text("x = 1\n")
    for command, output in [
        ("python -m pytest -h", "usage: pytest"), ("pytest --co", "1 test collected"), ("make clean", ""),
        ("npm test -- --listTests", "test.js"), ("cargo test --no-run", ""), ("make -n", ""),
        ("jest --version", "30"), ("python -m unittest", "Ran 0 tests in 0.001s\nOK"),
        ("cargo test", "running 0 tests"), ("go test ./...", "?   a/c   [no test files]"),
        ("go test ./...", "ok  a/b  0.1s [no tests to run]\n?   a/c   [no test files]"),
        ("mvn test", "Tests run: 0, Failures: 0"), ("./gradlew test", "Tests run: 0"), ("pytest", "collected 0 items"),
        ("npm test", "No tests found, exiting with code 0"), ("pytest", "1 passed"),
    ]:
        await tools._run_command(command)
        outcome, _ = await agent._judge("Done", "", 2)
        assert outcome.status == ("verified" if output == "1 passed" else "unverified"), command

    for command, output in [
        ("cargo test", "running 5 tests\ntest result: ok. 5 passed\n   Doc-tests foo\nrunning 0 tests"),
        ("go test ./...", "ok  \ta/b\t0.1s\n?   \ta/c\t[no test files]"),
        ("mvn test", "[INFO] Tests run: 0, Failures: 0\n[INFO] Tests run: 9, Failures: 0"),
        ("./gradlew test", "Tests run: 1\nTests run: 0"),
    ]:
        result = await tools._run_command(command)
        assert result.meta["check"], command


@pytest.mark.asyncio
@pytest.mark.parametrize("edited", [False, True])
async def test_undo_directory_replaced_by_file(tmp_path, edited):
    ws = Workspace(tmp_path / "run")
    await ws.create({"type": "empty"})
    thing = ws.repo / "thing"
    thing.mkdir()
    (thing / "file").write_text("old")
    before = await ws.tree()
    (thing / "file").unlink()
    thing.rmdir()
    thing.write_text("agent")
    after = await ws.tree()
    if edited:
        thing.write_text("mine")
    restored, kept = await ws.undo(before, after)
    if edited:
        assert not restored and kept == ["thing", "thing/file"] and thing.read_text() == "mine"
    else:
        assert not kept and (thing / "file").read_text() == "old"
