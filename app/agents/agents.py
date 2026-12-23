"""The model-backed steps. Each returns validated data or raises."""

from typing import Dict, List, Optional, Set, Tuple

from app.agents import prompts
from app.agents.tools import Toolbox
from app.llm.client import LLMClient
from app.schemas.pipeline import (
    CodeOutput,
    RepairOutput,
    RequirementSpec,
    ResolvedFile,
    RevisionOutput,
    TestFile,
    TestOutput,
    Verification,
)
from app.services.changes import finalize, resolve
from app.services.repo_context import RepoSnapshot, is_test
from app.services.verifier import check_coverage
from app.services.workspace import Workspace

# Enough to start from: agents with tools fetch the rest themselves.
GRAPH_CONTEXT_CHARS = 24_000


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


GUIDES = ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".github/copilot-instructions.md", ".cursorrules")


def guidelines(repo: RepoSnapshot, budget: int = 8_000) -> str:
    """What the team wrote down for contributors. Style and structure advice, for the model to weigh."""
    found = {}
    for path in GUIDES:
        text = repo.read(path) if path in repo.paths else None
        if text and budget > 200:
            found[path] = text[: min(5_000, budget)]
            budget -= len(found[path])
    intro = "The project's own guidelines for contributors. Follow what they say about style, structure and tests:\n"
    return intro + _files(found) if found else ""


