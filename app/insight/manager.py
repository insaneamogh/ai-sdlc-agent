"""Owns the analyses people start: fetches the code, runs the worker, keeps the results, and adds what a model has to say."""

import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional

from app.accounts import Accounts
from app.coding import uploads
from app.coding.workspace import Workspace, WorkspaceError, parse_repo, token_for
from app.config import PROJECT_ROOT, Settings
from app.errors import ConflictError, NotFoundError, RateLimitedError, SDLCError
from app.hardware import meshes
from app.insight import ask, history, versions
from app.insight.index import Index
from app.bridge.helper import AgentClient
from app.llm.client import LLMClient
from app.services.repo_context import Inside
from app.utils.logger import logger

LIMIT_SECONDS = 420
CHANGES = {"change", "diff", "session", "example", "edits", "snippet", "system_change"}  # these have a before and an after; for a snippet, nothing was before
KEEP = 30  # analyses per person; older ones make room
KEEP_CODE_DAYS = 30
# Endings for code that is pasted without a name.
ENDINGS = {
    "python": "py", "javascript": "js", "typescript": "ts", "tsx": "tsx", "jsx": "jsx", "go": "go", "rust": "rs", "java": "java", "kotlin": "kt", "c": "c", "cpp": "cpp", "csharp": "cs", "r": "R",
    "ruby": "rb", "php": "php", "swift": "swift", "scala": "scala", "shell": "sh", "lua": "lua", "html": "html", "css": "css", "sql": "sql", "yaml": "yaml", "docker": "Dockerfile", "arduino": "ino", "robot": "urdf",
}  # fmt: skip


