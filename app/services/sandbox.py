"""Runs commands on code nobody has reviewed yet.

- bubblewrap (Linux): a command sees only system libraries, this Python environment and its
  own workspace. It has no network and no view of other processes or the app's data.
- seatbelt (macOS): the same limits on files and network, set by the system for this command.
- docker (any system): the same in a throwaway container, with memory and process limits.
- host: directly on this machine. Only for the owner, with RUN_GENERATED_TESTS=true.

Commands name their program as `python`, `node`, `npm` or `go`; each mode finds its own.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.config import PROJECT_ROOT, Settings, get_settings

MAX_OUTPUT_CHARS = 8_000
WORK, ENV = "/work", "/env"  # inside a container
Folders = Dict[str, Path]  # python, node or go -> an environment built by environments.py


def _limits() -> None:
    import resource  # POSIX only

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (50 * 1024 * 1024,) * 2)


def _bubblewrap(command: List[str], cwd: Path, writable: bool, folders: Folders) -> List[str]:
    readable = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/alternatives", "/etc/localtime"]
    readable += [sys.prefix, sys.base_prefix, *map(str, folders.values())]
    for tool in ("node", command[0]):
        found = shutil.which(tool)
        if found:
            folder = Path(found).resolve().parent
            readable.append(str(folder.parent if folder.name == "bin" else folder))
    wrapped = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    wrapped += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in dict.fromkeys(readable):
        if path != "/":
            wrapped += ["--ro-bind-try", path, path]
    wrapped += ["--ro-bind", str(Path(__file__).with_name("sandbox_hosts")), "/etc/hosts"]
    wrapped += ["--bind" if writable else "--ro-bind", str(cwd), str(cwd)]
    if "node" in folders:
        wrapped += ["--ro-bind", str(folders["node"] / "node_modules"), str(cwd / "node_modules")]
    return [*wrapped, "--chdir", str(cwd), "--", *command]


def seatbelt(command: List[str], rules: List[Tuple[str, str]], network: bool = False) -> List[str]:
    """Wrap `command` for macOS. Rules are (hide | read | write | freeze, folder); a later one wins over an earlier one."""

    def quoted(path: str) -> str:
        return '"' + os.path.realpath(path).replace("\\", "\\\\").replace('"', '\\"') + '"'

    kinds = {
        "hide": "deny file-read* file-write*",
        "read": "allow file-read*",
        "write": "allow file-read* file-write*",
        "freeze": "deny file-write*",
    }
    profile = ["(version 1)", "(allow default)", "(deny file-write*)"]
    profile += [f"({kinds[kind]} (subpath {quoted(path)}))" for kind, path in rules]
    devices = " ".join(f'(literal "/dev/{name}")' for name in ("null", "tty", "stdout", "stderr"))
    profile += ["(allow file-read-metadata)", f"(allow file-write* {devices})"]
    # Without these a command could ask launchd, Finder or the keychain to act for it outside the sandbox.
    profile += ["(deny mach-lookup)", "(deny job-creation)", "(deny appleevent-send)", "(deny signal)"]
    profile += ["(allow signal (target same-sandbox))"]
    services = ["com.apple.system.opendirectoryd.libinfo", "com.apple.system.logger"]
    services += ["com.apple.system.notification_center"]
    if network:  # certificate checks go through a system service
        services += ["com.apple.trustd", "com.apple.trustd.agent", "com.apple.SystemConfiguration.configd"]
        services += ["com.apple.dnssd.service"]
    else:
        profile.append("(deny network*)")
    profile.append("(allow mach-lookup " + " ".join(f'(global-name "{name}")' for name in services) + ")")
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(profile), *command]


@lru_cache
def seatbelt_available() -> bool:
    if sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"):
        return False
    try:
        return subprocess.run(seatbelt(["/usr/bin/true"], []), capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _seatbelt(command: List[str], cwd: Path, writable: bool, folders: Folders, scratch: str) -> List[str]:
    hidden = [str(Path.home()), str(PROJECT_ROOT), str(Path(get_settings().data_dir).resolve()), tempfile.gettempdir()]
    readable = [sys.prefix, sys.base_prefix, os.path.realpath(sys.base_prefix), *map(str, folders.values())]
    for tool in ("node", command[0]):
        found = shutil.which(tool)
        if found:
            folder = Path(found).resolve().parent
            readable.append(str(folder.parent if folder.name == "bin" else folder))
    rules = [("hide", p) for p in hidden] + [("read", p) for p in readable if p not in ("/", *hidden)]
    return seatbelt(command, [*rules, ("write" if writable else "read", str(cwd)), ("write", scratch)])


def _docker(command: List[str], cwd: Path, writable: bool, folders: Folders, name: str, network: bool) -> List[str]:
    wrapped = ["docker", "run", "--rm", "--init", "--name", name, "--read-only", "--tmpfs", "/tmp:exec"]
    wrapped += ["--network", "bridge" if network else "none", "--cap-drop", "ALL"]
    wrapped += ["--security-opt", "no-new-privileges", "--memory", "3g", "--pids-limit", "512"]
    wrapped += ["--user", f"{os.getuid()}:{os.getgid()}", "--workdir", WORK]
    wrapped += ["--volume", f"{cwd}:{WORK}{'' if writable else ':ro'}"]
    for kind, folder in folders.items():
        wrapped += ["--volume", f"{folder}:{ENV}/{kind}:ro"]
    if "node" in folders:
        wrapped += ["--volume", f"{folders['node'] / 'node_modules'}:{WORK}/node_modules:ro"]
    variables = _variables(WORK, {kind: f"{ENV}/{kind}" for kind in folders})
    if network:
        variables["GOPROXY"] = "https://proxy.golang.org"
        certificates = _certificates()
        if certificates:
            wrapped += ["--volume", f"{certificates}:/certificates.pem:ro"]
            variables.update(_trust("/certificates.pem"))
    for key, value in variables.items():
        wrapped += ["--env", f"{key}={value}"]
    return [*wrapped, get_settings().sandbox_image, *command]


def _variables(cwd: str, folders: Dict[str, str]) -> Dict[str, str]:
    """A clean environment: this process's own holds credentials."""
    modules = f"{folders['go']}/modules" if "go" in folders else "/tmp/go/modules"
    return {
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": f"{cwd}:{cwd}/src",
        "GOMODCACHE": modules,
        "GOCACHE": "/tmp/go-build",
        "GOPATH": "/tmp/go",
        "GOPROXY": "off",
        "GOTOOLCHAIN": "local",
        "GOTELEMETRY": "off",
        "CGO_ENABLED": "0",
        "CI": "1",
    }


