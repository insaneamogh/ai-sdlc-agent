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
from app.agents.review import review
from app.agents.tools import Toolbox
from app.codegraph.graph import CodeGraph, FactsCache
from app.config import Settings
from app.errors import SDLCError
from app.llm.backends import ContextTooLongError, ToolsUnsupportedError
from app.llm.mcp import Connectors
from app.schemas.pipeline import RequirementSpec, ResolvedFile, TestOutput, Verification
from app.services.github_service import GitHubService
from app.services.pull_review import changed_files, examine
from app.services.repo_context import RepoSnapshot
from app.services.ticket_service import linked_ticket
from app.services.verifier import verify
from app.services.workspace import Workspace
from app.utils.logger import logger

STEPS = {
    "load_context": "ContextLoader",
    "analyze_requirements": "RequirementAnalyzer",
    "generate_code": "CodeGenerator",
    "generate_tests": "TestGenerator",
    "verify": "Verifier",
    "repair": "Repair",
    "revise": "Reviser",
    "examine": "Examiner",
    "review": "Reviewer",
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
    review: bool  # stop after the requirements until the user approves them
    approved: bool
    feedback: bool  # the last message of `conversation` is waiting for an answer
    conversation: List[dict]  # what the user wrote after the first result, and the answers
    base: Optional[dict]  # {branch, sha} to start from instead of the default branch
    linked_ticket: Optional[dict]  # what a reviewed pull request is for
    other_files: List[str]  # changed files a review cannot show, such as images
    review_result: Optional[dict]
    earlier_repairs: int  # repairs from before the last reply, which has its own attempts


def waiting_for_approval(state: RunState) -> bool:
    return bool(state.get("review") and state.get("requirements_spec") and not state.get("approved"))


def next_step(state: RunState, max_repairs: int) -> str:
    action = state["action"]
    if not state.get("context"):
        return "load_context"
    if action == "review_pull_request":
        if not state.get("verification"):
            return "examine"
        return END if state.get("review_result") else "review"
    if not state.get("requirements_spec"):
        return "analyze_requirements"
    if state.get("feedback"):
        return "revise" if state["files"] else "analyze_requirements"
    if waiting_for_approval(state):
        return END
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
        and len(state.get("repairs", [])) - state.get("earlier_repairs", 0) < max_repairs
    ):
        return "repair"
    return END


