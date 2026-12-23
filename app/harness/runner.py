"""Owns running agents: starts them, stores and streams their events, and connects them to the user."""

import asyncio
import json
import re
import shutil
import textwrap
import time
from collections import OrderedDict
from typing import Any, AsyncIterator, Dict, List, Optional, Set

from sqlalchemy import func, insert, select, update

from app.codegraph.store import CodeGraph
from app.config import get_settings
from app.credentials import github_token, open_llm, secrets_of
from app.db import data_dir, engine, new_id, now_ms, run_events, runs
from app.harness import requirements
from app.harness.loop import Agent, Limits, Outcome, Totals
from app.harness.sandbox import sandbox_mode, scratch_home
from app.harness.tools import Toolbox
from app.harness.trace import Tracer
from app.harness.workspace import Workspace, WorkspaceError, is_secret, parse_repo
from app.llm.client import LLMError
from app.llm.demo import DemoClient
from app.lsp.manager import LSPManager
from app.security import redact, redact_known
from app.utils.logger import logger

ACTIVE = ("queued", "running", "waiting")
KEEP_SESSIONS = 20  # finished conversations kept in memory so the user can follow up


class RunBusy(Exception):
    pass


def workspace_for(run_id: str) -> Workspace:
    return Workspace(data_dir() / "workspaces" / run_id)


