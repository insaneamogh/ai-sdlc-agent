"""Ways a stranger's repository or many requests at once could get around the rules."""

import asyncio
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.accounts import MAX_FAILURES, Accounts
from app.coding.graph import LiveGraph
from app.coding.manager import _conventions
from app.coding.workspace import Workspace, WorkspaceError
from app.config import get_settings
from app.errors import AuthError, RateLimitedError
from app.services.repo_context import RepoSnapshot


@pytest.fixture
def linked(tmp_path, monkeypatch):
    """A repository whose files are links to a secret next to it."""
    outside = tmp_path / "server"
    outside.mkdir()
    (outside / "secret.py").write_text("KEY = 'top secret'\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    os.symlink(outside / "secret.py", repo / "CLAUDE.md")
    os.symlink(outside / "secret.py", repo / "stolen.py")
    os.symlink("main.py", repo / "alias.py")
    monkeypatch.setenv("WORKSPACE_ALLOWED_ROOTS", str(tmp_path))
    get_settings.cache_clear()
    ws = Workspace(tmp_path / "run")
    asyncio.run(ws.create({"type": "local", "path": str(repo)}))
    return ws


def test_links_out_of_a_repository_are_never_read(linked):
    files = linked.files_now()
    assert files == ["alias.py", "main.py"]
    assert "secret" not in _conventions(linked.repo, files, 5000)
    snapshot = RepoSnapshot(linked.repo)
    assert snapshot.read("CLAUDE.md") is None and snapshot.read("stolen.py") is None
    assert snapshot.read("alias.py") == "x = 1\n"
    assert "top secret" not in LiveGraph(linked.repo, linked.files_now).overview(5000)


def test_a_folder_swapped_for_a_link_is_not_followed(linked, tmp_path):
    (linked.repo / "lib").mkdir()
    (linked.repo / "lib" / "secret.py").write_text("")
    asyncio.run(linked.tree())
    (linked.repo / "lib" / "secret.py").unlink()
    (linked.repo / "lib").rmdir()
    os.symlink(tmp_path / "server", linked.repo / "lib")
    assert "lib/secret.py" not in linked.files_now()


def test_attempts_sent_at_once_are_all_counted():
    accounts = Accounts(get_settings())

    def attempt(_):
        try:
            accounts.sign_in("ada@example.com", "wrong password")
        except RateLimitedError:
            return "limited"
        except AuthError:
            return "wrong"

    with ThreadPoolExecutor(16) as pool:
        answers = list(pool.map(attempt, range(30)))
    accounts.close()
    assert answers.count("wrong") == MAX_FAILURES


def test_a_clone_that_grows_too_big_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr("app.coding.workspace.MAX_CLONE", 1000)
    ws = Workspace(tmp_path)
    (tmp_path / "pack").write_bytes(b"x" * 2000)

    async def clone():
        await asyncio.sleep(60)

    started = time.monotonic()
    with pytest.raises(WorkspaceError, match="too big"):
        asyncio.run(ws._within_size(clone()))
    assert time.monotonic() - started < 10


def test_commands_cannot_write_endless_files(tmp_path):
    from app.coding.sandbox import run_shell, scratch_home

    code, out, _ = asyncio.run(run_shell("ulimit -f; printf 'a b'", tmp_path, scratch_home(tmp_path), 20, "none"))
    assert (code, out) == (0, "2097152\na b")
