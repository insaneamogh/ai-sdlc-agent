"""Runs commands the model writes, away from this server's files, keys and network."""

import asyncio
import os
import shutil
import signal
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.config import PROJECT_ROOT, Settings, get_settings
from app.services import sandbox as test_sandbox


def sandbox_mode(settings: Settings) -> str:
    """How this user's commands run: docker, bwrap, seatbelt, none (nothing around them, so each one is asked for) or off."""
    if settings.run_generated_tests == "false":
        return "off"
    if settings.sandbox in ("auto", "bubblewrap") and test_sandbox.available() and sys.platform != "darwin":
        return "bwrap"
    if settings.sandbox in ("auto", "seatbelt") and test_sandbox.seatbelt_available():
        return "seatbelt"
    if settings.sandbox in ("auto", "docker") and test_sandbox.docker_available(settings.sandbox_image):
        return "docker"
    return "none" if settings.run_generated_tests == "true" and settings.is_owner else "off"


def network_policy(settings: Settings) -> str:
    """off, ask (a person approves each command that needs it) or on."""
    if not settings.is_owner:
        return "off"
    return settings.sandbox_network or "ask"


_LOCALE = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"


@lru_cache
def _runs_tests(path: str) -> bool:
    python = shutil.which("python", path=path) or shutil.which("python3", path=path)
    try:
        return bool(python) and subprocess.run([python, "-c", "import pytest"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def clean_env(home: Path, workdir: Optional[Path] = None, own_folder: bool = False) -> Dict[str, str]:
    """No inherited variables: the server's own environment holds its keys. The project's own tools come first on the
    PATH. In the user's own folder their Python beats ours when it can run tests; otherwise ours is there for that."""
    ours, theirs = [str(Path(sys.prefix) / "bin")], [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    installed = [str(Path(home) / ".local" / "bin")]  # where pip puts the commands of what it installs
    project = [str(p) for d in (".venv/bin", "venv/bin", "node_modules/.bin") if workdir and (p := Path(workdir) / d).is_dir()]
    path = os.pathsep.join(dict.fromkeys(
        project + installed + (theirs + ours if own_folder and _runs_tests(os.pathsep.join(theirs)) else ours + theirs) + ["/usr/local/bin", "/usr/bin", "/bin"]))
    return {"PATH": path, "HOME": str(home), "TMPDIR": str(home), "LANG": _LOCALE, "LC_ALL": _LOCALE, "CI": "1",
            "TERM": "dumb", "NO_COLOR": "1", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0", "PAGER": "cat"}


def _readable_toolchains() -> List[str]:
    """Interpreters often live in the home folder, which is otherwise hidden from commands."""
    home = Path.home()
    keep = {sys.prefix, sys.base_prefix, os.path.realpath(sys.base_prefix)}
    keep |= {str(home / d) for d in (".cargo/bin", ".rustup", ".nvm/versions", ".pyenv/versions", ".local/share/uv/python",
                                     ".volta/tools", "go/bin", ".bun/bin")}
    return sorted(p for p in keep if os.path.isdir(p))


def wrap(argv: List[str], workdir: Path, home: Path, mode: str, net: bool = False) -> List[str]:
    """Put `argv` inside the sandbox. Only `workdir` and `home` are writable, and never the repository's .git, where a
    planted hook or config entry would run outside the sandbox the next time the user calls git."""
    work, home = os.path.realpath(workdir), os.path.realpath(home)
    git = os.path.join(work, ".git")
    git = git if os.path.lexists(git) else ""
    data = os.path.realpath(Path(get_settings().data_dir).expanduser())
    data = data if data.startswith(work + os.sep) else ""  # someone is working on this project itself
    if mode == "docker":
        return ["docker", "run", "--rm", "-i", "--init", "--network", "bridge" if net else "none", "--memory", "2g", "--cpus", "2",
                "--pids-limit", "512", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{work}:/work", *(["-v", f"{git}:/work/.git:ro"] if git else []),
                *(["--tmpfs", "/work" + data[len(work):]] if data else []), "-v", f"{home}:/tmp/home", "-w", "/work",
                "-e", "HOME=/tmp/home", "-e", "CI=1", "-e", "PYTHONDONTWRITEBYTECODE=1", get_settings().sandbox_image, *argv]
    if mode == "bwrap":
        ro = [x for p in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt", *_readable_toolchains())
              if os.path.exists(p) for x in ("--ro-bind", p, p)]
        return ["bwrap", *ro, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", work, work,
                *(["--ro-bind", git, git] if git else []), *(["--tmpfs", data] if data else []), "--bind", home, home,
                "--unshare-all", *(["--share-net"] if net else []), "--die-with-parent", "--new-session", "--chdir", work, *argv]
    if mode == "seatbelt":
        rules = [("hide", str(p)) for p in (Path.home(), PROJECT_ROOT, Path(get_settings().data_dir).expanduser())]
        rules += [("read", p) for p in _readable_toolchains()] + [("write", work)]
        rules += ([("freeze", git)] if git else []) + ([("hide", data)] if data else [])
        return test_sandbox.seatbelt(argv, [*rules, ("write", home)], net)
    if mode == "none":
        return argv
    raise RuntimeError("No sandbox is available here, so commands are turned off")


# Files of at most 2 GB, no crash dumps and, where the limit counts only this user, no endless forking.
_LIMITS = "ulimit -c 0 -f 2097152 2>/dev/null;" + (" ulimit -u 4096 2>/dev/null;" if sys.platform == "linux" else "")


async def run_shell(command: str, workdir: Path, home: Path, timeout: float, mode: str = "off", max_bytes: int = 200_000, net: bool = False,
                    own_folder: bool = False) -> Tuple[int, str, bool]:
    """Run a bash command. Returns (exit code, combined output, timed out). Kills the whole process group on the way out."""
    argv = wrap(["bash", "-o", "pipefail", "-c", f'{_LIMITS} eval "$1"', "command", command], workdir, home, mode, net)
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=workdir, env=clean_env(home, workdir, own_folder), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    head, tail, dropped = bytearray(), bytearray(), 0

    async def pump():
        nonlocal dropped
        while chunk := await proc.stdout.read(65536):
            room = max_bytes // 2 - len(head)
            if room > 0:
                head.extend(chunk[:room])
                chunk = chunk[room:]
            tail.extend(chunk)
            if len(tail) > max_bytes // 2:
                dropped += len(tail) - max_bytes // 2
                del tail[:len(tail) - max_bytes // 2]
        await proc.wait()

    timed_out = False
    try:
        await asyncio.wait_for(pump(), timeout)
    except asyncio.TimeoutError:
        timed_out = True
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        await proc.wait()
    middle = f"\n[{dropped} bytes not shown]\n".encode() if dropped else b""
    return (124 if timed_out else proc.returncode), (bytes(head) + middle + bytes(tail)).decode("utf-8", "replace"), timed_out


def scratch_home(run_dir: Path) -> Path:
    home = run_dir / "home"
    home.mkdir(parents=True, exist_ok=True)
    return home
