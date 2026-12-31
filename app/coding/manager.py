"""Owns running coding sessions: starts them, stores and streams their events, and connects them to the user."""

import asyncio
import json
import os
import re
import shutil
import textwrap
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Set, Tuple

from app.accounts import Accounts
from app.codegraph.graph import FactsCache
from app.coding import uploads
from app.coding.demo import DemoClient
from app.coding.graph import LiveGraph
from app.coding.loop import Agent, Limits, Outcome, Totals
from app.coding.lsp import LSPManager
from app.coding.model import LLMClient, LLMError
from app.coding.sandbox import sandbox_mode, scratch_home
from app.coding.store import Store, new_id, now_ms
from app.coding.tools import Toolbox
from app.coding.trace import Tracer
from app.coding.workspace import Workspace, WorkspaceError, is_secret, parse_repo, token_for
from app.config import Settings
from app.errors import ConflictError, NotFoundError, RateLimitedError, SDLCError
from app.llm.mcp import Connectors
from app.llm.providers import Connection
from app.llm.redact import redact
from app.utils.logger import logger

ACTIVE = ("queued", "running", "waiting")
KEEP = 20  # finished conversations kept in memory so the user can follow up


def alive_elsewhere(session: dict) -> bool:
    """Is another process, such as a terminal, working on this right now?"""
    pid = session["options"].get("pid")
    if session["status"] not in ACTIVE or not pid or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def without(text: str, secrets: List[str]) -> str:
    for secret in secrets:
        if len(secret) >= 8:
            text = text.replace(secret, "[redacted]")
    return text


