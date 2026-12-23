"""Runs pipelines in the background and records everything they do.

A run is independent of the request that started it: closing the browser does not stop
it, and its events can be replayed from the store at any time.
"""

import asyncio
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional

from app.accounts import Accounts
from app.codegraph.graph import FactsCache
from app.config import Settings
from app.errors import ConflictError, NotFoundError, RateLimitedError, SDLCError
from app.llm.client import LLMClient
from app.llm.demo import DemoClient
from app.llm.providers import Connection
from app.orchestration.graph import STEPS, Pipeline
from app.orchestration.store import RunStore, now
from app.schemas.pipeline import ResolvedFile
from app.services.github_service import GitHubService
from app.utils.logger import logger

FINAL_EVENTS = {"workflow_complete", "workflow_error"}
RESUMABLE = {"failed", "interrupted", "cancelled"}
STOPPED = "The server stopped during this run. Resume it to continue."


def make_llm(connection: Connection, settings: Settings, on_span: Callable[[dict], None]):
    return DemoClient(on_span) if connection.kind == "demo" else LLMClient(connection, settings, on_span)


def _step_result(name: str, state: dict) -> Dict[str, Any]:
    """The few numbers worth showing next to a finished step."""
    if name == "load_context":
        graph = state["context"].get("graph") or {}
        return {"files": state["context"]["file_count"], "symbols": graph.get("symbols", 0)}
    if name == "analyze_requirements":
        return {"requirements": len(state["requirements_spec"]["requirements"])}
    if name == "generate_code":
        return {"files": len(state["files"])}
    if name == "generate_tests":
        return {"tests": len(state["test_output"]["tests"])}
    if name == "verify":
        return {"verdict": state["verification"]["verdict"]}
    if state.get("repair_error"):
        return {"error": state["repair_error"]}
    return {"files_changed": len(state["repairs"][-1]["files_changed"])}