class Pipeline:
    """One execution of the graph. Holds the repository snapshot while it runs."""

    def __init__(
        self,
        settings: Settings,
        llm: Any,
        cache: Optional[FactsCache] = None,
        demo: bool = False,
        github: Callable[[Settings], GitHubService] = GitHubService,
    ):
        self.settings, self.llm, self.cache, self.demo, self._github = settings, llm, cache, demo, github
        self._folder: Optional[Path] = None
        self._repo: Optional[RepoSnapshot] = None
        self._budget = settings.max_context_chars
        self._use_tools = not demo
        self._connectors: Optional[Connectors] = None
        graph = StateGraph(RunState)
        route = lambda state: next_step(state, settings.max_repair_attempts)  # noqa: E731
        targets = [*STEPS, END]
        for name in STEPS:
            graph.add_node(name, getattr(self, f"_{name}"))
            graph.add_conditional_edges(name, route, targets)
        graph.add_conditional_edges(START, route, targets)
        self.graph = graph.compile()

    def close(self) -> None:
        if self._connectors:
            self._connectors.close()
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
            async with self._github(self.settings) as github:
                await github.download(context["repo"], context["base_sha"], self._folder)
            self._repo = RepoSnapshot(self._folder)
        return self._repo

    async def _connect(self) -> Optional[Connectors]:
        """The user's MCP servers, connected at the first use."""
        if not self._connectors and self.settings.mcp_servers and not self.demo:
            self._connectors = await asyncio.to_thread(Connectors, self.settings.mcp_servers)
        return self._connectors

    async def _agent(
        self,
        state: RunState,
        files: List[ResolvedFile],
        call: Callable,
        writes: bool = True,
        guard: Optional[Callable] = None,
    ):
        """Run `call(workspace, budget, toolbox)` in a fresh working copy.

        Starts over without tools when the model has none, and with less context when it cannot hold it.
        """
        repo = await self._snapshot(state)
        while True:
            work = await asyncio.to_thread(Workspace, repo, files)
            try:
                toolbox = None
                if self._use_tools:
                    share = self._budget / self.settings.max_context_chars
                    limits = {"max_tool_chars": int(self.settings.max_tool_chars * share)}
                    settings = self.settings.model_copy(update=limits)
                    connectors = await self._connect()
                    toolbox = Toolbox(work, settings, self.cache, writes, guard and guard(work), connectors)
                    await asyncio.to_thread(getattr, toolbox, "graph")  # indexing would block other runs
                return await call(work, self._budget, toolbox)
            except ToolsUnsupportedError as exc:
                self._use_tools = False
                logger.info(f"{exc} Continuing without them")
            except ContextTooLongError:
                if self._budget // 2 < MIN_CONTEXT_CHARS:
                    raise
                self._budget //= 2
                logger.info(f"Prompt too long, retrying with {self._budget} characters of context")
            finally:
                await asyncio.to_thread(work.close)

    async def _load_context(self, state: RunState) -> Dict[str, Any]:
        repo = state.get("github_repo")
        context = {"repo": repo, "base_branch": None, "base_sha": None, "file_count": 0, "graph": None}
        connectors = await self._connect()
        context["connectors"] = connectors.status if connectors else {}
        if state["action"] == "review_pull_request":
            return await self._load_pull_request(state, context)
        if repo and state.get("base"):
            context.update(base_branch=state["base"]["branch"], base_sha=state["base"]["sha"])
        elif repo:
            async with self._github(self.settings) as github:
                context["base_branch"] = await github.default_branch(repo)
                context["base_sha"] = await github.resolve_commit(repo, context["base_branch"])
        if repo:
            snapshot = await self._snapshot({**state, "context": context})
            context["file_count"] = len(snapshot.paths)
            context["graph"] = (await asyncio.to_thread(CodeGraph, snapshot, self.cache)).stats()
        return {"context": context}

    async def _load_pull_request(self, state: RunState, context: dict) -> Dict[str, Any]:
        pull = state["pull_request"]
        head = Path(tempfile.mkdtemp(prefix="sdlc-repo-"))
        try:
            async with self._github(self.settings) as github:
                context["base_sha"] = await github.merge_base(pull["repo"], pull["base_sha"], pull["head_sha"])
                await github.download(pull["repo"], pull["head_sha"], head)
            context["base_branch"] = pull["base_branch"]
            before, after = await self._snapshot({**state, "context": context}), RepoSnapshot(head)
            files, other = await asyncio.to_thread(changed_files, before, after)
        finally:
            await asyncio.to_thread(shutil.rmtree, head, ignore_errors=True)
        if not files and not other:
            raise SDLCError("This pull request changes no files.")
        context["file_count"] = len(after.paths)
        context["graph"] = (await asyncio.to_thread(CodeGraph, before, self.cache)).stats()
        text = f"{pull['title']}\n{pull['head_branch']}\n{pull['description']}"
        linked = state.get("linked_ticket") or await linked_ticket(text, pull["repo"], self.settings)
        return {
            "context": context,
            "files": [f.model_dump() for f in files],
            "other_files": other,
            "linked_ticket": linked,
        }

    async def _examine(self, state: RunState) -> Dict[str, Any]:
        repo = await self._snapshot(state)
        files = [ResolvedFile(**f) for f in state["files"]]
        result = await asyncio.to_thread(examine, files, state["other_files"], repo, self.settings, self.cache)
        return {"verification": result.model_dump()}

    async def _review(self, state: RunState) -> Dict[str, Any]:
        files = [ResolvedFile(**f) for f in state["files"]]
        pull = state["pull_request"]
        async with self._github(self.settings) as github:
            feedback = await github.get_feedback(pull["repo"], pull["number"], "")
        result = await self._agent(
            state,
            files,
            lambda work, budget, tools: review(
                self.llm,
                pull,
                state["ticket"],
                state.get("linked_ticket"),
                files,
                Verification(**state["verification"]),
                feedback["items"],
                work,
                budget,
                tools,
            ),
        )
        return {"review_result": result.model_dump()}

    async def _analyze_requirements(self, state: RunState) -> Dict[str, Any]:
        previous, feedback, messages = None, None, state.get("conversation", [])
        if state.get("feedback"):
            previous, feedback = RequirementSpec(**state["requirements_spec"]), messages[-1]["text"]
        spec = await self._agent(
            state,
            [],
            lambda work, budget, tools: agents.analyze_requirements(
                self.llm, state["ticket"], state.get("pull_request"), work, budget, tools, previous, feedback
            ),
            writes=False,
        )
        update: Dict[str, Any] = {"requirements_spec": spec.model_dump()}
        if feedback:
            update["conversation"] = [*messages, {"role": "agent", "text": "I updated the requirements."}]
            update.update(feedback=False, code_output=None, test_output=None, verification=None, repair_error=None)
        return update

    async def _generate_code(self, state: RunState) -> Dict[str, Any]:
        spec = RequirementSpec(**state["requirements_spec"])
        output, files = await self._agent(
            state,
            [],
            lambda work, budget, tools: agents.generate_code(
                self.llm, state["ticket"], state.get("pull_request"), spec, work, budget, tools
            ),
        )
        return {"code_output": output.model_dump(exclude={"changes"}), "files": [f.model_dump() for f in files]}

    async def _generate_tests(self, state: RunState) -> Dict[str, Any]:
        spec = RequirementSpec(**state["requirements_spec"])
        code = [ResolvedFile(**f) for f in state.get("files", [])]
        if not code and not state["context"]["repo"]:
            raise SDLCError("There is no code to test. Provide a repository or choose the full pipeline.")
        output, files = await self._agent(
            state,
            code,
            lambda work, budget, tools: agents.generate_tests(self.llm, spec, code, work, budget, tools),
            guard=agents.test_guard,
        )
        return {"test_output": output.model_dump(), "files": [f.model_dump() for f in code + files]}

    async def _verify(self, state: RunState) -> Dict[str, Any]:
        repo = await self._snapshot(state)
        tests = TestOutput(**state["test_output"]) if state.get("test_output") else None
        files = [ResolvedFile(**f) for f in state["files"]]
        spec = RequirementSpec(**state["requirements_spec"])
        result = await asyncio.to_thread(verify, spec, files, tests, repo, self.settings, self.cache, trusted=self.demo)
        return {"verification": result.model_dump()}

    async def _repair(self, state: RunState) -> Dict[str, Any]:
        before = [ResolvedFile(**f) for f in state["files"]]
        verification = Verification(**state["verification"])
        spec = RequirementSpec(**state["requirements_spec"])
        try:
            diagnosis, files = await self._agent(
                state,
                before,
                lambda work, budget, tools: agents.repair(
                    self.llm, spec, before, verification, work, tools, state.get("conversation", [])
                ),
                guard=lambda work: agents.repair_guard(before),
            )
        except SDLCError as exc:
            # Keep the change and its failed verdict instead of losing the whole run.
            return {"repair_error": str(exc)}
        old, new = ({f.filepath: f.content for f in group} for group in (before, files))
        changed = [p for p in dict.fromkeys([*old, *new]) if p not in old or p not in new or old[p] != new[p]]
        failures = [f"{c.name}: {c.summary}" for c in verification.checks if c.status == "failed"]
        update: Dict[str, Any] = {
            "files": [f.model_dump() for f in files],
            "repairs": state.get("repairs", [])
            + [{"diagnosis": diagnosis, "failures": failures, "files_changed": changed}],
            "verification": None,
        }
        if state.get("test_output"):
            tests = [{**t, "content": new.get(t["filepath"])} for t in state["test_output"]["files"]]
            update["test_output"] = {**state["test_output"], "files": tests}
        return update

    async def _revise(self, state: RunState) -> Dict[str, Any]:
        before = [ResolvedFile(**f) for f in state["files"]]
        spec = RequirementSpec(**state["requirements_spec"])
        tests = TestOutput(**state["test_output"]) if state.get("test_output") else None
        messages = state["conversation"]
        reply, spec, files, tests = await self._agent(
            state,
            before,
            lambda work, budget, tools: agents.revise(
                self.llm, state["ticket"], spec, before, tests, messages, work, budget, tools
            ),
        )
        update: Dict[str, Any] = {
            "feedback": False,
            "conversation": [*messages, {"role": "agent", "text": reply}],
            "requirements_spec": spec.model_dump(),
        }
        if files != before or update["requirements_spec"] != state["requirements_spec"]:
            update.update(
                files=[f.model_dump() for f in files],
                test_output=tests.model_dump() if tests else None,
                verification=None,
                repair_error=None,
                earlier_repairs=len(state.get("repairs", [])),
            )
        return update


def mermaid() -> str:
    return """graph TD
    START([Start]) --> CTX[Load repository, build code graph]
    CTX -->|review_pull_request| EXAMINE[Run checks on the pull request]
    EXAMINE --> REVIEW[Find problems, then try to refute them]
    REVIEW --> DONE
    CTX --> REQ[Analyze requirements]
    REQ -->|analyze_requirements| DONE([Done])
    REQ -.->|if you asked to approve them| WAIT([Waiting for you])
    WAIT -.-> REQ
    REQ -->|generate_code, full_pipeline| CODE[Generate code]
    REQ -->|generate_tests| TEST[Generate tests]
    CODE -->|full_pipeline| TEST
    CODE -->|generate_code| VERIFY{Verify}
    TEST --> VERIFY
    VERIFY -->|failed, attempts left| REPAIR[Repair]
    REPAIR --> VERIFY
    VERIFY -->|verified, unverified or failed| DONE
    DONE -.->|you reply| REVISE[Revise]
    REVISE --> VERIFY"""
