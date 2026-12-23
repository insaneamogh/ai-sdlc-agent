"""Installs what a repository's tests need, without running any code from its packages.

Only names and versions from the public registries are installed: Python wheels (never
source packages, whose setup runs code), npm packages without their install scripts, and Go
modules. The repository itself is not installed; its tests import it from the working copy.
An environment is built once per set of requirements and is read-only afterwards.
"""

import configparser
import hashlib
import json
import os
import re
import shutil
import threading
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

from packaging.requirements import InvalidRequirement, Requirement

from app.config import Settings
from app.services import sandbox
from app.utils.logger import logger

KEEP = 20  # environments on disk
VERSION = 1
REQUIREMENTS = re.compile(
    r"^(requirements([-_.](dev|test|tests|testing|ci))?|(dev|test|tests)[-_]requirements"
    r"|requirements/(base|main|dev|test|tests|testing|ci))\.(txt|in)$"
)
TEST_GROUPS = {"test", "tests", "testing", "dev", "develop"}
NPM_REGISTRY = "registry.npmjs.org"
_locks: Dict[str, threading.Lock] = defaultdict(threading.Lock)


@dataclass
class Environment:
    """What a test run can use besides the working copy."""

    folders: Dict[str, Path] = field(default_factory=dict)  # python, node or go -> folder
    problems: List[str] = field(default_factory=list)  # why something is missing


def _read(path: Path) -> str:
    try:
        return path.read_text("utf-8") if path.is_file() and path.stat().st_size < 5_000_000 else ""
    except UnicodeDecodeError:
        return ""


# -- what a repository asks for ----------------------------------------------


def _requirement_lines(root: Path, path: Path, seen: set) -> Iterable[str]:
    """Lines of a requirements file, following `-r` inside the repository."""
    path = path.resolve()
    if path in seen or not path.is_relative_to(root):
        return
    seen.add(path)
    for line in _read(path).replace("\\\n", " ").splitlines():
        line = re.split(r"(?:^|\s)#", line)[0].strip()
        include = re.match(r"(?:-r|--requirement)[ =]?(\S+)", line)
        if include:
            yield from _requirement_lines(root, path.parent / include[1], seen)
        elif line:
            yield re.split(r"\s--", line)[0].strip()  # without --hash and other options


def _poetry(name: str, value) -> str:
    """A Poetry dependency as a standard requirement."""
    extras = ""
    if isinstance(value, dict):
        if "version" not in value:
            return f"{name} @ unsupported"  # a path, git or url dependency
        extras = f"[{','.join(value['extras'])}]" if value.get("extras") else ""
        value = value["version"]
    if not isinstance(value, str):
        return f"{name} @ unsupported"
    specifiers = []
    for part in (p.strip() for p in value.split(",")):
        match = re.fullmatch(r"([\^~])\s*(\d+(?:\.\d+)*)(.*)", part)
        if match:
            numbers = [int(n) for n in match[2].split(".")]
            keep = (
                min(1, len(numbers) - 1)
                if match[1] == "~"
                else next((i for i, n in enumerate(numbers) if n), len(numbers) - 1)
            )
            upper = [*numbers[:keep], numbers[keep] + 1]
            specifiers.append(f">={match[2]}{match[3]},<{'.'.join(map(str, upper))}")
        elif re.match(r"\d", part):
            specifiers.append(f"=={part}")
        elif part != "*":
            specifiers.append(part)
    return f"{name}{extras}{','.join(specifiers)}"


def python_requirements(root: Path) -> tuple[List[str], List[str]]:
    """(requirements to install, entries that are not supported)."""
    root = root.resolve()
    lines: List[str] = []
    seen: set = set()
    for path in sorted([*root.glob("*.txt"), *root.glob("*.in"), *root.glob("requirements/*")]):
        name = path.relative_to(root).as_posix()
        # A .in file is the source of the pinned .txt next to it.
        if REQUIREMENTS.match(name) and not (path.suffix == ".in" and path.with_suffix(".txt").exists()):
            lines += _requirement_lines(root, path, seen)
    try:
        data = tomllib.loads(_read(root / "pyproject.toml"))
    except tomllib.TOMLDecodeError:
        data = {}
    project = data.get("project", {})
    lines += project.get("dependencies", [])
    groups = {**project.get("optional-dependencies", {}), **data.get("dependency-groups", {})}

    def group(name: str, depth: int = 0) -> Iterable[str]:
        for item in groups.get(name, []):
            if isinstance(item, str):
                yield item
            elif depth < 5 and "include-group" in item:
                yield from group(item["include-group"], depth + 1)

    for name in groups:
        if name.lower() in TEST_GROUPS:
            lines += group(name)
    poetry = data.get("tool", {}).get("poetry", {})
    tables = [poetry.get("dependencies", {}), poetry.get("dev-dependencies", {})]
    tables += [g.get("dependencies", {}) for n, g in poetry.get("group", {}).items() if n.lower() in TEST_GROUPS]
    lines += [_poetry(n, v) for table in tables for n, v in table.items() if n.lower() != "python"]
    setup = configparser.ConfigParser(interpolation=None)
    try:
        setup.read_string(_read(root / "setup.cfg"))
        lines += setup.get("options", "install_requires", fallback="").splitlines()
        for name in TEST_GROUPS:
            lines += setup.get("options.extras_require", name, fallback="").splitlines()
    except configparser.Error:
        pass

    own = re.sub(r"[-_.]+", "-", str(project.get("name", ""))).lower()
    wanted, unsupported = [], []
    for line in dict.fromkeys(item.strip() for item in lines):
        if not line or line.startswith(("--", "-i ", "-f ", "-c ")):
            continue
        try:
            requirement = Requirement(line)
        except InvalidRequirement:
            if line not in ("-e .", "."):  # the repository itself is on the path already
                unsupported.append(line)
            continue
        if requirement.url:
            unsupported.append(line)
        elif re.sub(r"[-_.]+", "-", requirement.name).lower() != own:
            wanted.append(str(requirement))
    return wanted, unsupported


