"""Runs commands on code nobody has reviewed yet.

With bubblewrap (Linux) a command sees only system libraries, this Python environment and
its own workspace. It has no network and no view of other processes or the app's data.
Without it, commands can only run directly on the host, which is limited to the owner and
needs RUN_GENERATED_TESTS=true.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from app.config import Settings

MAX_OUTPUT_CHARS = 8_000


def _limits() -> None:
    import resource  # POSIX only

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (50 * 1024 * 1024,) * 2)


def _isolated(command: List[str], cwd: Path, writable: bool = True) -> List[str]:
    readable = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/alternatives", "/etc/localtime"]
    readable += [sys.prefix, sys.base_prefix]
    for tool in ("node", command[0]):
        found = shutil.which(tool)
        if found:
            folder = Path(found).resolve().parent
            readable.append(str(folder.parent if folder.name == "bin" else folder))
    wrapped = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    for path in dict.fromkeys(readable):
        if path != "/":
            wrapped += ["--ro-bind-try", path, path]
    return wrapped + ["--bind" if writable else "--ro-bind", str(cwd), str(cwd), "--chdir", str(cwd), "--", *command]


@lru_cache
def available() -> bool:
    """Whether bubblewrap is installed and allowed to create namespaces here."""
    if not shutil.which("bwrap"):
        return False
    with tempfile.TemporaryDirectory() as folder:
        try:
            command = _isolated([sys.executable, "-c", "pass"], Path(folder).resolve())
            return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False


def execution_mode(settings: Settings) -> str:
    """How unreviewed code may run for this user: sandbox, host or off."""
    if settings.run_generated_tests == "false":
        return "off"
    if available():
        return "sandbox"
    return "host" if settings.run_generated_tests == "true" and settings.is_owner else "off"


def why_off(settings: Settings) -> str:
    if settings.run_generated_tests == "false":
        return "running code is turned off (RUN_GENERATED_TESTS=false)"
    if settings.is_owner:
        return "there is no sandbox here. Install bubblewrap (Linux), or set RUN_GENERATED_TESTS=true to run on this machine"
    return "this server has no sandbox to run code in"


def environment(cwd: Path) -> dict:
    """A clean environment: this process's own holds credentials."""
    return {
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "/usr/bin:/bin")]),
        "HOME": str(cwd),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([str(cwd), str(cwd / "src")]),
    }


def start(command: List[str], cwd: Path, mode: str, writable: bool = True, **streams) -> subprocess.Popen:
    return subprocess.Popen(
        _isolated(command, cwd, writable) if mode == "sandbox" else command,
        cwd=cwd,
        env=environment(cwd),
        **streams,
        **({"start_new_session": True, "preexec_fn": _limits} if os.name == "posix" else {}),
    )


def stop(process: subprocess.Popen) -> None:
    """End the command and anything it left running."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.kill()
    process.wait()


def run_command(
    command: List[str], cwd: Path, timeout: int, mode: str = "host", max_output: int = MAX_OUTPUT_CHARS
) -> Tuple[Optional[int], str]:
    """(exit code, end of the output). The code is None after a timeout."""
    with tempfile.TemporaryFile() as output:
        process = start(command, cwd, mode, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        try:
            code: Optional[int] = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            stop(process)
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - max_output))
        return code, output.read().decode("utf-8", errors="replace").replace(str(cwd) + "/", "")
