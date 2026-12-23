"""Checks a change before it is called done.

`verified` requires every check to run and pass. Anything that could not be checked
makes the result `unverified`, with the reason.
"""

import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from app.codegraph.graph import CodeGraph, FactsCache
from app.config import Settings
from app.schemas.pipeline import Check, RequirementSpec, ResolvedFile, TestOutput, Verification
from app.services.diagnostics import TestRun, failures, missing_dependency, run_tests, some_passed, syntax_error
from app.services.repo_context import RepoSnapshot, is_test
from app.services.sandbox import MAX_OUTPUT_CHARS, execution_mode, why_off
from app.services.workspace import Workspace

MAX_EXISTING_TESTS = 60
UNSUPPORTED = "only pytest, node:test, Jest, Vitest and go test are supported"


def check_syntax(files: List[ResolvedFile]) -> Check:
    problems, checked, unchecked = [], 0, []
    for file in files:
        if file.content is None:
            continue
        possible, problem = syntax_error(file.filepath, file.content)
        if problem and file.original is not None and syntax_error(file.filepath, file.original)[1]:
            possible, problem = False, None  # the parser did not understand the old version either
        if problem:
            problems.append(problem)
        elif possible:
            checked += 1
        else:
            unchecked.append(file.filepath)
    if problems:
        return Check(
            name="syntax", status="failed", summary=f"{len(problems)} file(s) do not parse", output="\n".join(problems)
        )
    if unchecked and any(not p.endswith((".md", ".txt", ".rst")) for p in unchecked):
        return Check(name="syntax", status="skipped", summary=f"No syntax checker here for: {', '.join(unchecked)}")
    return Check(name="syntax", status="passed", summary=f"{checked} file(s) parse")


def check_coverage(spec: RequirementSpec, tests: Optional[TestOutput]) -> Check:
    """Every functional requirement has a test that really exists in the generated files."""
    if not tests:
        return Check(name="requirement_coverage", status="skipped", summary="No tests were generated for this run")
    source = "\n".join(f.content or "" for f in tests.files)
    absent = [t.name for t in tests.tests if t.name.split("::")[-1].split("[")[0] not in source]
    covered = {i for t in tests.tests if t.name not in absent for i in t.covers_requirements}
    missing = [r.id for r in spec.requirements if r.type == "functional" and r.id not in covered]
    if absent or missing:
        details = [f"Listed but not in the test files: {', '.join(absent)}"] if absent else []
        details += [f"Functional requirements without a test: {', '.join(missing)}"] if missing else []
        return Check(name="requirement_coverage", status="failed", summary=". ".join(details))
    return Check(name="requirement_coverage", status="passed", summary="Every functional requirement has a test")


