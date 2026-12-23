"""A pull request as a change to the commit it started from, and the facts a review starts with.

Seeing it this way lets the same checks run on other people's changes as on the agent's own:
syntax, new type errors, and tests that passed before and fail now.
"""

import re
from typing import Dict, List, Optional, Set

from app.codegraph import lsp
from app.codegraph.graph import FactsCache
from app.config import Settings
from app.errors import SDLCError
from app.llm.redact import has_secret
from app.schemas.pipeline import Check, Finding, ResolvedFile, Verification
from app.services.changes import finalize
from app.services.repo_context import NOISE, SECRET, RepoSnapshot, is_test
from app.services.sandbox import execution_mode
from app.services.verifier import check_regressions, check_syntax, check_tests, describe_impact, verdict_of
from app.services.workspace import Workspace

MAX_FILES, MAX_CHARS = 400, 6_000_000


def changed_files(before: RepoSnapshot, after: RepoSnapshot) -> tuple[List[ResolvedFile], List[str]]:
    """(text files that differ, paths of other files that differ)."""
    files, other, size = [], [], 0
    for path in sorted({*before.paths, *after.paths}):
        old, new = before.root / path, after.root / path
        had, has = old.is_file(), new.is_file()
        if had and has and old.stat().st_size == new.stat().st_size and old.read_bytes() == new.read_bytes():
            continue
        original, content = before.read(path) if had else None, after.read(path) if has else None
        if (had and original is None) or (has and content is None) or path.rsplit("/", 1)[-1].lower() in NOISE:
            other.append(path)
            continue
        size += len(original or "") + len(content or "")
        if len(files) >= MAX_FILES or size > MAX_CHARS:
            raise SDLCError(f"This pull request is too large to review in one go (over {MAX_FILES} files or 6 MB).")
        files.append(
            finalize(
                ResolvedFile(
                    filepath=path,
                    action="create" if not had else "delete" if not has else "modify",
                    kind="test" if is_test(path) and not had else "code",
                    original=original,
                    content=content,
                    mode=(after if has else before).mode(path),
                )
            )
        )
    return files, other


def check_secrets(files: List[ResolvedFile], other: List[str]) -> Check:
    found = [p for p in other if SECRET.search(p.rsplit("/", 1)[-1])]
    for file in files:
        for number, line in added_lines(file).items():
            if has_secret(line):
                found.append(f"{file.filepath}:{number}")
    if found:
        summary = f"Looks like credentials were added in {', '.join(found[:10])}"
        return Check(name="secrets", status="failed", summary=summary)
    return Check(name="secrets", status="passed", summary="No credentials found in the added lines")


def check_types(work: Workspace, mode: str) -> Optional[Check]:
    errors, unchecked = lsp.new_errors(work.root, work.changed_texts(), mode)
    if errors:
        summary = f"{len(errors)} error(s) that were not there before"
        return Check(name="types", status="failed", summary=summary, output="\n".join(errors[:50]))
    if len(unchecked) == len(work.changed_texts()):
        return None  # no language server for any of these files
    return Check(name="types", status="passed", summary="No new type or name errors")


def examine(
    files: List[ResolvedFile], other: List[str], repo: RepoSnapshot, settings: Settings, cache: Optional[FactsCache]
) -> Verification:
    """Everything that can be found out without a model."""
    mode = execution_mode(settings)
    with Workspace(repo, files) as work:
        impact = describe_impact(work, files, cache)
        checks = [check_syntax(files), check_secrets(files, other)]
        if checks[0].status != "failed":
            types = check_types(work, mode)
            checks += [types] if types else []
            # Each in its own copy: tests leave files behind.
            if any(f.kind == "test" and f.content is not None for f in files):
                checks.append(check_tests(files, work.root, mode, settings))
            existing = check_regressions(repo, files, work.root, impact["tests"], mode, settings)
            checks += [existing] if existing else []
    return Verification(verdict=verdict_of(checks), checks=checks, impact=impact)


def _hunks(diff: str):
    """(line number in the new file, first character, text) for every line of a diff."""
    number = 0
    for line in diff.split("\n"):
        header = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", line)
        if header:
            number = int(header[1])
        elif number and line[:1] in ("+", " "):
            yield number, line[0], line[1:]
            number += 1


def added_lines(file: ResolvedFile) -> Dict[int, str]:
    return {number: text for number, sign, text in _hunks(file.diff) if sign == "+"}


def commentable_lines(file: ResolvedFile) -> Set[int]:
    """Lines GitHub accepts a review comment on."""
    return {number for number, _, _ in _hunks(file.diff)} if file.content is not None else set()


SEVERITY = {"critical": "🔴 Critical", "high": "🟠 High", "medium": "🟡 Medium", "low": "⚪ Low"}


def finding_text(finding: Finding) -> str:
    parts = [f"**{SEVERITY[finding.severity]}: {finding.title}**", finding.explanation]
    parts.append(f"**When it goes wrong:** {finding.failure}")
    if finding.suggestion:
        parts.append(f"**Suggestion:** {finding.suggestion}")
    return "\n\n".join(parts)


def github_review(summary: str, findings: List[Finding], files: List[ResolvedFile]) -> tuple[str, List[dict]]:
    """(body, inline comments). What cannot be attached to a line of the diff goes into the body."""
    lines = {f.filepath: commentable_lines(f) for f in files}
    comments, rest = [], []
    for finding in findings:
        if finding.line and finding.line in lines.get(finding.path, ()):
            comments.append(
                {"path": finding.path, "line": finding.line, "side": "RIGHT", "body": finding_text(finding)}
            )
        else:
            rest.append(finding)
    return review_body(summary, rest), comments


def review_body(summary: str, findings: List[Finding]) -> str:
    parts = [summary]
    for finding in findings:
        place = f"`{finding.path}`" + (f" line {finding.line}" if finding.line else "")
        parts.append(f"{place}\n\n{finding_text(finding)}")
    return "\n\n---\n\n".join(parts) + "\n\n_Reviewed with AI SDLC Agent._"
