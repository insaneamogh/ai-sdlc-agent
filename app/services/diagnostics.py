"""Syntax checks and test runs, shared by the agent's tools and the final verification."""

import json
import posixpath
import re
import shutil
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

import tree_sitter

from app.codegraph.parser import language_of, syntax_tree
from app.config import Settings
from app.services.environments import has, prepare
from app.services.sandbox import run_command

# Their grammars trip over valid code, such as template marks inside a page.
UNSURE = {"html", "vue", "svelte", "r", "kotlin", "swift", "scala", "bash", "lua"}
NODE_SUFFIXES = (".js", ".mjs", ".cjs")


def syntax_error(path: str, text: str) -> Tuple[bool, Optional[str]]:
    """(whether the file could be checked, the first problem)."""
    if path.endswith(".py"):
        try:
            compile(text, path, "exec", dont_inherit=True, flags=0x400)  # 0x400: only parse
        except (SyntaxError, ValueError) as exc:
            return True, f"{path}: {exc}"
        return True, None
    if path.endswith(".json"):
        try:
            json.loads(text)
        except ValueError as exc:
            return True, f"{path}: {exc}"
        return True, None
    language = language_of(path)
    if not language or language in UNSURE:
        return False, None
    root = syntax_tree(path, text.encode("utf-8"))
    if not root.has_error:
        return True, None
    node = _first_error(root)
    return True, f"{path}:{node.start_point[0] + 1}: syntax error near {node.text.decode('utf-8', 'replace')[:80]!r}"


def _first_error(root: tree_sitter.Node) -> tree_sitter.Node:
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            return node
        stack.extend(child for child in reversed(node.children) if child.has_error or child.is_missing)
    return root


SCRIPT = re.compile(r"\.[cm]?[jt]sx?$")


def test_commands(files: Dict[str, str], node: Optional[Path] = None) -> Tuple[List[List[str]], List[str]]:
    """(commands that run these test files, files with no supported runner).

    `node` is the installed npm environment, which decides between Vitest and Jest.
    """
    python = [p for p in files if p.endswith(".py")]
    builtin = [p for p in files if p.endswith(NODE_SUFFIXES) and "node:test" in files[p]]
    scripts = [p for p in files if SCRIPT.search(p) and p not in builtin]
    go = [p for p in files if p.endswith("_test.go")]
    commands = []
    if python:
        options = "-q --tb=short -rfE -p no:cacheprovider -o addopts= --continue-on-collection-errors --"
        commands.append(["python", "-m", "pytest", *options.split(), *python])
    if builtin:
        commands.append(["node", "--test", "--test-reporter=tap", *builtin])
    if has(node, "vitest"):
        entry = "node_modules/vitest/vitest.mjs"
        commands += [["node", entry, "run", "--reporter=verbose", *scripts]] if scripts else []
        scripts = []
    elif has(node, "jest"):
        entry = "node_modules/jest/bin/jest.js"
        commands += [["node", entry, "--ci", "--verbose", "--runTestsByPath", *scripts]] if scripts else []
        scripts = []
    if go:
        commands.append(["go", "test", "-count=1", *sorted({f"./{posixpath.dirname(p)}" for p in go})])
    return commands, [
        p
        for p in files
        if p not in python and p not in builtin and p not in go and (p in scripts or not SCRIPT.search(p))
    ]


test_commands.__test__ = False  # not a test, whatever pytest thinks of the name


def failures(output: str) -> List[str]:
    """Names of the failed tests in the output of any supported runner."""
    found = re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", output, re.MULTILINE)  # pytest
    found += re.findall(r"^\s*not ok \d+ - (.+)$", output, re.MULTILINE)  # node:test
    found += re.findall(r"^\s*--- FAIL: (\S+)", output, re.MULTILINE)  # go
    found += re.findall(
        r"^FAIL\s+(\S+)(?: \[.*\])?(?:\s+[\d.]+m?s)?$", output, re.MULTILINE
    )  # a go package, a jest file
    names = re.findall(r"^\s*[✕×] (.+)$", output, re.MULTILINE)  # jest and vitest
    return found + [re.sub(r"\s*\(?\d+(\.\d+)?\s?m?s\)?$", "", name) for name in names]


def some_passed(output: str) -> bool:
    return bool(re.search(r"\b[1-9]\d* passed|^\s*ok \d+|^ok\s+\S", output, re.MULTILINE))


def missing_dependency(output: str, workspace: Path) -> Optional[str]:
    """A module the tests need that is neither in the workspace nor installed."""
    names = re.findall(r"No module named '([\w.]+)'", output)
    names += re.findall(
        r"(?:Cannot find|Failed to resolve import) (?:package |module )?['\"]([^'\"./][^'\"]*)['\"]", output
    )
    names += re.findall(
        r"no required module provides package (\S+?);|cannot find module providing package (\S+)", output
    )
    for name in (n if isinstance(n, str) else n[0] or n[1] for n in names):
        top = name.split(".")[0]
        roots = (workspace, workspace / "src")
        if not any((root / top).exists() or (root / f"{top}.py").exists() for root in roots):
            return name
    return None


class TestRun(NamedTuple):
    __test__ = False
    passed: Optional[bool]  # None after a timeout or when nothing ran
    output: str
    unsupported: List[str]  # files that were not run
    problems: List[str]  # dependencies that could not be installed


def run_tests(files: Dict[str, str], workspace: Path, mode: str, timeout: int, settings: Settings) -> TestRun:
    environment = prepare(workspace, files, settings, mode)
    folders = environment.folders
    commands, unsupported = test_commands(files, folders.get("node"))
    passed: Optional[bool] = True if commands else None
    outputs = []
    for command in commands:
        if mode != "docker" and command[0] != "python" and not shutil.which(command[0]):
            problem = f"{command[0]} is not installed on this machine"
            return TestRun(False, "", unsupported, [*environment.problems, problem])
        limit = timeout * 3 if command[0] == "go" else timeout  # go compiles the standard library first
        code, output = run_command(command, workspace, limit, mode, max_output=400_000, folders=folders)
        output = re.sub(r"\x1b\[[0-9;]*m", "", output)
        outputs.append(output)
        if code is None:
            return TestRun(None, output + f"\nTimed out after {limit}s", unsupported, environment.problems)
        passed = passed and code == 0
    return TestRun(passed, "\n".join(outputs), unsupported, environment.problems)
