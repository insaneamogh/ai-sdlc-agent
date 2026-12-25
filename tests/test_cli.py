"""The terminal app, run as a separate program the way a user runs it."""

import fcntl
import json
import os
import pty
import re
import select
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from app import cli
from app.config import get_settings
from tests.conftest import signed_in
from tests.streaming import call
from tests.test_sessions import CAN_RUN, DONE, FIX, TEST

pytestmark = pytest.mark.skipif(not CAN_RUN, reason="no sandbox on this machine")
SDLC = Path(__file__).parent.parent / "sdlc"
READ = call("read_file", path="calc.py")
PLAIN = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[=>]|\r")


@pytest.fixture
def place(tmp_path, provider):
    """A project folder and an environment with nothing of the real user's in it."""
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a - b\n")
    (folder / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    (folder / "app.py").write_text("raise SystemExit('the project was imported instead of the agent')\n")
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    # Set but empty, so that a real key in this project's .env is never used.
    env |= dict.fromkeys(("OPENAI_API_KEY", "OPENAI_BASE_URL", "GITHUB_TOKEN", "JIRA_API_TOKEN", "CLICKUP_TOKEN"), "")
    return folder, {**env, "DATA_DIR": str(tmp_path / "data"), "TERM": "xterm-256color", "SANDBOX": "auto"}


def connect(place, provider):
    """Save a key the way `sdlc login` does, without the questions."""
    code = "import asyncio, sys; from app.cli import App; a = App(); a.save('custom', sys.argv[1], 'fake-coder', sys.argv[2]); asyncio.run(a.close())"
    subprocess.run([sys.executable, "-c", code, provider.key, provider.url + "/v1"], cwd=SDLC.parent, env=place[1], check=True,
                   capture_output=True, timeout=30)


def sdlc(place, *args, **kw):
    return subprocess.run([SDLC, *args], cwd=place[0], env=place[1], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=50, **kw)


needs_venv = pytest.mark.skipif(not (SDLC.parent / ".venv/bin/python").exists(), reason="the launcher needs .venv")


@needs_venv
def test_one_task_without_anyone_watching(place, provider):
    connect(place, provider)
    provider.script = [READ, FIX, TEST, DONE]
    r = sdlc(place, "-p", "--json", "Fix add")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["outcome"] == "verified" and out["files"][0]["path"] == "calc.py" and "a + b" in (place[0] / "calc.py").read_text()
    assert provider.key not in r.stdout + r.stderr

    r = sdlc(place, "undo")
    assert "restored calc.py" in r.stdout and "a - b" in (place[0] / "calc.py").read_text()


@needs_venv
def test_no_key_and_no_network_when_nobody_can_answer(place, provider):
    r = sdlc(place, "-p", "Fix add")
    assert r.returncode == 1 and "sdlc login" in r.stderr
    connect(place, provider)
    provider.script = [READ, FIX, call("run_command", command="pip install x", network=True), DONE, call("finish", summary="s", unverified_reason="no tests ran")]
    r = sdlc(place, "-p", "Fix add")
    assert r.returncode == 2 and "Not verified: no tests ran" in r.stdout
    assert "did not allow" in json.dumps(provider.requests[-1]["messages"])  # nobody is there to approve network access


def watch_from_the_browser(data, monkeypatch):
    """The same session, seen by a server that did not start it."""
    monkeypatch.setenv("DATA_DIR", data)
    get_settings.cache_clear()
    with signed_in() as c:
        (session,) = c.get("/api/v1/sessions").json()
        assert session["elsewhere"] and session["status"] == "waiting"  # and starting the server did not end it
        url = f"/api/v1/sessions/{session['id']}"
        for r in (c.post(f"{url}/cancel"), c.post(f"{url}/messages", json={"text": "hi"}), c.post(f"{url}/undo"), c.delete(url)):
            assert r.status_code == 409, r.text


@needs_venv
def test_a_conversation(place, provider, monkeypatch):
    connect(place, provider)
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(place[0])
        os.execve(SDLC, ["sdlc", "--permission", "ask"], place[1])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
    seen, mark = "", 0

    def until(pattern, seconds=30):
        nonlocal seen, mark
        end = time.time() + seconds
        while time.time() < end:
            if m := re.search(pattern, seen[mark:]):
                mark += m.end()
                return
            if select.select([fd], [], [], 0.1)[0]:
                data = os.read(fd, 65536)
                if b"\x1b[6n" in data:
                    os.write(fd, b"\x1b[1;1R")
                seen += PLAIN.sub("", data.decode("utf-8", "replace"))
        raise AssertionError(f"{pattern!r} never appeared after:\n{seen[-1500:]}")

    def say(text):
        time.sleep(0.2)
        os.write(fd, text.encode() + b"\r")
    try:
        until(r"/help\s+lists")
        provider.script = [READ, FIX, TEST, DONE]
        say("Fix add")
        until("Change calc.py")
        until(r"\+    return a \+ b")
        until("Allow\\?")
        assert "a - b" in (place[0] / "calc.py").read_text()
        watch_from_the_browser(place[1]["DATA_DIR"], monkeypatch)
        say("y")
        until("Run this command")
        until("Allow\\?")
        say("a")
        until("Done and checked")
        assert "a + b" in (place[0] / "calc.py").read_text()
        say("/undo")
        until("restored calc.py")
        assert "a - b" in (place[0] / "calc.py").read_text()
        say("/nonsense")
        until("There is no /nonsense")
        say("/exit")
        until("sdlc -c")
    finally:
        os.close(fd)
        os.kill(pid, 9) if os.waitpid(pid, os.WNOHANG) == (0, 0) else None


@needs_venv
def test_it_will_not_run_in_the_home_folder(place):
    place[1]["HOME"] = str(place[0])
    r = sdlc(place, "-p", "x")
    assert r.returncode == 1 and "not a project folder" in r.stderr


def test_arguments(monkeypatch):
    a = cli.parse(["-C", "/x", "--plan", "fix", "the", "bug"])
    assert (a.folder, a.plan, a.task, a.command) == ("/x", True, ["fix", "the", "bug"], "")
    assert cli.parse(["undo"]).command == "undo" and cli.parse(["undo", "the", "rename"]).task == ["undo", "the", "rename"]
    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    assert cli.key_from_environment(None) is None
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")
    assert cli.key_from_environment(None) == ("groq", "GROQ_API_KEY", "gsk_x") and cli.key_from_environment("openai") is None
