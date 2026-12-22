"""The workflow, as a LangGraph state machine.

`next_step` looks only at what has been produced so far, so a run that failed or was
interrupted continues at the first step whose result is missing.
"""

import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents import agents
from app.config import Settings
from app.errors import SDLCError
from app.llm.client import ContextTooLongError
from app.schemas.pipeline import RequirementSpec, ResolvedFile, TestOutput, Verification
from app.services.github_service import GitHubService
from app.services.repo_context import RepoSnapshot
from app.services.verifier import verify
from app.utils.logger import logger

STEPS = {
    "load_context": "ContextLoader",
    "analyze_requirements": "RequirementAnalyzer",
    "generate_code": "CodeGenerator",
    "generate_tests": "TestGenerator",
    "verify": "Verifier",
    "repair": "Repair",
}
MIN_CONTEXT_CHARS = 4_000


class RunState(TypedDict, total=False):
    ticket: dict
    action: str
    github_repo: Optional[str]
    pull_request: Optional[dict]
    context: Optional[dict]
    requirements_spec: Optional[dict]
    code_output: Optional[dict]
    test_output: Optional[dict]
    files: List[dict]
    verification: Optional[dict]
    repairs: List[dict]
    repair_error: Optional[str]


def next_step(state: RunState, max_repairs: int) -> str:
    action = state["action"]
    if not state.get("context"):
        return "load_context"
    if not state.get("requirements_spec"):
        return "analyze_requirements"
    if action == "analyze_requirements":
        return END
    if action in ("generate_code", "full_pipeline") and not state.get("code_output"):
        return "generate_code"
    if action in ("generate_tests", "full_pipeline") and not state.get("test_output"):
        return "generate_tests"
    if not state.get("verification"):
        return "verify"
    if (
        state["verification"]["verdict"] == "failed"
        and not state.get("repair_error")
        and len(state.get("repairs", [])) < max_repairs
    ):
        return "repair"
    return END


class Pipeline:
    """One execution of the graph. Holds the repository snapshot while it runs."""

    def __init__(self, settings: Settings, llm: Any, github: Callable[[], GitHubService] = GitHubService):
        self.settings, self.llm, self._github = settings, llm, github
        self._folder: Optional[Path] = None
        self._repo: Optional[RepoSnapshot] = None
        self._budget = settings.max_context_chars
        graph = StateGraph(RunState)
        route = lambda state: next_step(state, settings.max_repair_attempts)  # noqa: E731
        targets = [*STEPS, END]
        for name in STEPS:
            graph.add_node(name, getattr(self, f"_{name}"))
            graph.add_conditional_edges(name, route, targets)
        graph.add_conditional_edges(START, route, targets)
        self.graph = graph.compile()

    def close(self) -> None:
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = self._repo = None

    async def _snapshot(self, state: RunState) -> Optional[RepoSnapshot]:
        """The repository at the commit this run started from, downloaded at most once."""
        context = state["context"]
        if not context["repo"]:
            return None
        if not self._repo:
            self._folder = Path(tempfile.mkdtemp(prefix="sdlc-repo-"))
            async with self._github() as github:
                await github.download(context["repo"], context["base_sha"], self._folder)
            self._repo = RepoSnapshot(self._folder)
        return self._repo

    async def _fit(self, call: Callable):
        """Run an agent call, halving the repository context when the model cannot hold it."""
        while True:
            try:
                return await call(self._budget)
            except ContextTooLongError:
                if self._budget // 2 < MIN_CONTEXT_CHARS:
                    raise
                self._budget //= 2
                logger.info(f"Prompt too long, retrying with {self._budget} characters of context")

    async def _load_context(self, state: RunState) -> Dict[str, Any]:
        repo = state.get("github_repo")
        context = {"repo": repo, "base_branch": None, "base_sha": None, "file_count": 0}
        if repo:
            async with self._github() as github:
                context["base_branch"] = await github.default_branch(repo)
                context["base_sha"] = await github.resolve_commit(repo, context["base_branch"])
            snapshot = await self._snapshot({**state, "context": context})
            context["file_count"] = len(snapshot.paths)
        return {"context": context}

    async def _analyze_requirements(self, state: RunState) -> Dict[str, Any]:
        repo = await self._snapshot(state)
        spec = await self._fit(
            lambda budget: agents.analyze_requirements(
                self.llm, state["ticket"], state.get("pull_request"), repo, budget
            )
        )
        return {"requirements_spec": spec.model_dump()}

    async def _generate_code(self, state: RunState) -> Dict[str, Any]:
        repo, spec = await self._snapshot(state), RequirementSpec(**state["requirements_spec"])
        output, files = await self._fit(
            lambda budget: agents.generate_code(
                self.llm, state["ticket"], state.get("pull_request"), spec, repo, budget
            )
        )
        return {"code_output": output.model_dump(exclude={"changes"}), "files": [f.model_dump() for f in files]}

    async def _generate_tests(self, state: RunState) -> Dict[str, Any]:
        repo, spec = await self._snapshot(state), RequirementSpec(**state["requirements_spec"])
        code = [ResolvedFile(**f) for f in state.get("files", [])]
        if not code and not repo:
            raise SDLCError("There is no code to test. Provide a repository or choose the full pipeline.")
        output, files = await self._fit(
            lambda budget: agents.generate_tests(self.llm, spec, code, repo, budget)
        )
        return {"test_output": output.model_dump(), "files": [f.model_dump() for f in code + files]}

    async def _verify(self, state: RunState) -> Dict[str, Any]:
        repo = await self._snapshot(state)
        tests = TestOutput(**state["test_output"]) if state.get("test_output") else None
        files = [ResolvedFile(**f) for f in state["files"]]
        spec = RequirementSpec(**state["requirements_spec"])
        result = await asyncio.to_thread(verify, spec, files, tests, repo, self.settings)
        return {"verification": result.model_dump()}

    async def _repair(self, state: RunState) -> Dict[str, Any]:
        before = [ResolvedFile(**f) for f in state["files"]]
        verification = Verification(**state["verification"])
        try:
            diagnosis, files = await agents.repair(
                self.llm, RequirementSpec(**state["requirements_spec"]), before, verification
            )
        except SDLCError as exc:
            # Keep the change and its failed verdict instead of losing the whole run.
            return {"repair_error": str(exc)}
        changed = [new.filepath for old, new in zip(before, files) if old.content != new.content]
        failures = [f"{c.name}: {c.summary}" for c in verification.checks if c.status == "failed"]
        update: Dict[str, Any] = {
            "files": [f.model_dump() for f in files],
            "repairs": state.get("repairs", [])
            + [{"diagnosis": diagnosis, "failures": failures, "files_changed": changed}],
            "verification": None,
        }
        if state.get("test_output"):
            contents = {f.filepath: f.content for f in files if f.kind == "test"}
            tests = [{**t, "content": contents[t["filepath"]]} for t in state["test_output"]["files"]]
            update["test_output"] = {**state["test_output"], "files": tests}
        return update


def mermaid() -> str:
    return """graph TD
    START([Start]) --> CTX[Load ticket and repository]
    CTX --> REQ[Analyze requirements]
    REQ -->|analyze_requirements| DONE([Done])
    REQ -->|generate_code, full_pipeline| CODE[Generate code]
    REQ -->|generate_tests| TEST[Generate tests]
    CODE -->|full_pipeline| TEST
    CODE -->|generate_code| VERIFY{Verify}
    TEST --> VERIFY
    VERIFY -->|failed, attempts left| REPAIR[Repair]
    REPAIR --> VERIFY
    VERIFY -->|verified, unverified or failed| DONE"""