def _certificates() -> Optional[str]:
    """A certificate bundle this machine was told to trust, as company networks need."""
    names = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")
    return next((os.environ[n] for n in names if os.path.isfile(os.environ.get(n, ""))), None)


def _trust(path: str) -> Dict[str, str]:
    return dict.fromkeys(("SSL_CERT_FILE", "PIP_CERT", "NODE_EXTRA_CA_CERTS"), path)


@lru_cache
def available() -> bool:
    """Whether bubblewrap is installed and allowed to create namespaces here."""
    if not shutil.which("bwrap"):
        return False
    with tempfile.TemporaryDirectory() as folder:
        try:
            command = _bubblewrap([sys.executable, "-c", "pass"], Path(folder).resolve(), True, {})
            return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False


_docker_checks: Dict[str, Tuple[float, bool]] = {}


def docker_available(image: str) -> bool:
    """Whether Docker runs and has the sandbox image. Checked again after a while: both can change."""
    checked, result = _docker_checks.get(image, (0.0, False))
    if checked and time.monotonic() - checked < 30:
        return result
    result = False
    if shutil.which("docker"):
        try:
            done = subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=10)
            result = done.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    _docker_checks[image] = (time.monotonic(), result)
    return result


def execution_mode(settings: Settings) -> str:
    """How unreviewed code may run for this user: sandbox (bubblewrap), docker, host or off."""
    if settings.run_generated_tests == "false":
        return "off"
    if settings.sandbox in ("auto", "bubblewrap") and available():
        return "sandbox"
    if settings.sandbox in ("auto", "seatbelt") and seatbelt_available():
        return "sandbox"
    if settings.sandbox in ("auto", "docker") and docker_available(settings.sandbox_image):
        return "docker"
    return "host" if settings.run_generated_tests == "true" and settings.is_owner else "off"


def why_off(settings: Settings) -> str:
    if settings.run_generated_tests == "false":
        return "running code is turned off (RUN_GENERATED_TESTS=false)"
    if settings.is_owner:
        return "there is no sandbox here. Install bubblewrap on Linux, or run `make sandbox` with Docker running"
    return "this server has no sandbox to run code in"


def _program(command: List[str], folders: Folders, mode: str) -> List[str]:
    """The command with the right Python for this mode."""
    if command[0] != "python":
        return command
    if mode == "docker":
        python = f"{ENV}/python/env/bin/python" if "python" in folders else "python"
    else:
        python = str(folders["python"] / "env/bin/python") if "python" in folders else sys.executable
    return [python, *command[1:]]


