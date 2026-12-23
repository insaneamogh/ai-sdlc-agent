"""Syntax checks and test runs, shared by the agent's tools and the final verification."""

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import tree_sitter

from app.codegraph.parser import _parser, language_of
from app.services.sandbox import run_command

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
    if not language:
        return False, None
    root = _parser(language).parse(text.encode("utf-8")).root_node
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


def test_commands(files: Dict[str, str]) -> Tuple[List[List[str]], List[str]]:
    """(commands that run these test files, files with no supported runner)."""
    python = [p for p in files if p.endswith(".py")]
    node = [p for p in files if p.endswith(NODE_SUFFIXES) and "node:test" in files[p] and shutil.which("node")]
    commands = []
    if python:
        commands.append(
            [sys.executable, "-m", "pytest", "-q", "--tb=short", "-rfE", "-p", "no:cacheprovider", "-o", "addopts=",
             "--continue-on-collection-errors", "--", *python]
        )  # fmt: skip
    if node:
        commands.append(["node", "--test", "--test-reporter=tap", *node])
    return commands, [p for p in files if p not in python and p not in node]


test_commands.__test__ = False  # not a test, whatever pytest thinks of the name


def failures(output: str) -> List[str]:
    """Names of the failed tests in pytest or TAP output."""
    pytest = re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", output, re.MULTILINE)
    return pytest + re.findall(r"^\s*not ok \d+ - (.+)$", output, re.MULTILINE)


def missing_dependency(output: str, workspace: Path) -> Optional[str]:
    """A module the tests need that is neither in the workspace nor installed here."""
    names = re.findall(r"No module named '([\w.]+)'", output) + re.findall(
        r"Cannot find (?:package|module) '([^'./][^']*)'", output
    )
    for name in names:
        top = name.split(".")[0]
        roots = (workspace, workspace / "src")
        if not any((root / top).exists() or (root / f"{top}.py").exists() for root in roots):
            return name
    return None


def run_tests(files: Dict[str, str], workspace: Path, mode: str, timeout: int) -> Tuple[Optional[bool], str, List[str]]:
    """(passed, output, files that were not run). `passed` is None after a timeout or when nothing ran."""
    commands, unsupported = test_commands(files)
    passed: Optional[bool] = True if commands else None
    outputs = []
    for command in commands:
        code, output = run_command(command, workspace, timeout, mode, max_output=400_000)
        outputs.append(output)
        if code is None:
            return None, output + f"\nTimed out after {timeout}s", unsupported
        passed = passed and code == 0
    return passed, "\n".join(outputs), unsupported
