"""Do the tests notice? Breaks the changed lines on purpose, one at a time, in a copy, and runs the project's own tests."""

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import List, NamedTuple, Tuple

from app.codegraph.parser import syntax_tree
from app.services.repo_context import is_test

MOST, SECONDS = 24, 600
_SWAPS = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "==", "===": "!==", "!==": "===", "&&": "||", "||": "&&", "and": "or", "or": "and", "+": "-", "-": "+"}
_COPY_SKIP = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".mypy_cache")


class Break(NamedTuple):
    file: str
    line: int
    start: int
    end: int
    new: str
    what: str


def breaks(path: str, text: str, lines: set) -> List[Break]:
    """Small mistakes a person could make in these lines."""
    raw, out = text.encode("utf-8"), []
    root = syntax_tree(path, raw)
    todo = [root] if root is not None else []
    while todo:
        node = todo.pop()
        todo += node.children
        line = node.start_point[0] + 1
        if line not in lines:
            continue
        here = lambda new, what, n=node: out.append(Break(path, n.start_point[0] + 1, n.start_byte, n.end_byte, new, what))  # noqa: E731
        word = node.text.decode("utf-8", "replace") if not node.child_count else ""
        binary = node.parent is not None and node.parent.type in ("binary_expression", "binary_operator", "comparison_operator", "boolean_operator", "binary")
        if not node.is_named and binary and word in _SWAPS:
            here(_SWAPS[word], f"`{word}` became `{_SWAPS[word]}`")
        elif word in ("true", "True", "false", "False") and node.is_named:
            other = {"true": "false", "True": "False", "false": "true", "False": "True"}[word]
            here(other, f"`{word}` became `{other}`")
        elif node.type in ("integer", "number", "int_literal", "integer_literal", "decimal_integer_literal", "number_literal") and word.isdigit():
            here(str(int(word) + 1), f"`{word}` became `{int(word) + 1}`")
        elif node.type in ("if_statement", "if_expression") and (test := node.child_by_field_name("condition")) is not None:
            inner = test.text.decode("utf-8", "replace")
            new = f"not ({inner})" if path.endswith(".py") else f"(!{inner})" if inner.startswith("(") else f"!({inner})"
            here(new, "the condition was turned around", test)
    return sorted(set(out))


def _run(command: str, folder: Path, limit: float) -> Tuple[bool, str]:
    """Whether the tests passed. The person who typed the command runs it, with their own tools."""
    process = subprocess.Popen(["bash", "-c", command], cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        out, _ = process.communicate(timeout=limit)
        return process.returncode == 0, out.decode("utf-8", "replace")[-1500:]
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        return False, "It took too long"


def measure(change, command: str) -> dict:
    import difflib

    old, new = change.texts()
    todo: List[Break] = []
    for path, text in new.items():
        if is_test(path) or old.get(path) == text:
            continue
        rows, was = text.split("\n"), old.get(path, "").split("\n")
        fresh = {n + 1 for tag, _, _, a, b in difflib.SequenceMatcher(None, was, rows, False).get_opcodes() if tag != "equal" for n in range(a, b)}
        todo += breaks(path, text, fresh)
    if not todo:
        return {"tried": 0, "noticed": 0, "missed": [], "left": 0, "why": "There is nothing in the changed lines that could be broken in a small way."}
    step = max(1, len(todo) / MOST)
    chosen = [todo[int(i * step)] for i in range(min(MOST, len(todo)))]
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="sdlc-tests-") as scratch:
        copy = Path(scratch).resolve() / "copy"
        shutil.copytree(change.root, copy, symlinks=True, ignore=_COPY_SKIP)
        passed, said = _run(command, copy, 300)
        took = time.monotonic() - began
        if not passed:
            return {"tried": 0, "noticed": 0, "missed": [], "left": 0, "why": f"The tests have to pass before they can be measured.\n{said}"}
        tried, missed = 0, []
        for one in chosen:
            if time.monotonic() - began > SECONDS:
                break
            place = copy / one.file
            raw = new[one.file].encode("utf-8")
            place.write_bytes(raw[: one.start] + one.new.encode() + raw[one.end :])
            passed, _ = _run(command, copy, max(20.0, took * 5))
            place.write_bytes(raw)
            tried += 1
            if passed:
                missed.append({"file": one.file, "line": one.line, "what": one.what, "text": new[one.file].split("\n")[one.line - 1].strip()[:160]})
    return {"tried": tried, "noticed": tried - len(missed), "missed": missed, "left": len(todo) - tried, "why": ""}


def report(found: dict) -> str:
    if found["why"]:
        return found["why"]
    say = [f"The tests noticed {found['noticed']} of {found['tried']} mistakes put into the changed lines on purpose."]
    say += [f"- {m['file']}:{m['line']} nobody noticed that {m['what']}: {m['text']}" for m in found["missed"]]
    return "\n".join(say)
