"""The checks where the code is written: in a terminal and in CI. For the coding agents see app/bridge."""

import json
import sys
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

from app.bridge.repo import NotHere, git as _git
from app.codegraph.parser import language_of
from app.proof import check, strength
from app.services.repo_context import IGNORED_DIRS, is_test

MAX_FILE = 1_000_000


def _wanted(path: str) -> bool:
    return bool(language_of(path)) and not IGNORED_DIRS & set(path.split("/")[:-1])


def _read(root: Path, path: str) -> Optional[str]:
    p = root / path
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE or root not in p.resolve().parents:
            return None
        return p.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


class Change:
    """The difference between two states of a repository. `after` empty means the files as they are on disk."""

    def __init__(self, folder: Path, before: str = "HEAD", after: str = ""):
        self.root = Path(_git(folder, "rev-parse", "--show-toplevel").strip()).resolve()
        if before.startswith("-") or after.startswith("-"):
            raise NotHere("That is not a commit")
        try:
            self.before = _git(self.root, "rev-parse", "--verify", f"{before}^{{commit}}").strip()
        except NotHere:
            self.before = "" if before == "HEAD" else _missing(before)
        self.after = _git(self.root, "rev-parse", "--verify", f"{after}^{{commit}}").strip() if after else ""
        listed = _git(self.root, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", self.before, *([self.after] if after else []), "--") if self.before else ""
        fresh = _git(self.root, "ls-files", "-z", "--others", "--exclude-standard", *([] if self.before else ["--cached"])) if not after else ""
        self.paths = sorted({p for p in (listed + fresh).split("\0") if p and _wanted(p)})

    def _at(self, commit: str, path: str) -> Optional[str]:
        try:
            return _git(self.root, "show", f"{commit}:{path}") if commit else None
        except NotHere:
            return None

    def texts(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        old = {p: t for p in self.paths if (t := self._at(self.before, p)) is not None}
        new = {p: t for p in self.paths if (t := (self._at(self.after, p) if self.after else _read(self.root, p))) is not None}
        return old, new

    def everything(self) -> Iterator[Tuple[str, str]]:
        names = _git(self.root, "ls-tree", "-r", "-z", "--name-only", self.after) if self.after else _git(self.root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for path in sorted(set(names.split("\0"))):
            if path and _wanted(path):
                text = self._at(self.after, path) if self.after else _read(self.root, path)
                if text is not None:
                    yield path, text


def _missing(name: str) -> str:
    raise NotHere(f"There is no commit called {name}")


def look(change: Change, seconds: float = check.SECONDS) -> dict:
    old, new = change.texts()
    return check.check(old, new, change.everything, seconds, skip=is_test)


def compare(folder: Path, commit: str = "", base: str = "") -> Change:
    """One commit, everything since a branch left `base`, or what is not committed yet."""
    if base:
        return Change(folder, _git(folder, "merge-base", base, "HEAD").strip() if not base.startswith("-") else _missing(base))
    if commit:
        try:
            return Change(folder, f"{commit}^", commit)
        except NotHere:
            raise NotHere(f"{commit} has no earlier version to compare with") from None
    return Change(folder)


# ---- for people and for CI ---------------------------------------------------------------------------------------------


def annotations(result: dict) -> str:
    """Lines that GitHub Actions shows next to the code of a pull request."""
    clean = lambda s: s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")  # noqa: E731
    out = []
    for row in result["functions"]:
        if row["blocks"]:
            out.append(f"::error file={row['file']},line={row['at']},title=Stops working::{clean(check.sentence(row))}")
        elif row["status"] == "changed" and row["kind"] in check.DIFFERENT:
            out.append(f"::notice file={row['file']},line={row['at']},title=Behaves differently::{clean(check.sentence(row))}")
    out += [f"::error file={c['file']},line={c['line']},title=Call no longer fits::{clean(c['name'])} gets {c['given']} here, but it {clean(c['takes'])}" for c in result["callers"]]
    return "\n".join(out)


def command(folder: Path, commit: str, base: str, form: str, tests: str = "") -> int:
    """`sdlc check`. The exit code is 1 when something is certainly broken."""
    try:
        change = compare(folder, commit, base)
    except NotHere as e:
        print(str(e), file=sys.stderr)
        return 2
    if not change.paths:
        print("No code is different." if form != "json" else "{}")
        return 0
    result = look(change)
    if tests:
        result["tests"] = strength.measure(change, tests)
    if form == "json":
        print(json.dumps(result, indent=2))
    else:
        print(check.report(result))
        if tests:
            print("\n" + strength.report(result["tests"]))
        if form == "github" and annotations(result):
            print(annotations(result))
    return 1 if result["totals"]["blocking"] else 0