def start(
    command: List[str], cwd: Path, mode: str, writable: bool = True, folders: Optional[Folders] = None, **streams
) -> subprocess.Popen:
    folders = folders or {}
    command = _program(command, folders, mode)
    options: dict = {"start_new_session": True} if os.name == "posix" else {}
    if mode == "docker":
        name = f"sdlc-{uuid.uuid4().hex[:16]}"
        process = subprocess.Popen(_docker(command, cwd, writable, folders, name, False), **streams, **options)
        process.container = name  # type: ignore[attr-defined]
        return process
    scratch = tempfile.mkdtemp(prefix="sdlc-home-") if mode == "sandbox" and sys.platform == "darwin" else None
    if mode == "sandbox" and not scratch:
        command = _bubblewrap(command, cwd, writable, folders)
    elif "node" in folders and not os.path.lexists(cwd / "node_modules"):
        (cwd / "node_modules").symlink_to(folders["node"] / "node_modules")
    variables = _variables(str(cwd), {kind: str(folder) for kind, folder in folders.items()})
    variables["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "/usr/bin:/bin")])
    if scratch:
        command = _seatbelt(command, cwd, writable, folders, scratch)
        variables.update(HOME=scratch, TMPDIR=scratch, GOCACHE=f"{scratch}/go-build", GOPATH=f"{scratch}/go")
        if "go" not in folders:
            variables["GOMODCACHE"] = f"{scratch}/go/modules"
    if mode == "host":
        variables.update(HOME=str(cwd), GOCACHE=str(cwd / ".sdlc-go-build"))
    if os.name == "posix":
        options["preexec_fn"] = _limits
    process = subprocess.Popen(command, cwd=cwd, env=variables, **streams, **options)
    process.scratch = scratch  # type: ignore[attr-defined]
    return process


def stop(process: subprocess.Popen) -> None:
    """End the command and anything it left running."""
    container = getattr(process, "container", None)
    if container and process.poll() is None:  # ending the client would leave the container running
        subprocess.run(["docker", "kill", container], capture_output=True, timeout=30)
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.kill()
    process.wait()
    if getattr(process, "scratch", None):
        shutil.rmtree(process.scratch, ignore_errors=True)


def _finish(start_process, timeout: int, max_output: int) -> Tuple[Optional[int], str]:
    with tempfile.TemporaryFile() as output:
        process = start_process(stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        try:
            code: Optional[int] = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            stop(process)
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - max_output))
        return code, output.read().decode("utf-8", errors="replace")


def run_command(
    command: List[str],
    cwd: Path,
    timeout: int,
    mode: str = "host",
    max_output: int = MAX_OUTPUT_CHARS,
    folders: Optional[Folders] = None,
) -> Tuple[Optional[int], str]:
    """(exit code, end of the output). The code is None after a timeout."""
    code, output = _finish(lambda **s: start(command, cwd, mode, folders=folders, **s), timeout, max_output)
    return code, output.replace(str(cwd) + "/", "").replace(WORK + "/", "")


def install_command(command: List[str], folder: Path, timeout: int, mode: str) -> Tuple[Optional[int], str]:
    """Run a package manager in `folder`, with network. Only for commands that run no package code."""
    if mode == "docker":
        name = f"sdlc-{uuid.uuid4().hex[:16]}"

        def launch(**streams):
            wrapped = _docker(command, folder, True, {}, name, True)
            position = wrapped.index(get_settings().sandbox_image)
            wrapped[position:position] = ["--env", f"GOMODCACHE={WORK}/modules"]
            process = subprocess.Popen(wrapped, start_new_session=True, **streams)
            process.container = name
            return process

        return _finish(launch, timeout, MAX_OUTPUT_CHARS)
    passed = {
        k: v for k, v in os.environ.items() if k.lower() in ("https_proxy", "http_proxy", "no_proxy", "path", "lang")
    }
    variables = {
        **passed,
        **(_trust(certificates) if (certificates := _certificates()) else {}),
        "HOME": str(folder),
        "GOMODCACHE": str(folder / "modules"),
        "GOCACHE": str(folder / "go-build"),
        "GOPATH": str(folder / "go"),
        "GOPROXY": "https://proxy.golang.org",
        "GOTOOLCHAIN": "local",
    }

    def launch_here(**streams):
        return subprocess.Popen(
            _program(command, {}, mode), cwd=folder, env=variables, start_new_session=os.name == "posix", **streams
        )

    return _finish(launch_here, timeout, MAX_OUTPUT_CHARS)
