"""Applies the model's changes to real files and computes the diffs from the result."""

import difflib
from typing import List, Optional

from app.schemas.pipeline import CodeChange, FileEdit, ResolvedFile
from app.services.repo_context import RepoSnapshot


def unified_diff(path: str, before: Optional[str], after: Optional[str], mode: str = "100644") -> str:
    """A diff `git apply` accepts, including new, deleted and newline-less files."""
    lines = [f"diff --git a/{path} b/{path}\n"]
    if before is None:
        lines.append(f"new file mode {mode}\n")
    if after is None:
        lines.append(f"deleted file mode {mode}\n")
    # Split on \n only: splitlines() also breaks on form feeds and other characters git keeps.
    old, new = ([part + "\n" for part in (text or "").split("\n")] for text in (before, after))
    for part in (old, new):
        part[-1] = part[-1][:-1]
        if not part[-1]:
            part.pop()
    body = difflib.unified_diff(
        old,
        new,
        "/dev/null" if before is None else f"a/{path}",
        "/dev/null" if after is None else f"b/{path}",
    )
    for line in body:
        lines.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(lines)


def finalize(file: ResolvedFile) -> ResolvedFile:
    """Fill in the diff and line counts."""
    file.diff = unified_diff(file.filepath, file.original, file.content, file.mode)
    body = file.diff.split("\n@@", 1)[1].splitlines() if "\n@@" in file.diff else []
    file.additions = sum(line.startswith("+") for line in body)
    file.deletions = sum(line.startswith("-") for line in body)
    return file


def apply_edits(path: str, text: str, edits: List[FileEdit]) -> str:
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    for number, edit in enumerate(edits, 1):
        search, replace = (value.replace("\r\n", "\n") for value in (edit.search, edit.replace))
        found = text.count(search)
        if found != 1:
            reason = "was not found" if not found else f"matches {found} places; add surrounding lines"
            raise ValueError(f"{path}: 'search' of edit {number} {reason}. Copy it exactly from the file.")
        text = text.replace(search, replace)
    return text.replace("\n", "\r\n") if crlf else text


def resolve(changes: List[CodeChange], repo: Optional[RepoSnapshot]) -> List[ResolvedFile]:
    """Turn proposed changes into final files. Raises ValueError the model can act on."""
    resolved, seen = [], set()
    for change in changes:
        path = change.filepath
        if path in seen:
            raise ValueError(f"{path} is listed twice; combine its changes")
        seen.add(path)
        exists = bool(repo and repo.exists(path))
        original, content, mode = None, change.content, "100644"
        if change.action == "create":
            if exists:
                raise ValueError(f"{path} already exists; use action 'modify' with 'edits'")
        else:
            original = repo.read(path) if exists else None
            if original is None:
                raise ValueError(f"{path} cannot be changed: it is not a readable text file in the repository")
            mode = repo.mode(path)
            content = None if change.action == "delete" else apply_edits(path, original, change.edits)
            if content == original:
                raise ValueError(f"{path}: the edits change nothing")
        resolved.append(
            finalize(
                ResolvedFile(
                    filepath=path,
                    action=change.action,
                    kind="code",
                    original=original,
                    content=content,
                    mode=mode,
                    purpose=change.purpose,
                    implements_requirements=change.implements_requirements,
                )
            )
        )
    return resolved
