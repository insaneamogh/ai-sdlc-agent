"""Reviews a pull request: one agent looks for problems, a second one tries to refute them."""

from typing import List, Optional, Set

from app.agents import prompts
from app.agents.agents import _files, _section, repo_text, ticket_text
from app.agents.tools import Toolbox
from app.llm.client import LLMClient
from app.schemas.pipeline import CheckedFindings, Finding, ResolvedFile, Review, ReviewOutput, Verification
from app.services.repo_context import is_test
from app.services.workspace import Workspace

ORDER = ["critical", "high", "medium", "low"]


def _diffs(files: List[ResolvedFile], budget: int) -> str:
    """Diffs within `budget` characters, code before tests. The rest is listed by name."""
    shown, left = [], []
    for file in sorted(files, key=lambda f: (is_test(f.filepath), len(f.diff))):
        if len(file.diff) <= budget:
            shown.append(file)
            budget -= len(file.diff)
        else:
            left.append(f"{file.filepath} (+{file.additions} -{file.deletions})")
    text = "".join(f.diff for f in sorted(shown, key=lambda f: f.filepath))
    return text + (f"\nChanged too, read them with read_file: {', '.join(left)}" if left else "")


def _facts(verification: Verification, feedback: List[dict]) -> str:
    lines = []
    for check in verification.checks:
        lines.append(f"[{check.status}] {check.name}: {check.summary}")
        if check.status == "failed" and check.output:
            lines.append(check.output[-4000:])
    impact = verification.impact
    if impact.get("dependents"):
        lines.append(f"Code that uses what changed: {', '.join(impact['dependents'][:40])}")
    for item in feedback[:15]:
        place = f" on {item['path']}:{item['line']}" if item.get("path") else ""
        lines.append(f"[already on the pull request] {item['author']}{place}: {item['text'][:1500]}")
    return "\n".join(lines)


def _described(findings: List[Finding]) -> str:
    return "\n\n".join(
        f"{f.id} [{f.severity}, {f.evidence}] {f.title}\n{f.path}:{f.line or '?'}\n{f.explanation}\nFailure: {f.failure}"
        for f in findings
    )


async def review(
    llm: LLMClient,
    pull: dict,
    ticket: dict,
    linked: Optional[dict],
    files: List[ResolvedFile],
    verification: Verification,
    feedback: List[dict],
    work: Workspace,
    budget: int,
    toolbox: Optional[Toolbox],
) -> Review:
    """`work` holds the code with the pull request applied. What agents write there is thrown away."""
    parts = [_section("pull_request", f"{pull['title']}\n\n{ticket['description']}")]
    if linked:
        parts.append(f"The ticket it is for:\n{ticket_text(linked, None)}")
    parts += [_section("diff", _diffs(files, budget)), _section("facts", _facts(verification, feedback))]
    query = pull["title"] + "\n" + "\n".join(f.filepath for f in files)
    if toolbox:
        parts.append(repo_text(work, query, budget // 3, toolbox))
    else:
        changed = {f.filepath: f.content for f in files if f.content and len(f.content) < 12_000}
        parts.append(_section("changed_files", _files(dict(list(changed.items())[:20]))[:budget]))
    user = "\n\n".join(parts)
    deleted = {f.filepath for f in files if f.content is None}

    def check(output: ReviewOutput) -> None:
        for finding in output.findings:
            text = work.files[finding.path].content if finding.path in work.files else work.original(finding.path)
            if text is None and finding.path not in deleted:
                raise ValueError(f"{finding.id}: there is no file {finding.path}")
            if finding.line and text is not None and finding.line > text.count("\n") + 1:
                raise ValueError(f"{finding.id}: {finding.path} has no line {finding.line}")
            if finding.evidence == "reproduced" and not (toolbox and toolbox.tests_ran):
                finding.evidence = "traced"  # nothing was run

    output = await llm.ask("Reviewer", prompts.REVIEW, user, ReviewOutput, check, toolbox)
    findings, dismissed = output.findings, []
    if findings:
        ids: Set[str] = {f.id for f in findings}

        def complete(answer: CheckedFindings) -> None:
            judged = [j.id for j in answer.judgements]
            if set(judged) != ids or len(judged) != len(ids):
                raise ValueError(f"judge each of these exactly once: {', '.join(sorted(ids))}")

        question = f"{user}\n\n{_section('findings', _described(findings))}"
        answer = await llm.ask("ReviewChecker", prompts.REVIEW_CHECK, question, CheckedFindings, complete, toolbox)
        judged = {j.id: j for j in answer.judgements}
        kept = []
        for finding in findings:
            judgement = judged[finding.id]
            if judgement.holds:
                kept.append(finding.model_copy(update={"severity": judgement.severity}))
            else:
                dismissed.append({"title": finding.title, "path": finding.path, "reason": judgement.reason})
        findings = kept
    findings = sorted(findings, key=lambda f: ORDER.index(f.severity))
    serious = any(f.severity in ("critical", "high") for f in findings)
    verdict = "changes_requested" if serious else "comments" if findings else "clean"
    return Review(verdict=verdict, summary=output.summary, findings=findings, dismissed=dismissed)