class Live:
    """A session in memory: its agent, whoever is watching, and questions waiting for an answer."""

    def __init__(self, manager: "SessionManager", session_id: str, user_id: str):
        self.manager, self.store, self.id, self.user_id = manager, manager.store, session_id, user_id
        self.secrets: List[str] = []
        self.watchers: Set[asyncio.Queue] = set()
        self.approvals: Dict[str, Tuple[asyncio.Future, str]] = {}  # id -> (answer, kind)
        self.always: Set[str] = set()  # kinds of action the user has allowed for the rest of the session
        self.task: Optional[asyncio.Task] = None
        self.steering = False
        self.agent: Optional[Agent] = None
        self.settings: Optional[Settings] = None
        self.graph: Optional[LiveGraph] = None
        self.lsp: Optional[LSPManager] = None
        self.connectors: Optional[Connectors] = None

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return redact(without(value, self.secrets))
        if isinstance(value, dict):
            return {k: self.clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        return value

    async def emit(self, type: str, persist: bool = True, **data) -> None:
        event = {"type": type, "data": self.clean(data), "ts": now_ms()}
        if persist:
            event["seq"] = self.store.add_event(self.id, type, event["data"], event["ts"])
        for q in list(self.watchers):
            if q.qsize() < 5000:
                q.put_nowait(event)

    async def set_status(self, status: str, **values) -> None:
        self.store.update(self.id, status=status, **values)
        await self.emit("status", status=status, error=values.get("error"))

    async def approve(self, kind: str, text: str = "", **detail) -> bool:
        """Ask the user where their settings say so. ask: every edit and command. edits: commands only. auto: neither.
        Network access is always asked for, and so is every command when no sandbox contains it."""
        options = self.store.get(self.id)["options"]
        level = options.get("permission", "auto")
        bare = self.settings is not None and sandbox_mode(self.settings) == "none"
        needed = {"edit": level == "ask", "command": level != "auto" or bare, "connector": level != "auto", "network": True}[kind]
        if not needed or kind in self.always:
            return True
        if options.get("unattended"):
            return False
        aid, answer = new_id()[:12], asyncio.get_running_loop().create_future()
        self.approvals[aid] = (answer, kind)
        await self.emit("approval", id=aid, kind=kind, text=text, **detail)
        await self.set_status("waiting")
        try:
            allowed = await asyncio.wait_for(answer, 3600)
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
        if self.connectors:
            await asyncio.to_thread(self.connectors.close)
        if self.agent:
            await self.agent.llm.close()
        self.lsp = self.graph = self.agent = self.connectors = None


class SessionManager:
    def __init__(self, settings: Settings, accounts: Accounts, cache: Optional[FactsCache] = None):
        self.settings, self.accounts = settings, accounts
        self.folder = Path(settings.data_dir).expanduser().resolve()
        self.store = Store(self.folder / "sessions.db")
        self._own_cache = None if cache else FactsCache(self.folder / "graph.db")
        self.cache = cache or self._own_cache
        self._live: "OrderedDict[str, Live]" = OrderedDict()
        self._graphs: "OrderedDict[str, LiveGraph]" = OrderedDict()  # of the sessions whose code map was opened last

    def recover(self) -> None:
        """Sessions do not survive the process they ran in. Say so instead of leaving them spinning, and clear old workspaces."""
        for session in self.store.with_status(*ACTIVE):
            if not alive_elsewhere(session):
                self.store.update(session["id"], status="failed", finished_at=now_ms(),
                                  error="The app stopped while this was running. Send a message to continue.")
        self.clear_old()

    def clear_old(self) -> None:
        """Give back the disk space of workspaces and uploads nobody has used for a while."""
        uploads.clear_old()
        base = self.folder / "workspaces"
        folders = list(base.iterdir()) if base.is_dir() else []  # before asking which are known, as a new one is known first
        known, limit = self.store.ids(), time.time() - self.settings.workspace_retention_days * 86_400
        for d in folders:
            if d.name in known:
                if self.busy(d.name) or d.stat().st_mtime >= limit:
                    continue
                row = self.store.get(d.name)
                if row and (alive_elsewhere(row) or (row["finished_at"] or row["created_at"]) >= limit * 1000):
                    continue
            shutil.rmtree(d, ignore_errors=True)

    async def shutdown(self) -> None:
        for live in list(self._live.values()):
            if live.busy:
                live.task.cancel()
                await asyncio.gather(live.task, return_exceptions=True)
            await live.close()
        self._live.clear()
        self.store.close()
        if self._own_cache:
            self._own_cache.close()

    def workspace(self, session_id: str) -> Workspace:
        return Workspace(self.folder / "workspaces" / session_id)

    def graph(self, session_id: str) -> LiveGraph:
        """Kept between requests: linking a large project again for every click would take seconds."""
        live, ws = self._live.get(session_id), self.workspace(session_id)
        graph = live.graph if live and live.graph else self._graphs.pop(session_id, None) or LiveGraph(ws.repo, ws.files_now, self.cache)
        self._graphs[session_id] = graph
        while len(self._graphs) > 4:
            self._graphs.popitem(last=False)
        return graph

    def get(self, session_id: str, user: Optional[dict] = None) -> dict:
        """The session, if it belongs to `user`. Someone else's looks like one that does not exist."""
        session = self.store.get(session_id)
        if not session or (user and session["user_id"] != user["id"]):
            raise NotFoundError("No such session")
        return session

    def busy(self, session_id: str) -> bool:
        return session_id in self._live and self._live[session_id].busy

    def _of(self, session: dict) -> Live:
        live = self._live.get(session["id"])
        if live is None:
            live = self._live[session["id"]] = Live(self, session["id"], session["user_id"])
        self._live.move_to_end(session["id"])
        return live

    async def _evict(self) -> None:
        idle = [x for x in self._live.values() if not x.busy and not x.watchers]
        for live in idle[:max(0, len(idle) - KEEP)]:
            self._live.pop(live.id, None)
            await live.close()

    # ---- starting and steering -------------------------------------------------

    def _check(self, user_id: str, source: dict, own: str = "") -> None:
        active = [x for x in self._live.values() if x.busy and x.user_id == user_id]
        if len(active) >= self.settings.max_active_runs:
            raise RateLimitedError(f"You already have {len(active)} sessions working. Wait for one to finish or stop it.")
        if source.get("in_place"):  # two agents in one real folder would undo and overwrite each other's work
            for other in self.store.with_status(*ACTIVE):
                same = other["id"] != own and other["source"].get("in_place") and other["source"]["path"] == source["path"]
                if same and (self.busy(other["id"]) or alive_elsewhere(other)):
                    raise ConflictError("Another session is working in this folder. Wait for it or stop it.")

    async def start(self, user: dict, task: str, source: dict, options: dict, provider: Optional[str] = None, model: Optional[str] = None) -> str:
        self._check(user["id"], source)
        connection = None if source["type"] == "demo" else self.accounts.connection(user, provider, model)
        if connection and connection.kind == "demo":
            raise ConflictError("Connect a model in Settings first")
        title = textwrap.shorten(task.strip().split("\n\n")[0], 90, placeholder="...") or task[:87]
        session_id = self.store.create(
            user["id"], title=title, task=task, source=source, options={**options, "pid": os.getpid()},
            provider=connection.provider if connection else "demo", model=connection.model if connection else "scripted demo")
        live = self._of(self.store.get(session_id))
        await live.emit("user", text=task)
        live.task = asyncio.create_task(self._drive(live, task))
        await self._evict()
        return session_id

    def configure(self, session: dict, **options) -> dict:
        """Change the options of a session, such as its permission level. Takes effect at once."""
        merged = {**self.store.get(session["id"])["options"], **options}
        self.store.update(session["id"], options=merged)
        return {**session, "options": merged}

    def _client(self, live: Live, connection: Connection) -> LLMClient:
        client = LLMClient(connection)
        if connection.provider != "server":
            def validate() -> None:
                try:
                    current = self.accounts.connection(self.accounts.user(live.user_id), connection.provider, connection.model)
                except SDLCError as e:
                    raise LLMError("auth", str(e)) from e
                if current != connection:
                    raise LLMError("auth", "The model key changed. Send your message again.")

            client.validate = validate
            if connection.api_key:
                live.secrets.append(connection.api_key)
        return client

    async def use_model(self, session: dict, provider: Optional[str], model: Optional[str]) -> None:
        live = self._of(session)
        if live.busy or alive_elsewhere(session):
            raise ConflictError("Stop the session before changing its model")
        connection = self.accounts.connection(self.accounts.user(session["user_id"]), provider or session["provider"], model)
        self.store.update(session["id"], provider=connection.provider, model=connection.model)
        if live.agent:
            await live.agent.switch_model(self._client(live, connection))

    async def message(self, session: dict, text: str, mode: Optional[str] = None) -> str:
        """Steer a working session, or carry on with a finished one."""
        if alive_elsewhere(session):
            raise ConflictError("Another terminal or server is working on this session")
        live = self._of(session)
        if live.busy and mode and mode != session["options"].get("mode", "build"):
            raise ConflictError("Stop the session before switching between planning and building")
        if live.busy and not live.steering:
            raise ConflictError("The agent is starting or finishing. Try again in a moment.")
        if not live.busy:
            self._check(session["user_id"], session["source"], session["id"])
            self.configure(session, pid=os.getpid(), **({"mode": mode} if mode else {}))
        await live.emit("user", text=text)
        if live.busy:
            live.agent.inbox.append(text)
            return "steered"
        live.task = asyncio.create_task(self._drive(live, text))
        return "resumed"

    def approve(self, session_id: str, approval_id: str, allowed: bool, always: bool) -> bool:
        live = self._live.get(session_id)
        answer, kind = live.approvals.get(approval_id, (None, "")) if live else (None, "")
        if answer is None or answer.done():
            return False
        if allowed and always:
            live.always.add(kind)
        answer.set_result(allowed)
        return True

    async def cancel(self, session_id: str) -> bool:
        live = self._live.get(session_id)
        if not live and alive_elsewhere(self.get(session_id)):
            raise ConflictError("This session is running in a terminal. Stop it there.")
        if not live or not live.busy:
            return False
        task = live.task
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        # Cancellation can precede the first instruction of _drive.
        if live.task is task and self.get(session_id)["status"] in ACTIVE:
            await live.set_status("cancelled", finished_at=now_ms())
        return True

    async def undo(self, session: dict) -> dict:
        """Take back the file changes of the latest request that made any."""
        live, ws = self._of(session), self.workspace(session["id"])
        if live.busy or alive_elsewhere(session):
            raise ConflictError("Stop the session before undoing its changes")
        turns = _read_turns(ws)
        if not ws.exists or not turns:
            raise ConflictError("There is nothing to undo")
        turn = turns.pop()
        restored, kept = await ws.undo(turn["before"], turn["after"])
        _write_turns(ws, turns)
        # The verdict was about code that is no longer there.
        reason = f"Left {len(kept)} changed paths alone" if kept else "The last changes were undone"
        result = {**(session["result"] or {}), "files": await ws.changes(), "outcome": "undone", "evidence": None, "caution": "",
                  "reason": reason, **await _pull_request(ws, session["result"] or {})}
        self.store.update(session["id"], result=result, diff=live.clean(await ws.diff()))
        if live.agent and restored:
            live.agent.preface += (f"[The user undid your changes to {', '.join(restored)}, so those files are back to how they were before "
                                   "that request. Do not redo them unless asked.]\n\n")
            live.lsp.files_changed(restored)
        done = {"restored": restored, "kept": kept, "request": turn["request"]}
        await live.emit("undo", **done)
        return {**done, "left": len(turns)}

    async def forget(self, session: dict) -> None:
        if alive_elsewhere(session):
            raise ConflictError("Another terminal or server is working on this session")
        await self.cancel(session["id"])
        live = self._live.pop(session["id"], None)
        self._graphs.pop(session["id"], None)
        if live:
            await live.close()
        self.workspace(session["id"]).remove()
        self.store.delete(session["id"])

    async def subscribe(self, session: dict, after: int) -> AsyncIterator[Optional[dict]]:
        """Stored events first, then live ones. Yields None as a heartbeat."""
        live, queue = self._of(session), asyncio.Queue()
        live.watchers.add(queue)
        try:
            for event in self.store.events(session["id"], after):
                after = event["seq"]
                yield event
            while not live.busy and alive_elsewhere(self.store.get(session["id"]) or session):
                await asyncio.sleep(1)  # a terminal is working on it, so follow what it writes down
                yield None
                for event in self.store.events(session["id"], after):
                    after = event["seq"]
                    yield event
            for event in self.store.events(session["id"], after) if not live.busy else ():
                after = event["seq"]
                yield event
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
            live.watchers.discard(queue)

    # ---- one request, start to finish ------------------------------------------

    async def _drive(self, live: Live, text: str) -> None:
        row, tracer, ws = self.store.get(live.id), Tracer(self.store, live.id, live.clean), self.workspace(live.id)
        final: Dict[str, Any] = {}
        status, before, request = "failed", "", text
        try:
            await live.set_status("running", error=None)
            async with tracer.span("run", row["title"], input=text, provider=row["provider"], model=row["model"]) as span:
                if live.agent is None:
                    text = await self._prepare(live, row, ws, tracer, text)
                else:
                    if row["provider"] not in ("demo", "server"):
                        connection = self.accounts.connection(self.accounts.user(live.user_id), row["provider"], row["model"])
                        if live.agent.llm.connection != connection:
                            await live.agent.llm.close()
                            live.agent.llm = self._client(live, connection)
                    live.agent.tracer = tracer
                    live.agent.switch_mode(row["options"].get("mode", "build"))
                before = await ws.tree()
                live.steering = True
                try:
                    outcome = await live.agent.run(text)
                finally:
                    live.steering = False
                span.output = f"{outcome.status}: {outcome.summary}"
                span.attrs["outcome"] = outcome.status
                final["result"] = await self._result(live, ws, outcome, row)
                status = "completed"
        except asyncio.CancelledError:
            status = "cancelled"
        except (LLMError, SDLCError) as e:
            final["error"] = live.clean(str(e))
        except Exception as e:  # noqa: BLE001 - a crash here must still end the request for the user
            logger.exception(f"Session {live.id} failed")
            final["error"] = f"Something went wrong in the agent ({type(e).__name__}). The trace shows where."
        if live.agent:
            final["pending"] = live.clean(live.agent.inbox)
            t = live.agent.totals
            final |= {"steps": t.steps, "input_tokens": t.input, "cached_tokens": t.cached, "output_tokens": t.output}
        try:
            if ws.exists:
                if before and (after := await ws.tree()) != before:
                    _write_turns(ws, [*_read_turns(ws), {"before": before, "after": after, "request": request[:200]}])
                    await live.emit("checkpoint", turns=len(_read_turns(ws)))
                final["diff"] = live.clean(await ws.diff())
                if status != "completed" and (files := await ws.changes()):
                    final["result"] = {**(row["result"] or {}), "outcome": "stopped", "files": files, "summary": "", "caution": "",
                                       "evidence": None, "reason": final.get("error") or "Stopped", **await _pull_request(ws, row["result"] or {})}
        except WorkspaceError as e:
            logger.warning(f"Could not read the diff of session {live.id}: {e}")
        if "result" in final:
            final["result"] = live.clean(final["result"])
            await live.emit("result", **final["result"])
        await live.set_status(status, finished_at=now_ms(), **final)
        await tracer.export()

    async def _prepare(self, live: Live, row: dict, ws: Workspace, tracer: Tracer, text: str) -> str:
        """Workspace, code graph, language servers and model. Returns the opening message for the agent."""
        source, options, user = row["source"], row["options"], self.accounts.user(live.user_id)
        settings = live.settings = self.accounts.settings_for(user)
        demo = source["type"] == "demo"
        connection = None if demo else self.accounts.connection(user, row["provider"], row["model"])
        live.secrets = [s for s in (settings.openai_api_key, settings.anthropic_api_key, settings.github_token,
                                    settings.jira_api_token, settings.clickup_token, *(m["token"] for m in settings.mcp_servers)) if s]
        repo = parse_repo(source["url"]) if source["type"] == "git" else None
        llm = DemoClient() if demo else self._client(live, connection)
        if not ws.exists:
            if ws.dir.exists():
                ws.remove()
            if row["result"] and row["steps"]:
                await live.emit("notice", level="warning", text="The earlier workspace has expired, so this starts from a fresh copy.")
            async with tracer.span("index", "workspace", input=repo["slug"] if repo else source.get("path") or source.get("name") or source["type"]):
                await live.emit("setup", text=f"Cloning {repo['slug']}" if repo else
                                f"Working in {source['path']}" if source.get("in_place") else "Preparing the workspace")
                upload = uploads.find(live.user_id, source["id"]) if source["type"] == "upload" else None
                await ws.create(source, token_for(settings, repo["host"]) if repo else "", upload,
                                self.folder / "insights" / source["id"] / "repo" if source["type"] == "copy" else None)
                if upload:
                    upload.unlink(missing_ok=True)
        live.graph = LiveGraph(ws.repo, ws.files_now, self.cache)
        async with tracer.span("index", "code graph") as span:
            stats, _ = await asyncio.gather(asyncio.to_thread(live.graph.stats), asyncio.sleep(0) if demo else llm.learn_context())
            span.attrs.update({k: v for k, v in stats.items() if k != "languages"})
        await live.emit("setup", text=f"Mapped {stats['files']} files and {stats['symbols']} symbols", stats=stats)
        if settings.mcp_servers and not demo:
            live.connectors = await asyncio.to_thread(Connectors, settings.mcp_servers)
            for name, state in live.connectors.status.items():
                if isinstance(state, str):
                    await live.emit("notice", level="warning", text=f"The connector {name} is not available: {state}")
        home = scratch_home(ws.dir)
        live.lsp = LSPManager(ws.repo, home, sandbox_mode(settings))

        async def on_plan(steps):
            await live.emit("plan", steps=steps)

        hidden = _dotenv_secrets(ws.repo)
        mode = options.get("mode", "build")
        tools = Toolbox(ws, live.graph, live.lsp, home, mode, settings, live.approve, on_plan, max(4_000, min(24_000, int(llm.context * 0.35))),
                        lambda t: redact(without(t, hidden)), live.connectors)
        live.agent = Agent(llm, tools, tracer, live.emit, Limits(settings.max_session_steps, settings.max_run_tokens), mode)
        live.agent.inbox.extend(row.get("pending", []))
        live.agent.totals = Totals(row["steps"], row["input_tokens"], row["cached_tokens"], row["output_tokens"])
        parts = []
        if row["steps"]:  # continuing after a restart: the conversation is gone but the work is not
            files = ", ".join(c["path"] for c in await ws.changes()) or "none"
            parts.append(f"Earlier request in this workspace: {row['task']}\nIts outcome: {(row['result'] or {}).get('summary') or 'interrupted'}\n"
                         f"Files already changed: {files}")
        overview = await asyncio.to_thread(live.graph.overview, min(5000, int(llm.context * 0.2)))
        files = await ws.files()
        parts.append(f"<repository_map>\n{overview}\n</repository_map>\n{len(files)} files in total.")
        parts.append(_conventions(ws.repo, files, min(12_000, int(llm.context * 0.3))))
        if "run_command" not in tools.by_name and mode != "plan":
            parts.append("Commands cannot be run in this environment, so check your work by reading it.")
        return f"Task:\n{text}\n\n" + tools.hide("\n\n".join(filter(None, parts)))

    async def _result(self, live: Live, ws: Workspace, outcome: Outcome, row: dict) -> dict:
        before = row["result"] or {}
        return {"outcome": outcome.status, "summary": outcome.summary, "reason": outcome.reason, "evidence": outcome.evidence,
                "caution": outcome.caution, "files": await ws.changes(), **await _pull_request(ws, before),
                "checks": [{"command": c["command"], "exit": c["exit"]} for c in live.agent.tools.checks][-10:]}


async def _pull_request(ws: Workspace, result: dict) -> dict:
    """The pull request of this session, and whether the code has moved on since the last push."""
    if not result.get("pull_request"):
        return {}
    return {**{k: result.get(k) for k in ("pull_request", "branch", "pushed")}, "unpushed": bool(result.get("branch")) and await ws.tree() != result.get("pushed")}


def _read_turns(ws: Workspace) -> List[dict]:
    path = ws.dir / "turns.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def _write_turns(ws: Workspace, turns: List[dict]) -> None:
    (ws.dir / "turns.json").write_text(json.dumps(turns[-50:]), "utf-8")


def _conventions(repo: Path, files: List[str], limit: int) -> str:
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


def _dotenv_secrets(repo: Path) -> List[str]:
    """Values a command could print from the project's .env files. The files themselves are never opened by a tool."""
    out = set()
    for path in repo.glob(".env*"):
        if path.is_file() and is_secret(path.name):
            for key, value in re.findall(r"^\s*(?:export\s+)?(\w+)\s*=\s*(.+?)\s*$", path.read_text("utf-8", "replace"), re.M):
                value = value.strip("'\"")
                if len(value) >= 8 and re.search(r"KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|_URL|DSN", key, re.I) and not re.fullmatch(r"https?://[^@]*", value):
                    out.add(value)
    return sorted(out, key=len, reverse=True)
