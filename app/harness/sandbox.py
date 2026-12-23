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

from app.config import PROJECT_ROOT, get_settings


@lru_cache()
def sandbox_mode() -> str:
    """The mode in effect. 'off' means there is no shell because nothing here can contain it."""
    want = get_settings().sandbox_mode.lower()
    if want != "auto":
        return want
    if shutil.which("docker"):
        try:
            if subprocess.run(["docker", "info"], capture_output=True, timeout=5).returncode == 0:
                return "docker"
        except (subprocess.TimeoutExpired, OSError):
            pass
    if shutil.which("bwrap"):  # installed is not enough: containers and some distributions block the namespaces it needs
        try:
            probe = ["bwrap", "--ro-bind", "/", "/", "--proc", "/proc", "--unshare-all", "true"]
            if subprocess.run(probe, capture_output=True, timeout=5).returncode == 0:
                return "bwrap"
        except (subprocess.TimeoutExpired, OSError):
            pass
    if sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec"):
        return "seatbelt"
    return "off"


def clean_env(home: Path, workdir: Optional[Path] = None, own_folder: bool = False) -> Dict[str, str]:
    """No inherited variables: the server's own environment holds its keys. The project's own tools come first on the
    PATH. In the user's own folder their tools beat ours; elsewhere ours do, so that pytest is always there."""
    ours, theirs = [str(Path(sys.prefix) / "bin")], [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    project = [str(p) for d in (".venv/bin", "venv/bin", "node_modules/.bin") if workdir and (p := Path(workdir) / d).is_dir()]
    path = os.pathsep.join(dict.fromkeys(
        project + (theirs + ours if own_folder else ours + theirs) + ["/usr/local/bin", "/usr/bin", "/bin"]))
    return {"PATH": path, "HOME": str(home), "TMPDIR": str(home), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "CI": "1",
            "TERM": "dumb", "NO_COLOR": "1", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0", "PAGER": "cat"}


def _readable_toolchains() -> List[str]:
    """Interpreters often live in the home folder, which is otherwise hidden from commands."""
    home = Path.home()
    keep = {sys.prefix, sys.base_prefix, os.path.realpath(sys.base_prefix)}
    keep |= {str(home / d) for d in (".cargo/bin", ".rustup", ".nvm/versions", ".pyenv/versions", ".local/share/uv/python",
                                     ".volta/tools", "go/bin", ".bun/bin")}
    return sorted(p for p in keep if os.path.isdir(p))


def wrap(argv: List[str], workdir: Path, home: Path, mode: Optional[str] = None, net: Optional[bool] = None) -> List[str]:
    """Put `argv` inside the sandbox. Only `workdir` and `home` are writable, and never the repository's .git, where a
    planted hook or config entry would run outside the sandbox the next time the user calls git."""
    mode = mode or sandbox_mode()
    net = get_settings().network == "on" if net is None else net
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
        # The last matching rule wins, so the broad denials come first.
        hidden = {os.path.realpath(Path.home()), os.path.realpath(PROJECT_ROOT),
                  os.path.realpath(Path(get_settings().data_dir).expanduser())}
        q = lambda p: '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
        rules = ["(version 1)", "(allow default)", "(deny file-write*)",
                 *(f"(deny file-read* (subpath {q(p)}))" for p in sorted(hidden)), "(allow file-read-metadata)",
                 *(f"(allow file-read* (subpath {q(p)}))" for p in _readable_toolchains()),
                 f"(allow file-read* file-write* (subpath {q(work)}))",
                 *([f"(deny file-write* (subpath {q(git)}))"] if git else []),
                 *([f"(deny file-read* file-write* (subpath {q(data)}))"] if data else []),
                 f"(allow file-read* file-write* (subpath {q(home)}))",
                 '(allow file-write* (literal "/dev/null") (literal "/dev/tty") (literal "/dev/stdout") (literal "/dev/stderr"))']
        # Without these a command could ask launchd, Finder or the keychain to act for it outside the sandbox.
        rules += ["(deny mach-lookup)", "(deny job-creation)", "(deny appleevent-send)", "(deny signal)",
                  "(allow signal (target same-sandbox))",
                  '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo") '
                  '(global-name "com.apple.system.logger") (global-name "com.apple.system.notification_center"))']
        if net:  # certificate checks go through a system service
            rules.append('(allow mach-lookup (global-name "com.apple.trustd") (global-name "com.apple.trustd.agent") '
                         '(global-name "com.apple.SystemConfiguration.configd") (global-name "com.apple.dnssd.service"))')
        else:
            rules.append("(deny network*)")
        return ["/usr/bin/sandbox-exec", "-p", "\n".join(rules), *argv]
    if mode == "none":
        return argv
    raise RuntimeError("No sandbox is available on this server, so commands are turned off. "
                       "Start Docker, install bubblewrap, or set SANDBOX_MODE=none to run without one.")


async def run_shell(command: str, workdir: Path, home: Path, timeout: float, max_bytes: int = 200_000, net: Optional[bool] = None,
                    own_folder: bool = False) -> Tuple[int, str, bool]:
    """Run a bash command. Returns (exit code, combined output, timed out). Kills the whole process group on the way out."""
    argv = wrap(["bash", "-o", "pipefail", "-c", command], workdir, home, net=net)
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