def repo_text(repo: Optional[RepoSnapshot], query: str, budget: int, toolbox: Optional[Toolbox] = None) -> str:
    """With tools, an outline and the best matches from the code graph; otherwise whole files."""
    if not repo:
        return _section("repository", "No repository was provided. This is a new, empty project.")
    if not toolbox:
        parts = [guidelines(repo), f"All files:\n{repo.listing()}", _files(repo.select(query, budget))]
        return _section("repository", "\n\n".join(p for p in parts if p))
    budget = min(budget, GRAPH_CONTEXT_CHARS)
    graph = toolbox.graph
    parts = [
        guidelines(repo),
        f"Outline of the most relevant files ({len(repo.paths)} files in total):\n{graph.outline(query, budget // 4)}",
        f"Best matches for the ticket:\n{graph.explore(query, budget // 2)}",
        _files(repo.manifests(budget // 4)),
    ]
    return _section("repository", "\n\n".join(p for p in parts if p))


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
    llm: LLMClient,
    ticket: dict,
    pull_request: Optional[dict],
    work: Workspace,
    budget: int,
    toolbox: Optional[Toolbox],
    previous: Optional[RequirementSpec] = None,
    feedback: Optional[str] = None,
) -> RequirementSpec:
    text = ticket_text(ticket, pull_request)
    user = f"{text}\n\n{repo_text(work.base, text, budget // 3, toolbox)}"
    if previous and feedback:
        user += "\n\nYou already wrote the requirements below. The user, whose word is final, wants them changed.\n\n"
        user += f"{_section('previous', previous.model_dump_json(indent=1))}\n\n{_section('user_message', feedback)}"
    return await llm.ask("RequirementAnalyzer", prompts.REQUIREMENTS, user, RequirementSpec, tools=toolbox)


async def generate_code(
    llm: LLMClient,
    ticket: dict,
    pull_request: Optional[dict],
    spec: RequirementSpec,
    work: Workspace,
    budget: int,
    toolbox: Optional[Toolbox],
) -> Tuple[CodeOutput, List[ResolvedFile]]:
    text = f"{ticket_text(ticket, pull_request)}\n\n{requirements_text(spec)}"
    resolved: List[ResolvedFile] = []

    def check(output: CodeOutput) -> None:
        nonlocal resolved
        covered = {i for c in output.changes for i in c.implements_requirements}
        _require_coverage(spec, covered, False, "implements_requirements")
        resolved = resolve(output.changes, work)

    user = f"{text}\n\n{repo_text(work.base, text, budget, toolbox)}"
    output = await llm.ask("CodeGenerator", prompts.CODE, user, CodeOutput, check, toolbox)
    return output, resolved


async def generate_tests(
    llm: LLMClient,
    spec: RequirementSpec,
    code: List[ResolvedFile],
    work: Workspace,
    budget: int,
    toolbox: Optional[Toolbox],
) -> Tuple[TestOutput, List[ResolvedFile]]:
    changed = {f.filepath: f.content for f in code if f.content is not None}
    query = requirements_text(spec) + "\n" + "\n".join(changed)
    parts = [requirements_text(spec), repo_text(work.base, query, budget // 2, toolbox)]
    if changed:
        parts.append(_section("change", f"Files after the change under test:\n{_files(changed)}"))

    def check(output: TestOutput) -> None:
        covered = {i for t in output.tests for i in t.covers_requirements}
        _require_coverage(spec, covered, True, "covers_requirements")
        written = work.tool_changes()
        paths = [f.filepath for f in output.files]
        for file in output.files:
            path = file.filepath
            if file.content is None:
                if path not in written:
                    raise ValueError(f"test file {path} has no content and was not written with the tools")
                file.content = work.read(path)
            elif path in changed or (path not in written and work.exists(path)) or paths.count(path) > 1:
                raise ValueError(f"test file {path} already exists; choose a new path")
        forgotten = [p for p in written if p not in paths and work.exists(p)]
        if forgotten:
            raise ValueError(f"you also wrote {', '.join(forgotten)}; list it in `files` or delete it")

    output = await llm.ask("TestGenerator", prompts.TESTS, "\n\n".join(parts), TestOutput, check, toolbox)
    files = [
        finalize(ResolvedFile(filepath=f.filepath, action="create", kind="test", content=f.content, purpose="Tests"))
        for f in output.files
    ]
    return output, files


def _conversation(messages: List[dict]) -> str:
    return _section("conversation", "\n\n".join(f"{m['role']}: {m['text']}" for m in messages))


def _merge(work: Workspace, files: List[ResolvedFile], changed: Dict[str, Optional[str]]) -> List[ResolvedFile]:
    """`files` with `changed` (path -> new content, None when deleted) applied."""
    known = {f.filepath: f for f in files}
    result = []
    for path in dict.fromkeys([*known, *changed]):
        if path not in changed:
            result.append(known[path])
            continue
        content, original = changed[path], work.original(path)
        if content == original:
            continue  # back to what the repository has
        old = known.get(path) or ResolvedFile(
            filepath=path,
            action="modify",
            kind="test" if original is None and is_test(path) else "code",
            original=original,
            mode=work.base.mode(path) if original is not None else "100644",
            purpose="Changed in a later step",
        )
        action = "create" if original is None else "delete" if content is None else "modify"
        result.append(finalize(old.model_copy(update={"content": content, "action": action})))
    return result


def _reported(work: Workspace, output_files: list) -> Dict[str, Optional[str]]:
    """What the tools changed. The model has to list files by name only if it used them."""
    changed = {p: work.read(p) if work.exists(p) else None for p in work.tool_changes()}
    for file in output_files:
        if file.content is None and file.filepath not in changed:
            raise ValueError(f"{file.filepath} has no content and was not changed with the tools")
    return changed


async def repair(
    llm: LLMClient,
    spec: RequirementSpec,
    files: List[ResolvedFile],
    verification: Verification,
    work: Workspace,
    toolbox: Optional[Toolbox],
    conversation: List[dict],
) -> Tuple[str, List[ResolvedFile]]:
    known = {f.filepath: f for f in files}
    editable = {p: f.content for p, f in known.items() if f.content is not None}
    failures = "\n\n".join(f"[{c.name}] {c.summary}\n{c.output}" for c in verification.checks if c.status == "failed")
    fixed: Dict[str, Optional[str]] = {}

    def check(output: RepairOutput) -> None:
        nonlocal fixed
        fixed = _reported(work, output.files)
        for file in output.files:
            if file.content is not None:
                if file.filepath not in editable:
                    raise ValueError(f"{file.filepath} is not part of this change")
                fixed[file.filepath] = file.content
        deleted = [p for p, text in fixed.items() if text is None and p in known and known[p].kind == "test"]
        if deleted:
            raise ValueError(f"do not delete tests: {', '.join(deleted)}")
        if all(p in known and known[p].content == text for p, text in fixed.items()):
            raise ValueError("the returned files are identical to the current ones")

    parts = [requirements_text(spec)]
    if conversation:
        parts.append(f"What the user asked for since then takes precedence:\n{_conversation(conversation)}")
    parts += [_section("change", _files(editable)), _section("failures", failures)]
    output = await llm.ask("Repair", prompts.REPAIR, "\n\n".join(parts), RepairOutput, check, toolbox)
    return output.diagnosis, _merge(work, files, fixed)


async def revise(
    llm: LLMClient,
    ticket: dict,
    spec: RequirementSpec,
    files: List[ResolvedFile],
    tests: Optional[TestOutput],
    conversation: List[dict],
    work: Workspace,
    budget: int,
    toolbox: Optional[Toolbox],
) -> Tuple[str, RequirementSpec, List[ResolvedFile], Optional[TestOutput]]:
    """Act on the last message of `conversation`. Returns the answer and the updated results."""
    result = (spec, files, tests)

    def check(output: RevisionOutput) -> None:
        nonlocal result
        changed = _reported(work, output.files)
        for file in output.files:
            path = file.filepath
            if file.content is not None:
                if path not in changed and path not in work.files and work.exists(path) and work.read(path) is None:
                    raise ValueError(f"{path} cannot be changed")
                changed[path] = file.content
        new_files = _merge(work, files, changed)
        new_spec = spec
        if output.requirements:
            new_spec = RequirementSpec(**{**spec.model_dump(), "requirements": output.requirements})
        written = [
            TestFile(filepath=f.filepath, content=f.content) for f in new_files if f.kind == "test" and f.content
        ]
        cases = output.tests or (tests.tests if tests else [])
        new_tests = None
        if written and cases:
            base = tests.model_dump() if tests else {"testing_framework": "", "framework_evidence": ""}
            new_tests = TestOutput(**{**base, "files": written, "tests": cases})
            coverage = check_coverage(new_spec, new_tests)
            if coverage.status == "failed":
                raise ValueError(f"{coverage.summary}. Return the complete list in `tests`")
        result = (new_spec, new_files, new_tests)

    current = {f.filepath: f.content if f.content is not None else "(deleted)" for f in files}
    listed = [f"- {t.name}: {', '.join(t.covers_requirements)}" for t in tests.tests] if tests else []
    parts = [ticket_text(ticket, None), requirements_text(spec), _section("change", _files(current))]
    if listed:
        parts.append("Tests of this change:\n" + "\n".join(listed))
    parts += [repo_text(work.base, conversation[-1]["text"], budget // 2, toolbox), _conversation(conversation)]
    output = await llm.ask("Reviser", prompts.REVISE, "\n\n".join(parts), RevisionOutput, check, toolbox)
    return (output.reply, *result)


def repair_guard(files: List[ResolvedFile]):
    """Keeps the repair step from editing tests to make them pass."""
    own = {f.filepath for f in files}

    def refuse(path: str) -> Optional[str]:
        if is_test(path) and path not in own:
            return f"{path} is an existing test. Fix the code instead"
        return None

    return refuse


def test_guard(work: Workspace):
    """The test step writes new test files and nothing else."""

    def refuse(path: str) -> Optional[str]:
        if work.step_start(path) is not None:
            return f"{path} is not yours to change. Write tests in new files"
        return None

    return refuse
