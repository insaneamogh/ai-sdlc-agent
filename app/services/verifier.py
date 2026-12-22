"""Checks a change before it is called done.

`verified` requires every check to run and pass. Anything that could not be checked
makes the result `unverified`, with the reason.
"""

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

from app.config import Settings
from app.schemas.pipeline import Check, RequirementSpec, ResolvedFile, TestOutput, Verification
from app.services.repo_context import RepoSnapshot

MAX_OUTPUT_CHARS = 8_000
NODE_SUFFIXES = (".js", ".mjs", ".cjs")


def _limits() -> None:
    import resource  # POSIX only

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (50 * 1024 * 1024,) * 2)


def run_command(command: List[str], cwd: Path, timeout: int) -> Tuple[Optional[int], str]:
    """Run without this process's environment (which holds credentials). None means timeout."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([str(cwd), str(cwd / "src")]),
    }
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            **({"start_new_session": True, "preexec_fn": _limits} if os.name == "posix" else {}),
        )
        try:
            code: Optional[int] = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if os.name == "posix":  # also ends anything the command left running
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif code is None:
                process.kill()
            process.wait()
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - MAX_OUTPUT_CHARS))
        return code, output.read().decode("utf-8", errors="replace").replace(str(cwd) + "/", "")


def check_syntax(files: List[ResolvedFile], workspace: Path) -> Check:
    problems, checked, unchecked = [], 0, []
    for file in files:
        if file.content is None:
            continue
        path, suffix = file.filepath, Path(file.filepath).suffix
        try:
            if suffix == ".py":
                ast.parse(file.content, path)
            elif suffix == ".json":
                json.loads(file.content)
            elif suffix in NODE_SUFFIXES and shutil.which("node"):
                code, output = run_command(["node", "--check", path], workspace, 20)
                if code != 0:
                    raise ValueError(output or "node --check timed out")
            else:
                unchecked.append(path)
                continue
            checked += 1
        except (SyntaxError, ValueError) as exc:
            problems.append(f"{path}: {exc}")
    if problems:
        return Check(name="syntax", status="failed", summary=f"{len(problems)} file(s) do not parse", output="\n".join(problems))
    if unchecked:
        return Check(name="syntax", status="skipped", summary=f"No syntax checker here for: {', '.join(unchecked)}")
    return Check(name="syntax", status="passed", summary=f"{checked} file(s) parse")


def check_coverage(spec: RequirementSpec, tests: Optional[TestOutput]) -> Check:
    """Every functional requirement has a test that really exists in the generated files."""
    if not tests:
        return Check(name="requirement_coverage", status="skipped", summary="No tests were generated for this run")
    source = "\n".join(f.content for f in tests.files)
    absent = [t.name for t in tests.tests if t.name.split("::")[-1].split("[")[0] not in source]
    covered = {i for t in tests.tests if t.name not in absent for i in t.covers_requirements}
    missing = [r.id for r in spec.requirements if r.type == "functional" and r.id not in covered]
    if absent or missing:
        details = [f"Listed but not in the test files: {', '.join(absent)}"] if absent else []
        details += [f"Functional requirements without a test: {', '.join(missing)}"] if missing else []
        return Check(name="requirement_coverage", status="failed", summary=". ".join(details))
    return Check(name="requirement_coverage", status="passed", summary="Every functional requirement has a test")


def _missing_dependency(output: str, workspace: Path) -> Optional[str]:
    """A module the tests need that is neither in the workspace nor installed here."""
    names = re.findall(r"No module named '([\w.]+)'", output) + re.findall(r"Cannot find package '([^']+)'", output)
    for name in names:
        top = name.split(".")[0]
        roots = (workspace, workspace / "src")
        if not any((root / top).exists() or (root / f"{top}.py").exists() for root in roots):
            return name
    return None


def check_tests(files: List[ResolvedFile], workspace: Path, allowed: bool, timeout: int) -> Check:
    paths = [f.filepath for f in files if f.kind == "test"]
    if not paths:
        return Check(name="tests", status="skipped", summary="No tests were generated for this run")
    if not allowed:
        return Check(name="tests", status="skipped", summary="Not run: set RUN_GENERATED_TESTS=true to execute them")
    if all(p.endswith(".py") for p in paths):
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--", *paths]
    elif all(p.endswith(NODE_SUFFIXES) for p in paths) and shutil.which("node"):
        if not all("node:test" in (f.content or "") for f in files if f.kind == "test"):
            return Check(name="tests", status="skipped", summary="Not run: only pytest and node:test are supported")
        command = ["node", "--test", *paths]
    else:
        return Check(name="tests", status="skipped", summary="Not run: only pytest and node:test are supported")
    code, output = run_command(command, workspace, timeout)
    if code is None:
        return Check(name="tests", status="failed", summary=f"Timed out after {timeout}s", output=output)
    if code == 0:
        return Check(name="tests", status="passed", summary="The generated tests pass", output=output)
    missing = _missing_dependency(output, workspace)
    if missing:
        summary = f"Could not run: dependency '{missing}' is not installed here"
        return Check(name="tests", status="skipped", summary=summary, output=output)
    return Check(name="tests", status="failed", summary="The generated tests fail", output=output)


def verify(
    spec: RequirementSpec,
    files: List[ResolvedFile],
    tests: Optional[TestOutput],
    repo: Optional[RepoSnapshot],
    settings: Settings,
) -> Verification:
    # The demo's code is bundled with this project, so it is safe to run; a repository's code is not.
    allowed = settings.run_generated_tests or (settings.provider == "demo" and repo is None)
    with tempfile.TemporaryDirectory(prefix="sdlc-verify-") as folder:
        workspace = Path(folder).resolve()
        if repo:
            shutil.copytree(repo.root, workspace, dirs_exist_ok=True)
        for file in files:
            target = workspace / file.filepath
            if file.content is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(file.content.encode("utf-8"))
        checks = [check_syntax(files, workspace), check_coverage(spec, tests)]
        if checks[0].status == "failed":
            checks.append(Check(name="tests", status="skipped", summary="Not run: the files do not parse"))
        else:
            checks.append(check_tests(files, workspace, allowed, settings.test_timeout_seconds))
    statuses = {c.status for c in checks}
    verdict = "failed" if "failed" in statuses else "unverified" if "skipped" in statuses else "verified"
    return Verification(verdict=verdict, checks=checks)