class InsightManager:
    def __init__(self, settings: Settings, accounts: Accounts):
        self.settings, self.accounts = settings, accounts
        self.folder = Path(settings.data_dir).expanduser().resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.folder / "insights.db", check_same_thread=False)
        os.chmod(self.folder / "insights.db", 0o600)
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("CREATE TABLE IF NOT EXISTS insights (id TEXT PRIMARY KEY, user_id TEXT, created_at INTEGER, record TEXT)")
        self._tasks: Dict[str, asyncio.Task] = {}
        self._turns = asyncio.Semaphore(2)  # each worker uses a whole processor core
        self._open: "OrderedDict[str, Index]" = OrderedDict()
        self._results: "OrderedDict[str, dict]" = OrderedDict()

    # ---- records --------------------------------------------------------------

    def _rows(self, query: str, *values) -> list:
        with self._lock, self._db:
            return self._db.execute(query, values).fetchall()

    def _save(self, record: dict) -> None:
        self._rows("INSERT OR REPLACE INTO insights VALUES (?, ?, ?, ?)", record["id"], record["user_id"], record["created_at"], json.dumps(record))

    def _update(self, insight_id: str, **values) -> None:
        rows = self._rows("SELECT record FROM insights WHERE id = ?", insight_id)
        if rows:
            self._save({**json.loads(rows[0][0]), **values})

    def get(self, insight_id: str, user: dict) -> dict:
        rows = self._rows("SELECT record FROM insights WHERE id = ? AND user_id = ?", insight_id, user["id"])
        if not rows:
            raise NotFoundError("No such analysis")
        return json.loads(rows[0][0])

    def recent(self, user: dict, limit: int = 30) -> List[dict]:
        return [json.loads(r) for (r,) in self._rows("SELECT record FROM insights WHERE user_id = ? ORDER BY created_at DESC LIMIT ?", user["id"], limit)]

    def place(self, insight_id: str) -> Path:
        return self.folder / "insights" / insight_id

    def workspace(self, insight_id: str) -> Workspace:
        return Workspace(self.place(insight_id))

    def recover(self) -> None:
        for (raw,) in self._rows("SELECT record FROM insights"):
            record = json.loads(raw)
            if record["status"] == "working":
                self._save({**record, "status": "failed", "error": "The app stopped while this was running. Start it again."})
            elif record.get("telling"):
                self._save({**record, "telling": False, "untold": "The app stopped while your model was writing."})
        self.clear_old()

    def clear_old(self) -> None:
        base, limit = self.folder / "insights", time.time() - KEEP_CODE_DAYS * 86_400
        folders = list(base.iterdir()) if base.is_dir() else []
        known = {i for (i,) in self._rows("SELECT id FROM insights")}
        for d in folders:
            if d.name not in self._tasks and (d.name not in known or d.stat().st_mtime < limit):
                shutil.rmtree(d, ignore_errors=True)
                self._rows("DELETE FROM insights WHERE id = ?", d.name)

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        with self._lock:
            self._db.close()

    async def forget(self, record: dict) -> None:
        task = self._tasks.get(record["id"])
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._open.pop(record["id"], None)
        self._results.pop(record["id"], None)
        self._rows("DELETE FROM insights WHERE id = ?", record["id"])
        await asyncio.to_thread(shutil.rmtree, self.place(record["id"]), True)

    # ---- one analysis -----------------------------------------------------------

    async def start(self, user: dict, source: dict, name: str, level: str = "new", session: Optional[Workspace] = None) -> dict:
        busy = [r for r in self.recent(user) if r["id"] in self._tasks]
        if len(busy) >= self.settings.max_active_runs:
            raise RateLimitedError(f"You already have {len(busy)} analyses running. Wait for one to finish.")
        record = {"id": uuid.uuid4().hex, "user_id": user["id"], "created_at": int(time.time() * 1000), "source": {k: v for k, v in source.items() if k != "code"},
                  "name": name, "is_change": source["type"] in CHANGES, "level": level, "status": "working", "step": "Waiting for a free place", "error": None, "totals": None, "found": None}  # fmt: skip
        self._save(record)
        task = asyncio.create_task(self._work(record, source, user, session))
        self._tasks[record["id"]] = task
        task.add_done_callback(lambda _: self._tasks.pop(record["id"], None))
        for old in self.recent(user, 500)[KEEP:]:
            await self.forget(old)
        return record

    async def _work(self, record: dict, source: dict, user: dict, session: Optional[Workspace]) -> None:
        insight_id, folder = record["id"], self.place(record["id"])
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            async with self._turns:
                await self._analyse(insight_id, folder, source, user, session)
            await self.tell(insight_id, user, record["level"])
        except asyncio.CancelledError:
            self._update(insight_id, status="failed", error="Stopped")
        except SDLCError as e:
            self._update(insight_id, status="failed", error=str(e))
        except Exception as e:  # noqa: BLE001 - the page must learn that it ended
            logger.exception(f"Analysis {insight_id} failed")
            self._update(insight_id, status="failed", error=f"Something went wrong here ({type(e).__name__}).")

    async def _analyse(self, insight_id: str, folder: Path, source: dict, user: dict, session: Optional[Workspace]) -> None:
        ws, settings = Workspace(folder), self.accounts.settings_for(user)
        past, told, before, found = None, None, None, {}
        if source["type"] in CHANGES:
            self._update(insight_id, step="Fetching the code before and after")
            found = await (versions.prepare_system(source, folder, settings, lambda text: self._update(insight_id, step=text)) if source["type"] == "system_change" else versions.prepare(source, folder, settings, session))
            before = {"root": str(folder / "before"), "paths": await asyncio.to_thread(_walk, folder / "before")}
            paths = await asyncio.to_thread(_walk, ws.repo)
            if found["title"] and source["type"] in ("change", "example", "edits") and " · " not in self._name(insight_id):
                self._update(insight_id, name=found["title"])
        else:
            await self._fetch(insight_id, folder, source, user, ws, settings)
            if source["type"] in ("git", "local"):
                self._update(insight_id, step="Reading the history")
                token = token_for(settings, parse_repo(source["url"])["host"]) if source["type"] == "git" else ""
                told = await history.collect(folder / "history", source, token)
                if told and told.get("past"):
                    old = Workspace(folder / "history" / "past")
                    past = {"root": str(old.repo), "paths": await asyncio.to_thread(_walk, old.repo)}
            paths = await ws.files()
        if not paths and not (before and before["paths"]):
            raise SDLCError("There are no files to look at in there")
        job = {"root": str(ws.repo), "paths": paths, "cache": None, "past": past, "history": told, "before": before, "out": str(folder)}
        await self._run_worker(insight_id, folder, job)
        await asyncio.to_thread(_only_changed, folder / "before", ws.repo)  # the trace shows both versions side by side
        for name in ("history",):
            await asyncio.to_thread(shutil.rmtree, folder / name, True)
        result = self.result(insight_id)
        shown = [f for f in result["findings"] if not before or f.get("new")]
        counts = {s: sum(f["severity"] == s for f in shown) for s in ("high", "medium", "low")}
        self._update(insight_id, status="done", step="", totals=result["totals"], found=counts, kind=result["kind"], made_with=found.get("with", ""))

    def _name(self, insight_id: str) -> str:
        return json.loads(self._rows("SELECT record FROM insights WHERE id = ?", insight_id)[0][0])["name"]

    async def _fetch(self, insight_id: str, folder: Path, source: dict, user: dict, ws: Workspace, settings: Settings) -> None:
        repo = parse_repo(source["url"]) if source["type"] == "git" else None
        self._update(insight_id, step=f"Fetching {repo['slug']}" if repo else "Preparing the code")
        if source["type"] == "system":
            await versions.prepare_system(source, folder, settings, lambda text: self._update(insight_id, step=text))
            await ws.create_around()
        elif source["type"] in ("demo", "robot_example"):
            await asyncio.to_thread(shutil.copytree, PROJECT_ROOT / "data" / ("tour_project" if source["type"] == "demo" else "robot_project"), ws.repo)
            await ws.create_around()
        else:
            upload = uploads.find(user["id"], source["id"]) if source["type"] == "upload" else None
            await ws.create(source, token_for(settings, repo["host"]) if repo else "", upload)

    def thinker(self, insight_id: str, user: dict, provider: Optional[str] = None, model: Optional[str] = None):
        """What answers questions about this code: the agent on the user's computer when one was chosen, else their model key. None: neither."""
        agent = "" if provider else self.accounts.agent(user)
        if agent:
            index = self.index(insight_id)
            return AgentClient(agent, lambda: {p: index.files.read(p) or "" for p in dict.fromkeys(s[0] for s in index.symbols)})
        connection = self.accounts.connection(user, provider, model)
        return None if connection.kind == "demo" else LLMClient(connection, self.accounts.settings_for(user))

    async def tell(self, insight_id: str, user: dict, level: str) -> None:
        """Let the connected model write the story. Everything else is already there, so a failure only leaves this out."""
        llm, problem = None, ""
        try:
            llm = self.thinker(insight_id, user)
            if not llm:
                return
            self._update(insight_id, telling=True, untold="")
            result = self.result(insight_id)
            result["story"] = await ask.tell(llm, result, self._name(insight_id), level, self.settings.max_context_chars)
            (self.place(insight_id) / "insight.json").write_text(json.dumps(result), "utf-8")
        except SDLCError as e:
            problem = str(e)[:400]
        except asyncio.CancelledError:
            problem = "Stopped"
            raise
        except Exception as e:  # noqa: BLE001 - what was worked out without a model stays usable
            logger.exception(f"The story of {insight_id} failed")
            problem = f"Something went wrong here ({type(e).__name__})."
        finally:
            if llm:
                await llm.close()
            self._update(insight_id, telling=False, untold=problem)

    def tell_again(self, record: dict, user: dict, level: str) -> None:
        if record["id"] in self._tasks:
            raise ConflictError("Your model is already writing")
        self._update(record["id"], level=level, telling=True, untold="")
        task = asyncio.create_task(self.tell(record["id"], user, level))
        self._tasks[record["id"]] = task
        task.add_done_callback(lambda _: self._tasks.pop(record["id"], None))

    async def _run_worker(self, insight_id: str, folder: Path, job: dict) -> None:
        path = folder / "job.json"
        path.write_text(json.dumps(job), "utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(PROJECT_ROOT), "LANG": "C.UTF-8", "HOME": str(folder), "PYTHONDONTWRITEBYTECODE": "1", "DATA_DIR": str(folder)}
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-P", "-m", "app.insight.worker", str(path), cwd=folder, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

        async def follow() -> bytes:
            errors = asyncio.create_task(process.stderr.read())
            async for line in process.stdout:
                try:
                    self._update(insight_id, step=str(json.loads(line)["step"])[:200])
                except (ValueError, KeyError, TypeError):
                    continue
            await process.wait()
            return await errors

        try:
            errors = await asyncio.wait_for(follow(), LIMIT_SECONDS)
        except asyncio.TimeoutError:
            raise SDLCError("This project takes too long to analyse. Upload the part you are interested in.") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            path.unlink(missing_ok=True)
        if process.returncode:
            logger.error(f"Analysis {insight_id} ended with {process.returncode}: {errors.decode('utf-8', 'replace')[-2000:]}")
            raise SDLCError("This project is too big to analyse here. Upload the part you are interested in." if b"MemoryError" in errors or process.returncode < 0 else "The analysis stopped with an error.")

    # ---- reading the results -------------------------------------------------------

    def result(self, insight_id: str) -> dict:
        if insight_id not in self._results:
            path = self.place(insight_id) / "insight.json"
            if not path.is_file():
                raise ConflictError("The analysis is not ready, or it has expired")
            self._results[insight_id] = json.loads(path.read_text("utf-8"))
        self._results.move_to_end(insight_id)
        while len(self._results) > 4:
            self._results.popitem(last=False)
        return self._results[insight_id]

    def index(self, insight_id: str) -> Index:
        if insight_id not in self._open:
            if not (self.place(insight_id) / "index.json").is_file():
                raise ConflictError("The analysis is not ready, or it has expired")
            self._open[insight_id] = Index(self.place(insight_id), self.workspace(insight_id).repo)
        self._open.move_to_end(insight_id)
        while len(self._open) > 4:
            self._open.popitem(last=False)
        return self._open[insight_id]

    def robot(self, insight_id: str, file: str) -> Optional[dict]:
        """One of the robot models that the analysis found, with its shapes: {file, xml, meshes, missing}."""
        device = self.result(insight_id).get("hardware") or {}
        repo = self.workspace(insight_id).repo
        if file not in {r["file"] for r in device.get("robots", ())} or not Inside(repo)(file) or not (repo / file).is_file():
            return None
        return meshes.send(repo, _walk(repo), file)

    def add_findings(self, insight_id: str, more: List[dict]) -> dict:
        """What the model found, next to what the rules found. Asking again replaces its earlier answers."""
        result = self.result(insight_id)
        kept = [f for f in result["findings"] if f["by"] == "rules"]
        for number, finding in enumerate(more, 1):
            finding["id"] = f"M{number}"
        order = ["high", "medium", "low"]
        result["findings"] = sorted(kept + more, key=lambda f: (order.index(f["severity"]), f["by"] == "rules", f["kind"] == "slop"))
        (self.place(insight_id) / "insight.json").write_text(json.dumps(result), "utf-8")
        self._update(insight_id, found={s: sum(f["severity"] == s for f in result["findings"]) for s in order})
        return result


def _only_changed(before: Path, after: Path) -> None:
    """Keeps of the old version what is different now."""
    for path in _walk(before) if before.is_dir() else ():
        old, new = before / path, after / path
        if new.is_file() and old.stat().st_size == new.stat().st_size and old.read_bytes() == new.read_bytes():
            old.unlink()


def _walk(root: Path) -> List[str]:
    return [p.relative_to(root).as_posix() for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()]


def snippet_file(name: str, language: str, code: str) -> str:
    """A safe file name for pasted code, with the ending its language needs."""
    name = re.sub(r"[^\w.-]", "_", name.strip().rsplit("/", 1)[-1]).lstrip(".-")[:80]
    if "." in name or name == "Dockerfile":
        return name
    ending = ENDINGS.get(language) or ENDINGS[guess(code)]
    return ending if ending == "Dockerfile" else f"{name or 'snippet'}.{ending}"


def guess(code: str) -> str:
    """The language of pasted code, from marks that are hard to confuse."""
    tests = [
        ("docker", r"(?m)^FROM\s+\S+[\s\S]*^(RUN|CMD|COPY|ENTRYPOINT)\b"), ("php", r"<\?php"), ("html", r"(?i)<!doctype html|<html"), ("robot", r"<robot\b[^>]*\bname="), ("arduino", r"(?s)\bvoid\s+setup\s*\(\s*(void)?\s*\)\s*\{.*\bvoid\s+loop\s*\(\s*(void)?\s*\)\s*\{"), ("go", r"(?m)^package \w+$"),
        ("rust", r"\bfn \w+\s*(<[^>]*>)?\(.*\)\s*(->|\{)|\blet mut\b"), ("java", r"\bpublic\s+(static\s+)?(final\s+)?(class|interface|void)\b"), ("csharp", r"(?m)^using System|\bnamespace \w+"),
        ("cpp", r"#include\s*<(iostream|vector|string|memory|map)>|\bstd::"), ("c", r"#include\s*[<\"]"), ("kotlin", r"\bfun \w+\(.*\).*[{=]"), ("swift", r"\bfunc \w+\(.*\)\s*(->|\{)|\bimport (UIKit|SwiftUI)"),
        ("tsx", r"(?s)(interface|type|:\s*(string|number)).*(</\w+>|/>)"), ("typescript", r"\binterface \w+\s*\{|:\s*(string|number|boolean)\b\s*[;,)=]"), ("jsx", r"return\s*\(?\s*<\w+|className="),
        ("python", r"(?m)^\s*(def \w+\(.*|class \w+.*|from [\w.]+ import .*|import \w+|elif .*|if .*):?\s*$(?<!;)(?<!\{)"), ("r", r"<-\s*function\s*\(|\blibrary\(\w+\)|%>%"),
        ("javascript", r"\b(const|let|var|function)\b|=>"), ("ruby", r"(?m)^\s*(def \w+[^:{]*$|require ')|\bend\s*$"), ("sql", r"(?i)^\s*(select|insert|create table|update)\b"),
        ("css", r"(?m)^[.#]?[\w-]+\s*\{\s*$"), ("shell", r"^#!.*sh\b|(?m:^\s*(if \[|fi$|done$))"), ("yaml", r"(?m)^[\w-]+:\s*(\S.*)?$"),
    ]  # fmt: skip
    return next((name for name, pattern in tests if re.search(pattern, code)), "python")


def display_name(source: dict) -> Optional[str]:
    if source["type"] == "git":
        return parse_repo(source["url"])["slug"]
    if source["type"] == "local":
        return Path(source["path"]).name
    if source["type"] in ("system", "system_change"):
        return " + ".join(p["folder"] for p in source["parts"])[:200]
    return {"demo": "Notes, a sample project", "robot_example": "Rover, a sample robot", "example": "Let people pin important notes", "diff": "A pasted diff", "edits": "Changes not committed yet", "change": source.get("name"), "session": source.get("name"), "snippet": source.get("file"), "upload": source.get("name")}.get(source["type"])