class LiveRun:
    def __init__(self, run_id: str, user_id: str):
        self.id, self.user_id = run_id, user_id
        self.known_secrets = secrets_of(user_id)
        self.subscribers: Set[asyncio.Queue] = set()
        self.approvals: Dict[str, asyncio.Future] = {}
        self.asked: Dict[str, str] = {}  # approval id -> kind
        self.task: Optional[asyncio.Task] = None
        self.agent: Optional[Agent] = None
        self.graph: Optional[CodeGraph] = None
        self.lsp: Optional[LSPManager] = None
        self.always: Set[str] = set()  # kinds of action the user has allowed for the rest of the session
        with engine().connect() as c:
            self.seq = c.execute(select(func.max(run_events.c.seq)).where(run_events.c.run_id == run_id)).scalar() or 0

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return redact(value, self.known_secrets)
        if isinstance(value, dict):
            return {k: self.clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        return value

    async def emit(self, type: str, persist: bool = True, **data) -> None:
        event = {"type": type, "data": self.clean(data), "ts": now_ms()}
        if persist:
            self.seq += 1
            event["seq"] = self.seq
            with engine().begin() as c:
                c.execute(insert(run_events).values(run_id=self.id, **event))
        for q in list(self.subscribers):
            if q.qsize() < 5000:
                q.put_nowait(event)

    async def set_status(self, status: str, **values) -> None:
        with engine().begin() as c:
            c.execute(update(runs).where(runs.c.id == self.id).values(status=status, **values))
        await self.emit("status", status=status, error=values.get("error"))

    async def approve(self, kind: str, text: str = "", **detail) -> bool:
        """Ask the user where their settings say so. ask: every edit and command. edits: commands only. auto: neither.
        Network access is always asked for, and so is every command when no sandbox contains it."""
        options = get_run(self.id)["options"]
        level = options.get("permission", "auto")
        needed = {"edit": level == "ask", "command": level != "auto" or sandbox_mode() == "none", "network": True}[kind]
        if not needed or kind in self.always:
            return True
        if options.get("unattended"):
            return False
        aid, fut = new_id()[:12], asyncio.get_running_loop().create_future()
        self.approvals[aid] = fut
        self.asked[aid] = kind
        await self.emit("approval", id=aid, kind=kind, text=text, **detail)
        await self.set_status("waiting")
        try:
            allowed = await asyncio.wait_for(fut, 3600)
        except asyncio.TimeoutError:
            allowed = False
        finally:
            self.approvals.pop(aid, None)
        await self.emit("approval_done", id=aid, allowed=allowed)
        await self.set_status("running")
        return allowed

    async def close(self) -> None:
        if self.lsp:
            await self.lsp.close()
        if self.graph:
            self.graph.close()
        if self.agent:
            await self.agent.llm.close()
        self.lsp = self.graph = self.agent = None


def get_run(run_id: str) -> Optional[dict]:
    with engine().connect() as c:
        row = c.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
    return dict(row) if row else None


class RunManager:
    def __init__(self):
        self._live: "OrderedDict[str, LiveRun]" = OrderedDict()

    def recover(self) -> None:
        """Runs do not survive a restart. Say so instead of leaving them spinning, and clear old workspaces."""
        with engine().begin() as c:
            active = c.execute(select(runs.c.id, runs.c.options).where(runs.c.status.in_(ACTIVE))).all()
            lost = [r.id for r in active if r.options.get("client") != "terminal"]  # a terminal may be busy with its own right now
            c.execute(update(runs).where(runs.c.id.in_(lost)).values(
                status="failed", error="The server restarted while this was running. Send a message to continue.", finished_at=now_ms()))
            keep = {r.id for r in c.execute(select(runs.c.id))}
        base = data_dir() / "workspaces"
        limit = time.time() - get_settings().workspace_retention_days * 86_400
        for d in base.iterdir() if base.is_dir() else ():
            if d.name not in keep or d.stat().st_mtime < limit:
                shutil.rmtree(d, ignore_errors=True)

    async def shutdown(self) -> None:
        for run in list(self._live.values()):
            if run.busy:
                run.task.cancel()
                await asyncio.gather(run.task, return_exceptions=True)
            await run.close()
        self._live.clear()

    def _live_run(self, run_id: str, user_id: str) -> LiveRun:
        run = self._live.get(run_id)
        if run is None:
            run = self._live[run_id] = LiveRun(run_id, user_id)
        self._live.move_to_end(run_id)
        return run

    async def _evict(self) -> None:
        idle = [r for r in self._live.values() if not r.busy]
        for run in idle[:max(0, len(idle) - KEEP_SESSIONS)]:
            self._live.pop(run.id, None)
            await run.close()

    def _check_capacity(self, user_id: str) -> None:
        busy = sum(r.busy and r.user_id == user_id for r in self._live.values())
        if busy >= get_settings().max_concurrent_runs_per_user:
            raise RunBusy(f"You already have {busy} tasks running. Wait for one to finish or stop it.")

    def _check_folder(self, source: dict, but: str = "") -> None:
        """Two agents in one real folder would undo and overwrite each other's work."""
        for live in self._live.values():
            if live.busy and live.id != but and source.get("in_place"):
                other = get_run(live.id)["source"]
                if other.get("in_place") and other["path"] == source["path"]:
                    raise RunBusy("Another task is working in this folder. Wait for it or stop it.")

    async def start(self, user_id: str, task: str, source: dict, options: dict, credential: dict, model: str) -> str:
        self._check_capacity(user_id)
        self._check_folder(source)
        run_id = new_id()
        title = textwrap.shorten(task, 90, placeholder="...") or task[:87]
        with engine().begin() as c:
            c.execute(insert(runs).values(id=run_id, user_id=user_id, credential_id=credential["id"], provider=credential["provider"],
                                          model=model, title=title, task=task, source=source, options=options, status="queued", created_at=now_ms()))
        live = self._live_run(run_id, user_id)
        await live.emit("user", text=task)
        live.task = asyncio.create_task(self._drive(live, task))
        await self._evict()
        return run_id

    def configure(self, run: dict, **options) -> dict:
        """Change the options of a run, such as its permission level. Takes effect at once."""
        merged = {**run["options"], **options}
        with engine().begin() as c:
            c.execute(update(runs).where(runs.c.id == run["id"]).values(options=merged))
        return {**run, "options": merged}

    async def use_model(self, run: dict, credential: dict, model: str) -> None:
        live = self._live_run(run["id"], run["user_id"])
        if live.busy:
            raise RunBusy("Stop the task before changing its model")
        llm = open_llm(run["user_id"], credential["id"], model)
        with engine().begin() as c:
            c.execute(update(runs).where(runs.c.id == run["id"]).values(credential_id=credential["id"], provider=credential["provider"], model=model))
        if live.agent:
            await live.agent.switch_model(llm)
        else:
            await llm.close()

    async def undo(self, run: dict) -> dict:
        """Take back the file changes of the latest request that made any."""
        live, ws = self._live_run(run["id"], run["user_id"]), workspace_for(run["id"])
        if live.busy:
            raise RunBusy("Stop the task before undoing its changes")
        turns = _read_turns(ws)
        if not ws.exists or not turns:
            raise RunBusy("There is nothing to undo")
        turn = turns.pop()
        restored, kept = await ws.undo(turn["before"], turn["after"])
        _write_turns(ws, turns)
        files = await ws.changes()
        # The verdict was about code that is no longer there.
        result = {**(run["result"] or {}), "files": files, "outcome": "undone", "evidence": None, "caution": "", "reason": "The last changes were undone"}
        with engine().begin() as c:
            c.execute(update(runs).where(runs.c.id == run["id"]).values(result=result, diff=live.clean(await ws.diff())))
        if live.agent and restored:
            live.agent.preface += (f"[The user undid your changes to {', '.join(restored)}, so those files are back to how they were before "
                                   "that request. Do not redo them unless asked.]\n\n")
            await asyncio.to_thread(live.graph.sync)
            live.lsp.files_changed(restored)
        done = {"restored": restored, "kept": kept, "request": turn["request"]}
        await live.emit("undo", **done)
        return {**done, "left": len(turns)}

    async def message(self, run: dict, text: str, mode: Optional[str] = None) -> str:
        """Steer a running task, or carry on with a finished one."""
        live = self._live_run(run["id"], run["user_id"])
        if live.busy and mode and mode != run["options"].get("mode", "build"):
            raise RunBusy("Stop the task before switching between planning and building")
        if not live.busy:
            self._check_folder(run["source"], run["id"])
        if mode:
            run = self.configure(run, mode=mode)
        await live.emit("user", text=text)
        if live.busy and live.agent:
            live.agent.inbox.append(text)
            return "steered"
        if live.busy:
            raise RunBusy("The task is still being set up. Try again in a moment.")
        self._check_capacity(run["user_id"])
        live.task = asyncio.create_task(self._drive(live, text))
        return "resumed"

    def approve(self, run_id: str, approval_id: str, allowed: bool, always: bool) -> bool:
        live = self._live.get(run_id)
        fut = live.approvals.get(approval_id) if live else None
        if fut is None or fut.done():
            return False
        if allowed and always:
            live.always.add(live.asked[approval_id])
        fut.set_result(allowed)
        return True

    async def cancel(self, run_id: str) -> bool:
        live = self._live.get(run_id)
        if not live or not live.busy:
            return False
        live.task.cancel()
        await asyncio.gather(live.task, return_exceptions=True)
        return True

    async def forget(self, run_id: str) -> None:
        await self.cancel(run_id)
        live = self._live.pop(run_id, None)
        if live:
            await live.close()
        workspace_for(run_id).remove()

    async def subscribe(self, run: dict, after: int) -> AsyncIterator[Optional[dict]]:
        """Stored events first, then live ones. Yields None as a heartbeat."""
        live, queue = self._live_run(run["id"], run["user_id"]), asyncio.Queue()
        live.subscribers.add(queue)
        try:
            with engine().connect() as c:
                rows = c.execute(select(run_events).where(run_events.c.run_id == run["id"], run_events.c.seq > after)
                                 .order_by(run_events.c.seq)).mappings().all()
            for r in rows:
                after = r["seq"]
                yield {"type": r["type"], "data": r["data"], "ts": r["ts"], "seq": r["seq"]}
            while live.busy or not queue.empty():
                try:
                    event = await asyncio.wait_for(queue.get(), 15)
                except asyncio.TimeoutError:
                    yield None
                    continue
                if event.get("seq", after + 1) > after:
                    after = event.get("seq", after)
                    yield event
        finally:
            live.subscribers.discard(queue)

    # ---- one request, start to finish ------------------------------------------

    async def _drive(self, live: LiveRun, text: str) -> None:
        row, tracer = get_run(live.id), Tracer(live.id, live.clean)
        ws = workspace_for(live.id)
        final: Dict[str, Any] = {}
        status, before, request = "failed", "", text
        try:
            await live.set_status("running", error=None)
            async with tracer.span("run", row["title"], input=text, provider=row["provider"], model=row["model"]) as span:
                if live.agent is None:
                    text = await self._prepare(live, row, ws, tracer, text)
                else:
                    live.agent.tracer = tracer
                    live.agent.switch_mode(row["options"].get("mode", "build"))
                before = await ws.tree()
                outcome = await live.agent.run(text)
                span.output = f"{outcome.status}: {outcome.summary}"
                span.attrs["outcome"] = outcome.status
                final["result"] = await self._result(live, ws, outcome, row)
                status = "completed"
        except asyncio.CancelledError:
            status = "cancelled"
        except (LLMError, WorkspaceError) as e:
            final["error"] = live.clean(str(e))
        except Exception as e:  # noqa: BLE001 - a crash here must still end the run for the user
            logger.exception(f"Run {live.id} failed")
            final["error"] = f"Something went wrong in the agent ({type(e).__name__}). The trace shows where."
        if live.agent:
            t = live.agent.totals
            final |= {"steps": t.steps, "input_tokens": t.input, "cached_tokens": t.cached, "output_tokens": t.output}
        try:
            if ws.exists:
                if before and (after := await ws.tree()) != before:
                    _write_turns(ws, [*_read_turns(ws), {"before": before, "after": after, "request": request[:200]}])
                    await live.emit("checkpoint", turns=len(_read_turns(ws)))
                final["diff"] = live.clean(await ws.diff())
                if status != "completed" and (files := await ws.changes()):
                    final["result"] = {**(row["result"] or {}), "outcome": "stopped", "files": files, "summary": "", "reason": final.get("error") or "Stopped"}
        except WorkspaceError as e:
            logger.warning(f"Could not read the diff of run {live.id}: {e}")
        if "result" in final:
            final["result"] = live.clean(final["result"])
            await live.emit("result", **final["result"])
        await live.set_status(status, finished_at=now_ms(), **final)
        await tracer.export()

    async def _prepare(self, live: LiveRun, row: dict, ws: Workspace, tracer: Tracer, text: str) -> str:
        """Workspace, code graph, language servers and model. Returns the opening message for the agent."""
        source, options = row["source"], row["options"]
        repo = parse_repo(source["url"]) if source.get("type") == "git" else None
        llm = DemoClient() if source.get("type") == "demo" else open_llm(live.user_id, row["credential_id"], row["model"])
        if not ws.exists:
            if ws.dir.exists():
                ws.remove()
            if row["result"] and row["steps"]:
                await live.emit("notice", level="warning", text="The earlier workspace has expired, so this starts from a fresh copy.")
            async with tracer.span("index", "workspace", input=repo["slug"] if repo else source.get("path", "empty")):
                await live.emit("setup", text=f"Cloning {repo['slug']}" if repo else
                                f"Working in {source['path']}" if source.get("in_place") else "Preparing the workspace")
                await ws.create(source, github_token(live.user_id) if repo and repo["host"] == "github.com" else "")
        live.graph = CodeGraph(ws.repo, ws.dir / "graph.db", ws.files_now)
        async with tracer.span("index", "code graph") as span:
            stats = await asyncio.to_thread(live.graph.sync)
            span.attrs.update(stats)
        await live.emit("setup", text=f"Mapped {stats['files']} files and {stats['symbols']} symbols", stats=stats)
        home = scratch_home(ws.dir)
        live.lsp = LSPManager(ws.repo, home)

        async def on_plan(steps):
            await live.emit("plan", steps=steps)

        tools = Toolbox(ws, live.graph, live.lsp, home, options.get("mode", "build"), repo["slug"] if repo and repo["host"] == "github.com" else None,
                        live.approve, on_plan, max(4_000, min(24_000, int(llm.context * 0.35))),
                        lambda t, hidden=_dotenv_secrets(ws.repo): redact_known(t, hidden))
        s = get_settings()
        live.agent = Agent(llm, tools, tracer, live.emit, Limits(s.run_max_steps, s.run_max_tokens), options.get("mode", "build"))
        live.agent.totals = Totals(row["steps"], row["input_tokens"], row["cached_tokens"], row["output_tokens"])
        parts = []
        if row["steps"]:  # continuing after a restart: the conversation is gone but the work is not
            files = ", ".join(c["path"] for c in await ws.changes()) or "none"
            parts.append(f"Earlier request in this workspace: {row['task']}\nIts outcome: {(row['result'] or {}).get('summary') or 'interrupted'}\n"
                         f"Files already changed: {files}")
        elif options.get("requirements"):
            parts.append(await self._requirements(live, llm, tracer, text))
        overview = await asyncio.to_thread(live.graph.overview, min(5000, int(llm.context * 0.2)))
        files = await ws.files()
        rules = _conventions(ws.repo, files, min(12_000, int(llm.context * 0.3)))
        parts.append(f"<repository_map>\n{overview}\n</repository_map>\n{len(files)} files in total.")
        parts.append(rules)
        if "run_command" not in tools.by_name and options.get("mode") != "plan":
            parts.append("Commands cannot be run in this environment, so check your work by reading it.")
        return "\n\n".join([f"Task:\n{text}", *filter(None, parts)])

    async def _requirements(self, live: LiveRun, llm, tracer: Tracer, text: str) -> str:
        """Turn a ticket into numbered requirements the agent can be held to."""
        async with tracer.span("llm", "requirements", input=text) as span:
            try:
                items = await requirements.extract(llm, text, live.graph.overview(3000))
            except Exception as e:  # noqa: BLE001 - helpful but not essential, so the task goes on without it
                span.status, span.output = "error", str(e)
                await live.emit("notice", level="warning", text="Could not turn the task into a list of requirements. Continuing with the task as written.")
                return ""
            span.output = json.dumps(items, indent=1)
        await live.emit("requirements", items=items)
        rows = "\n".join(f"- {r['id']}: {r['description']}" + "".join(f"\n    must: {a}" for a in r["acceptance"]) for r in items)
        return f"Requirements drawn from the task. Meet each one, and where they conflict with the task, follow the task:\n{rows}"

    async def _result(self, live: LiveRun, ws: Workspace, outcome: Outcome, row: dict) -> dict:
        files = await ws.changes()
        previous = row["result"] or {}
        return {"outcome": outcome.status, "summary": outcome.summary, "reason": outcome.reason, "evidence": outcome.evidence, "caution": outcome.caution,
                "files": files, "pull_request": previous.get("pull_request"),
                "checks": [{"command": c["command"], "exit": c["exit"]} for c in live.agent.tools.checks][-10:]}


def _read_turns(ws: Workspace) -> List[dict]:
    path = ws.dir / "turns.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def _write_turns(ws: Workspace, turns: List[dict]) -> None:
    (ws.dir / "turns.json").write_text(json.dumps(turns[-50:]), "utf-8")


def _conventions(repo, files: List[str], limit: int) -> str:
    """The project's own instructions for people and agents."""
    parts, left, seen = [], limit, set()
    for name in ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md"):
        if name in files and left > 500:
            text = (repo / name).read_text("utf-8", "replace").strip()
            if text and text not in seen:  # one is often a copy of the other
                seen.add(text)
                parts.append(f"## {name}\n{text[:left]}" + ("\n[cut short, read the file for the rest]" if len(text) > left else ""))
                left -= len(text)
    return "<project_conventions>\n" + "\n\n".join(parts) + "\n</project_conventions>" if parts else ""


def _dotenv_secrets(repo) -> List[str]:
    """Values a command could print from the project's .env files. The files themselves are never opened by a tool."""
    out = set()
    for path in repo.glob(".env*"):
        if path.is_file() and is_secret(path.name):
            for key, value in re.findall(r"^\s*(?:export\s+)?(\w+)\s*=\s*(.+?)\s*$", path.read_text("utf-8", "replace"), re.M):
                value = value.strip("'\"")
                if len(value) >= 8 and re.search(r"KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|_URL|DSN", key, re.I) and not re.fullmatch(r"https?://[^@]*", value):
                    out.add(value)
    return sorted(out, key=len, reverse=True)


manager = RunManager()


def list_runs(user_id: str, limit: int = 50) -> List[dict]:
    cols = [c for c in runs.c if c.name not in ("diff", "task")]
    with engine().connect() as c:
        return [dict(r) for r in c.execute(select(*cols).where(runs.c.user_id == user_id).order_by(runs.c.created_at.desc()).limit(limit)).mappings()]