def _package(root: Path) -> dict:
    try:
        data = json.loads(_read(root / "package.json") or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def node_dependencies(root: Path) -> Dict[str, str]:
    data = _package(root)
    tables = (data.get(key) or {} for key in ("dependencies", "devDependencies", "optionalDependencies"))
    return {name: str(version) for table in tables for name, version in table.items()}


def _npm_problem(dependencies: Dict[str, str], lock: str) -> Optional[str]:
    """Anything npm would fetch from somewhere else than its registry."""
    for name, version in dependencies.items():
        if re.search(r"[:/]", version) and not re.match(r"npm:(@[\w.-]+/)?[\w.-]+(@[^:/]*)?$", version):
            return f"{name} does not come from the npm registry ({version[:80]})"
    if lock:
        try:
            packages = json.loads(lock).get("packages", {})
        except ValueError:
            return "package-lock.json is not valid"
        for name, entry in packages.items():
            source = entry.get("resolved", "")
            if entry.get("link") or (source and urlsplit(source)[:2] != ("https", NPM_REGISTRY)):
                return f"{name} does not come from the npm registry"
    return None


# -- building ----------------------------------------------------------------


def _run(settings: Settings, mode: str, folder: Path, *commands: List[str]) -> Optional[str]:
    """Run install commands in `folder`. The last lines of the output when one fails."""
    for command in commands:
        code, output = sandbox.install_command(command, folder, settings.install_timeout_seconds, mode)
        if code != 0:
            lines = [line.strip() for line in output.splitlines() if line.strip() and "notice" not in line]
            errors = [line for line in lines if re.search(r"error", line, re.I)] or lines
            return " ".join(errors[-2:])[-300:] or f"timed out after {settings.install_timeout_seconds}s"
    return None


def _cached(
    settings: Settings, mode: str, kind: str, files: Dict[str, str], commands: List[List[str]], result: Environment
):
    """Build the environment for `files`, or reuse it, and add it to `result`."""
    base = Path(settings.data_dir).resolve() / "environments"
    where = settings.sandbox_image if mode == "docker" else "host"
    text = json.dumps([VERSION, kind, where, files, commands], sort_keys=True)
    folder = base / f"{kind}-{hashlib.sha256(text.encode()).hexdigest()[:24]}"
    with _locks[folder.name]:
        if not (folder / ".ready").exists():
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            for name, content in files.items():
                (folder / name).write_text(content, "utf-8")
            logger.info(f"Installing {kind} dependencies")
            problem = _run(settings, mode, folder, *commands)
            if problem:
                shutil.rmtree(folder, ignore_errors=True)
                result.problems.append(f"{kind} dependencies could not be installed: {problem}")
                return
            (folder / ".ready").touch()
        os.utime(folder)
    result.folders[kind] = folder
    others = sorted((p for p in base.iterdir() if (p / ".ready").exists()), key=lambda p: -p.stat().st_mtime)
    for old in others[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)


def prepare(root: Path, tests: Iterable[str], settings: Settings, mode: str) -> Environment:
    """The environment for running `tests` of the working copy at `root`."""
    result = Environment()
    tests = list(tests)
    if not settings.install_dependencies or mode == "off":
        return result
    if any(p.endswith(".py") for p in tests):
        wanted, unsupported = python_requirements(root)
        if unsupported:
            result.problems.append(f"not installed, because only published packages are: {', '.join(unsupported[:5])}")
        if wanted:
            pip = ["python", "-m", "pip", "--python", "env/bin/python", "install", "--only-binary", ":all:"]
            pip += ["--no-input", "--disable-pip-version-check", "--no-cache-dir", "-q", "-r", "requirements.txt"]
            files = {"requirements.txt": "\n".join([*wanted, "pytest"]) + "\n"}
            _cached(settings, mode, "python", files, [["python", "-m", "venv", "--without-pip", "env"], pip], result)
    if any(re.search(r"\.[cm]?[jt]sx?$", p) for p in tests) and node_dependencies(root):
        package, lock = _read(root / "package.json"), _read(root / "package-lock.json")
        problem = _npm_problem(node_dependencies(root), lock)
        if problem:
            result.problems.append(f"node dependencies could not be installed: {problem}")
        else:
            files = {"package.json": package, **({"package-lock.json": lock} if lock else {})}
            command = ["npm", "ci" if lock else "install", "--ignore-scripts", "--no-audit", "--no-fund"]
            command += [f"--registry=https://{NPM_REGISTRY}/", "--cache=.npm-cache", "--loglevel=error"]
            _cached(settings, mode, "node", files, [command], result)
    if any(p.endswith(".go") for p in tests) and re.search(r"^\s*require\b", _read(root / "go.mod"), re.M):
        files = {name: _read(root / name) for name in ("go.mod", "go.sum") if _read(root / name)}
        _cached(settings, mode, "go", files, [["go", "mod", "download"]], result)
    return result


def has(folder: Optional[Path], package: str) -> bool:
    return bool(folder and (folder / "node_modules" / package / "package.json").exists())
