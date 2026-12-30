"""The little that everything here needs from git. Kept apart so that a hook starts quickly."""

import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None


class NotHere(Exception):
    """There is nothing to work with."""


def git(folder: Path, *args: str) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        done = subprocess.run(["git", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false", *args], cwd=folder, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, env=env)
    except NotADirectoryError:
        raise NotHere(f"{folder} is not a folder") from None
    if done.returncode:
        raise NotHere(done.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or "git failed")
    return done.stdout.decode("utf-8", "replace")


@contextmanager
def alone(folder: Path) -> Iterator[Path]:
    """Our own place inside .git, for one process at a time. Agents work side by side, and none may lose the notes of another."""
    place = common_dir(folder) / "sdlc"
    place.mkdir(mode=0o700, exist_ok=True)
    with open(place / "lock", "w") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield place


def common_dir(folder: Path) -> Path:
    """The .git folder that all worktrees of a repository share."""
    return Path(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())


def tracked(root: Path, name: str) -> bool:
    return bool(git(root, "ls-files", "--", name).strip())


def branch(folder: Path) -> str:
    try:
        return git(folder, "symbolic-ref", "--short", "-q", "HEAD").strip()
    except NotHere:
        return ""


def uncommitted(folder: Path) -> list:
    return [line[3:] for line in git(folder, "status", "--porcelain", "--untracked-files=normal").split("\n") if line]