def _tail(output: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", output)[-MAX_OUTPUT_CHARS:]


WHERE = {"sandbox": "in a sandbox", "docker": "in a container", "host": "on this machine"}


def _not_run(run: TestRun, workspace: Path) -> Optional[str]:
    """Why a failed run says nothing about the change, if that is so."""
    missing = missing_dependency(run.output, workspace)
    if missing:
        return ". ".join([f"dependency '{missing}' is not installed", *run.problems])
    return ". ".join(run.problems) if run.problems and not some_passed(run.output) else None


def check_tests(files: List[ResolvedFile], workspace: Path, mode: str, settings: Settings) -> Check:
    tests = {f.filepath: f.content for f in files if f.kind == "test" and f.content is not None}
    if not tests:
        return Check(name="tests", status="skipped", summary="No tests were generated for this run")
    if mode == "off":
        return Check(name="tests", status="skipped", summary=f"Not run: {why_off(settings)}")
    run = run_tests(tests, workspace, mode, settings.test_timeout_seconds, settings)
    output = _tail(run.output)
    if run.unsupported:
        summary = ". ".join([f"Not run: {UNSUPPORTED}", *run.problems])
        return Check(name="tests", status="skipped", summary=summary, output=output)
    if run.passed is None:
        return Check(name="tests", status="failed", summary="Timed out", output=output)
    if run.passed:
        return Check(name="tests", status="passed", summary=f"The new tests pass ({WHERE[mode]})", output=output)
    reason = _not_run(run, workspace)
    if reason:
        return Check(name="tests", status="skipped", summary=f"Could not run: {reason}", output=output)
    return Check(name="tests", status="failed", summary="The new tests fail", output=output)


def check_regressions(
    repo: RepoSnapshot, files: List[ResolvedFile], workspace: Path, affected: List[str], mode: str, settings: Settings
) -> Optional[Check]:
    """The repository's own tests must not fail where they passed before. None when it has none."""
    gone = {f.filepath for f in files if f.content is None}
    new = {f.filepath: f.content or "" for f in files}
    tests: Dict[str, str] = {}
    for path in dict.fromkeys([*affected, *(p for p in repo.paths if is_test(p))]):
        if is_test(path) and path not in gone and repo.exists(path):
            tests[path] = new.get(path) or repo.read(path) or ""
    if not tests:
        return None
    name = "existing_tests"
    if mode == "off":
        return Check(name=name, status="skipped", summary=f"Not run: {why_off(settings)}")
    total = len(tests)
    tests = dict(list(tests.items())[:MAX_EXISTING_TESTS])
    timeout = settings.test_timeout_seconds * 2
    run = run_tests(tests, workspace, mode, timeout, settings)
    output = _tail(run.output)
    if len(run.unsupported) == len(tests):
        summary = ". ".join([f"Not run: {UNSUPPORTED}", *run.problems])
        return Check(name=name, status="skipped", summary=summary)
    if run.passed is None:
        return Check(name=name, status="skipped", summary="Did not finish in time", output=output)
    count = len(tests) - len(run.unsupported)
    scope = f"{count} of {total} existing test files" if count < total else f"All {total} existing test file(s)"
    if run.passed:
        # Tests without a runner stay unchecked, so do not claim a pass.
        status = "skipped" if run.unsupported else "passed"
        return Check(name=name, status=status, summary=f"{scope} ran and pass", output=output)
    with tempfile.TemporaryDirectory(prefix="sdlc-before-") as folder:
        before = Path(folder).resolve()
        shutil.copytree(repo.root, before, dirs_exist_ok=True, symlinks=True)
        baseline = run_tests({p: repo.read(p) or "" for p in tests}, before, mode, timeout, settings)
    broken = sorted(set(failures(run.output)) - set(failures(baseline.output)))
    if broken and baseline.passed is not None:
        summary = f"{len(broken)} test(s) that passed before now fail: {', '.join(broken[:5])}"
        return Check(name=name, status="failed", summary=summary, output=output)
    reason = _not_run(run, workspace)
    known = len(failures(run.output))
    if known and baseline.passed is not None and some_passed(run.output) and not reason and not run.unsupported:
        summary = f"{scope} ran. {known} fail, and did before the change too"
        return Check(name=name, status="passed", summary=summary, output=output)
    reason = reason or "the test suite does not run here"
    return Check(name=name, status="skipped", summary=f"Could not be checked: {reason}", output=output)


def describe_impact(work: Workspace, files: List[ResolvedFile], cache: Optional[FactsCache]) -> dict:
    """What the change touches, from the code graph of the result."""
    graph = CodeGraph(work, cache)
    changed = graph.changed_symbols({f.filepath: (f.original, f.content) for f in files if f.kind == "code"})
    distance = graph.impact(changed)
    dependents = [n for n, d in distance.items() if d and not is_test(graph.files[n])]
    return {
        "changed": [graph.label(n) for n in changed][:100],
        "dependents": [graph.label(n) for n in dependents][:100],
        "tests": graph.tests_reaching(changed),
    }


def verdict_of(checks: List[Check]) -> str:
    statuses = {c.status for c in checks}
    return "failed" if "failed" in statuses else "unverified" if "skipped" in statuses else "verified"


def verify(
    spec: RequirementSpec,
    files: List[ResolvedFile],
    tests: Optional[TestOutput],
    repo: Optional[RepoSnapshot],
    settings: Settings,
    cache: Optional[FactsCache] = None,
    trusted: bool = False,
) -> Verification:
    """`trusted` is for the demo: its code is bundled with this project, so it is safe to run."""
    mode = execution_mode(settings)
    if trusted and mode == "off" and repo is None:
        mode = "host"
    with Workspace(repo, files) as work:
        impact = describe_impact(work, files, cache)
        checks = [check_syntax(files), check_coverage(spec, tests)]
        if checks[0].status == "failed":
            checks.append(Check(name="tests", status="skipped", summary="Not run: the files do not parse"))
        else:
            checks.append(check_tests(files, work.root, mode, settings))
            existing = repo and check_regressions(repo, files, work.root, impact["tests"], mode, settings)
            if existing:
                checks.append(existing)
    return Verification(verdict=verdict_of(checks), checks=checks, impact=impact)
