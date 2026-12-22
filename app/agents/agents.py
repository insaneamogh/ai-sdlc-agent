"""The four model-backed steps. Each returns validated data or raises."""

from typing import Dict, List, Optional, Set, Tuple

from app.agents import prompts
from app.llm.client import LLMClient
from app.schemas.pipeline import (
    CodeOutput,
    RepairOutput,
    RequirementSpec,
    ResolvedFile,
    TestOutput,
    Verification,
)
from app.services.changes import finalize, resolve
from app.services.repo_context import RepoSnapshot


def _section(tag: str, body: str) -> str:
    return f"<{tag}>\n{body}\n</{tag}>"


def _files(files: Dict[str, str]) -> str:
    return "\n\n".join(f"--- {path} ---\n{text}" for path, text in files.items())


def ticket_text(ticket: dict, pull_request: Optional[dict]) -> str:
    parts = [f"{ticket['ticket_id']}: {ticket['title']}", ticket["description"]]
    if ticket.get("acceptance_criteria"):
        parts.append(f"Acceptance criteria:\n{ticket['acceptance_criteria']}")
    text = _section("ticket", "\n\n".join(p for p in parts if p))
    if pull_request:
        body = f"{pull_request['title']}\n\n{pull_request['description']}\n\n{pull_request['diff'][:20_000]}"
        text += "\n\n" + _section("pull_request", body)
    return text


def repo_text(repo: Optional[RepoSnapshot], query: str, budget: int) -> str:
    if not repo:
        return _section("repository", "No repository was provided. This is a new, empty project.")
    return _section("repository", f"All files:\n{repo.listing()}\n\n{_files(repo.select(query, budget))}")


def requirements_text(spec: RequirementSpec) -> str:
    lines = [f"Requirements ({spec.context_summary}):"]
    for r in spec.requirements:
        lines.append(f"- [{r.id}] ({r.type}, {r.priority}) {r.description}")
        lines += [f"    accept: {item}" for item in r.acceptance_criteria]
        lines += [f"    edge case: {item}" for item in r.edge_cases]
    return "\n".join(lines)


def missing_coverage(spec: RequirementSpec, covered: Set[str], functional_only: bool) -> Tuple[Set[str], Set[str]]:
    """(requirements nobody covers, ids that do not exist)."""
    known = {r.id for r in spec.requirements}
    needed = {r.id for r in spec.requirements if r.type == "functional" or not functional_only}
    return needed - covered, covered - known


def _require_coverage(spec: RequirementSpec, covered: Set[str], functional_only: bool, field: str) -> None:
    missing, unknown = missing_coverage(spec, covered, functional_only)
    if missing:
        raise ValueError(f"no entry lists these requirement ids in `{field}`: {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"`{field}` names unknown requirement ids: {', '.join(sorted(unknown))}")


async def analyze_requirements(
    llm: LLMClient, ticket: dict, pull_request: Optional[dict], repo: Optional[RepoSnapshot], budget: int
) -> RequirementSpec:
    text = ticket_text(ticket, pull_request)
    user = f"{text}\n\n{repo_text(repo, text, budget // 3)}"
    return await llm.ask("RequirementAnalyzer", prompts.REQUIREMENTS, user, RequirementSpec)


async def generate_code(
    llm: LLMClient,
    ticket: dict,
    pull_request: Optional[dict],
    spec: RequirementSpec,
    repo: Optional[RepoSnapshot],
    budget: int,
) -> Tuple[CodeOutput, List[ResolvedFile]]:
    text = f"{ticket_text(ticket, pull_request)}\n\n{requirements_text(spec)}"
    resolved: List[ResolvedFile] = []

    def check(output: CodeOutput) -> None:
        nonlocal resolved
        covered = {i for c in output.changes for i in c.implements_requirements}
        _require_coverage(spec, covered, False, "implements_requirements")
        resolved = resolve(output.changes, repo)

    output = await llm.ask(
        "CodeGenerator", prompts.CODE, f"{text}\n\n{repo_text(repo, text, budget)}", CodeOutput, check
    )
    return output, resolved


async def generate_tests(
    llm: LLMClient, spec: RequirementSpec, code: List[ResolvedFile], repo: Optional[RepoSnapshot], budget: int
) -> Tuple[TestOutput, List[ResolvedFile]]:
    changed = {f.filepath: f.content for f in code if f.content is not None}
    query = requirements_text(spec) + "\n" + "\n".join(changed)
    parts = [requirements_text(spec), repo_text(repo, query, budget // 2)]
    if changed:
        parts.append(_section("change", f"Files after the change under test:\n{_files(changed)}"))

    def check(output: TestOutput) -> None:
        covered = {i for t in output.tests for i in t.covers_requirements}
        _require_coverage(spec, covered, True, "covers_requirements")
        paths = [f.filepath for f in output.files]
        for path in paths:
            if path in changed or (repo and repo.exists(path)) or paths.count(path) > 1:
                raise ValueError(f"test file {path} already exists; choose a new path")

    output = await llm.ask("TestGenerator", prompts.TESTS, "\n\n".join(parts), TestOutput, check)
    files = [
        finalize(ResolvedFile(filepath=f.filepath, action="create", kind="test", content=f.content, purpose="Tests"))
        for f in output.files
    ]
    return output, files


async def repair(
    llm: LLMClient, spec: RequirementSpec, files: List[ResolvedFile], verification: Verification
) -> Tuple[str, List[ResolvedFile]]:
    editable = {f.filepath: f for f in files if f.content is not None}
    failures = "\n\n".join(
        f"[{c.name}] {c.summary}\n{c.output}" for c in verification.checks if c.status == "failed"
    )

    def check(output: RepairOutput) -> None:
        for file in output.files:
            if file.filepath not in editable:
                raise ValueError(f"{file.filepath} is not part of this change")
        if all(editable[f.filepath].content == f.content for f in output.files):
            raise ValueError("the returned files are identical to the current ones")

    user = "\n\n".join(
        [
            requirements_text(spec),
            _section("change", _files({p: f.content or "" for p, f in editable.items()})),
            _section("failures", failures),
        ]
    )
    output = await llm.ask("Repair", prompts.REPAIR, user, RepairOutput, check)
    fixed = {f.filepath: f.content for f in output.files}
    result = [
        finalize(f.model_copy(update={"content": fixed[f.filepath]})) if f.filepath in fixed else f for f in files
    ]
    return output.diagnosis, result