class RunManager:
    def __init__(self, settings: Settings, accounts: Accounts):
        self.settings, self.accounts = settings, accounts
        folder = Path(settings.data_dir)
        self.store = RunStore(folder / "runs.db")
        self.cache = FactsCache(folder / "graph.db")
        self._tasks: Dict[str, asyncio.Task] = {}
        self._users: Dict[str, str] = {}  # run id -> user id, for running ones
        self._cancelled: set = set()
        self._changed: Dict[str, asyncio.Event] = {}
        self._publishing: set = set()
        if accounts.owner_id():
            self.store.adopt(accounts.owner_id())
        for record in self.store.with_status("running"):
            # The process stopped while this was running.
            self._finish(record, "interrupted", STOPPED)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.store.close()
        self.cache.close()

    def get(self, run_id: str, user: Optional[dict] = None) -> dict:
        """The run, if it belongs to `user`. Someone else's run looks like one that does not exist."""
        record = self.store.get(run_id)
        if not record or (user and self.store.owner(run_id) != user["id"]):
            raise NotFoundError(f"No run with id {run_id!r}")
        return record

    def _check_capacity(self, user: dict) -> None:
        active = sum(user_id == user["id"] for user_id in self._users.values())
        if active >= self.settings.max_active_runs:
            raise RateLimitedError(f"You already have {active} active runs. Wait for one to finish, or stop it.")

    def start(
        self,
        user: dict,
        ticket: dict,
        action: str,
        github_repo: Optional[str] = None,
        pull_request: Optional[dict] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict:
        self._check_capacity(user)
        connection = self.accounts.connection(user, provider, model)
        record = {
            "id": uuid.uuid4().hex[:12],
            "user_id": user["id"],
            "status": "running",
            "provider": connection.provider,
            "model": connection.model,
            "started_at": now(),
            "completed_at": None,
            "error": None,
            "steps": [],
            "usage": {"model_calls": 0, "tool_calls": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0},
            "pull_request_url": None,
            "state": {
                "ticket": ticket,
                "action": action,
                "github_repo": github_repo,
                "pull_request": pull_request,
                "files": [],
                "repairs": [],
            },
        }
        self._launch(record, user, connection, resumed=False)
        return record

    def resume(self, run_id: str, user: dict) -> dict:
        record = self.get(run_id, user)
        if record["status"] not in RESUMABLE:
            raise ConflictError(f"Run {run_id} is {record['status']}; only a run that stopped early can resume.")
        if run_id in self._tasks:
            raise ConflictError("This run is still stopping. Try again in a moment.")
        self._check_capacity(user)
        # Before there were accounts, "openai" meant the model configured in .env.
        provider = "server" if "user_id" not in record and record["provider"] == "openai" else record["provider"]
        connection = self.accounts.connection(user, provider, record["model"])
        record.update(status="running", error=None, completed_at=None)
        self._launch(record, user, connection, resumed=True)
        return record

    async def cancel(self, run_id: str, user: dict) -> dict:
        self.get(run_id, user)
        task = self._tasks.get(run_id)
        if not task:
            raise ConflictError("This run is not active.")
        self._cancelled.add(run_id)
        task.cancel()
        await asyncio.wait([task])
        self._cancelled.discard(run_id)
        return self.get(run_id)

    async def wait(self, run_id: str) -> dict:
        task = self._tasks.get(run_id)
        if task:
            await asyncio.shield(task)
        return self.get(run_id)

    async def events(self, run_id: str, after: int = 0) -> AsyncIterator[dict]:
        """Past events, then live ones until the run ends."""
        while True:
            running = run_id in self._tasks
            changed = self._changed.setdefault(run_id, asyncio.Event()) if running else None
            for event in self.store.events(run_id, after):
                after = event["seq"]
                yield event
            if not running:
                return
            await changed.wait()

    # -- execution ---------------------------------------------------------

    def _emit(self, record: dict, event: str, **data) -> None:
        """Save the record together with an event about it, then wake the listeners."""
        self.store.save(record)
        self.store.add_event(record["id"], {"event": event, "thread_id": record["id"], "timestamp": now(), **data})
        self._wake(record["id"])

    def _wake(self, run_id: str) -> None:
        changed = self._changed.pop(run_id, None)
        if changed:
            changed.set()

    def _finish(self, record: dict, status: str, error: Optional[str] = None) -> None:
        for step in record["steps"]:
            if step["status"] == "running":
                step.update(status="failed", completed_at=now(), error=error)
                self._emit(record, "node_error", node=step["name"], error=error)
        record.update(status=status, error=error, completed_at=now())
        if error:
            self._emit(record, "workflow_error", status=status, error=error)
        else:
            verdict = (record["state"].get("verification") or {}).get("verdict")
            self._emit(record, "workflow_complete", status=status, verdict=verdict)

    def _launch(self, record: dict, user: dict, connection: Connection, resumed: bool) -> None:
        run_id = record["id"]
        self._emit(record, "workflow_start", action=record["state"]["action"], resumed=resumed)
        task = asyncio.create_task(self._execute(record, self.accounts.settings_for(user), connection))
        self._tasks[run_id] = task
        self._users[run_id] = user["id"]

        def done(_):
            del self._tasks[run_id], self._users[run_id]
            if self.store.get(run_id)["status"] == "running":  # cancelled before its first step
                self._stopped(record)
            self._wake(run_id)

        task.add_done_callback(done)

    def _stopped(self, record: dict) -> None:
        if record["id"] in self._cancelled:
            self._finish(record, "cancelled", "You stopped this run. Resume it to continue.")
        else:
            self._finish(record, "interrupted", STOPPED)

    async def _execute(self, record: dict, settings: Settings, connection: Connection) -> None:
        def on_span(span: dict) -> None:
            usage = record.setdefault("usage", {})
            usage[f"{span['kind']}_calls"] = usage.get(f"{span['kind']}_calls", 0) + 1
            for key in ("input_tokens", "cached_tokens", "output_tokens"):
                usage[key] = usage.get(key, 0) + (span.get(key) or 0)
            step = {"step": len(record["steps"]) - 1, "ended_at": now()}
            self._emit(record, "span", span=self.store.add_span(record["id"], {**span, **step}))

        llm = pipeline = None
        try:
            llm = make_llm(connection, settings, on_span)
            pipeline = Pipeline(settings, llm, self.cache, connection.kind == "demo")
            async for chunk in pipeline.graph.astream(record["state"], stream_mode="debug"):
                name = chunk["payload"].get("name")
                if name not in STEPS:
                    continue
                if chunk["type"] == "task":
                    record["steps"].append(
                        {"name": STEPS[name], "status": "running", "started_at": now(), "completed_at": None}
                    )
                    self._emit(record, "node_start", node=STEPS[name])
                elif chunk["type"] == "task_result" and not chunk["payload"].get("error"):
                    record["state"].update(dict(chunk["payload"]["result"]))
                    result = _step_result(name, record["state"])
                    record["steps"][-1].update(status="completed", completed_at=now(), result=result)
                    self._emit(record, "node_complete", node=STEPS[name], result=result)
            self._finish(record, "completed")
        except asyncio.CancelledError:
            self._stopped(record)
            raise
        except SDLCError as exc:
            self._finish(record, "failed", str(exc))
        except Exception as exc:
            logger.exception(f"Run {record['id']} failed")
            self._finish(record, "failed", f"Unexpected error: {type(exc).__name__}: {exc}")
        finally:
            if pipeline:
                pipeline.close()
            if llm:
                await llm.close()

    # -- publishing --------------------------------------------------------

    async def publish(self, run_id: str, user: dict) -> dict:
        """Open a draft pull request with the run's files. Only ever called by a person's click."""
        record, settings = self.get(run_id, user), self.accounts.settings_for(user)
        if not settings.enable_pr_creation or not settings.github_token:
            raise ConflictError("Connect GitHub in Settings to create pull requests.")
        state, context = record["state"], record["state"].get("context") or {}
        verdict = (state.get("verification") or {}).get("verdict")
        if record["pull_request_url"]:
            raise ConflictError(f"This run already has a pull request: {record['pull_request_url']}")
        if record["status"] != "completed" or not state["files"] or not context.get("repo"):
            raise ConflictError("Only a completed run that changed files in a repository can become a pull request.")
        if verdict == "failed":
            raise ConflictError("Verification failed, so this change cannot be published.")
        if run_id in self._publishing:
            raise ConflictError("A pull request for this run is already being created.")
        self._publishing.add(run_id)
        try:
            ticket = state["ticket"]
            async with GitHubService(settings) as github:
                record["pull_request_url"] = await github.create_pull_request(
                    context["repo"],
                    context["base_branch"],
                    context["base_sha"],
                    f"ai-sdlc/{run_id}",
                    f"{ticket['ticket_id']}: {ticket['title']}"[:200],
                    pull_request_body(record),
                    [ResolvedFile(**f) for f in state["files"]],
                )
            self.store.save(record)
        finally:
            self._publishing.discard(run_id)
        return record


def pull_request_body(record: dict) -> str:
    state = record["state"]
    verification = state["verification"]
    lines: List[str] = [state["requirements_spec"]["context_summary"], "", "## Requirements"]
    lines += [f"- **{r['id']}** {r['description']}" for r in state["requirements_spec"]["requirements"]]
    lines += ["", f"## Verification: {verification['verdict']}"]
    lines += [f"- {c['name']}: {c['status']}. {c['summary']}" for c in verification["checks"]]
    steps = (state.get("code_output") or {}).get("integration_steps", [])
    if steps:
        lines += ["", "## Integration steps"] + [f"- {step}" for step in steps]
    lines += [
        "",
        f"Generated by AI SDLC Agent (run `{record['id']}`, model `{record['model']}`). Review before merging.",
    ]
    return "\n".join(lines)
