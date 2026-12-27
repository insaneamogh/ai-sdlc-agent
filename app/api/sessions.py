"""Coding sessions: start, follow, steer, undo, inspect and ship."""

import json
import re
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.api.auth import current_user, user_settings
from app.coding import lsp, uploads
from app.coding.demo import TASK as DEMO_TASK
from app.coding.graph import LiveGraph
from app.coding.manager import ACTIVE, SessionManager, alive_elsewhere
from app.coding.sandbox import network_policy, sandbox_mode
from app.coding.workspace import WorkspaceError, check_in_place, check_local, parse_repo
from app.config import Settings
from app.errors import ConflictError, SDLCError
from app.services.github_service import GitHubService

router = APIRouter(prefix="/sessions")
Permission = Literal["ask", "edits", "auto"]  # ask about edits and commands, about commands only, or about neither
Mode = Literal["build", "plan"]


class Source(BaseModel):
    type: Literal["git", "upload", "local", "empty", "demo"] = "git"
    url: str = Field("", max_length=500)
    ref: str = Field("", max_length=200)
    path: str = Field("", max_length=1000)
    id: str = Field("", max_length=64, description="upload only: what POST /sessions/uploads answered")
    name: str = Field("", max_length=200, description="upload only: what to call it")
    in_place: bool = Field(False, description="local only: change the folder itself instead of a copy")


class NewSession(BaseModel):
    task: str = Field("", max_length=60_000)
    source: Source
    mode: Mode = "build"
    permission: Permission = "auto"
    provider: Optional[str] = None
    model: Optional[str] = Field(None, max_length=200)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=60_000)
    mode: Optional[Mode] = Field(None, description="Switch, for example to build a plan you agree with")


class Change(BaseModel):
    permission: Optional[Permission] = None
    provider: Optional[str] = None
    model: Optional[str] = Field(None, min_length=1, max_length=200)


class Approval(BaseModel):
    allowed: bool
    always: bool = False


class PullRequest(BaseModel):
    title: str = Field("", max_length=200)


def sessions(request: Request) -> SessionManager:
    return request.app.state.sessions


def owned(session_id: str, request: Request, user: dict = Depends(current_user)) -> dict:
    return sessions(request).get(session_id, user)


def _view(session: dict) -> dict:
    options = {k: v for k, v in session["options"].items() if k != "pid"}
    return {**{k: v for k, v in session.items() if k not in ("user_id", "diff")}, "options": options, "elsewhere": alive_elsewhere(session)}


def _roots(settings: Settings) -> list:
    """Only the owner may open folders of this machine."""
    return [r.strip() for r in settings.workspace_allowed_roots.split(",") if r.strip()] if settings.is_owner else []


@router.get("/capabilities")
def capabilities(settings: Settings = Depends(user_settings)):
    """What coding sessions can do here, so the interface can explain what is missing."""
    return {"sandbox": sandbox_mode(settings), "network": network_policy(settings), "local_folders": _roots(settings), "language_servers": lsp.installed()}


@router.post("", status_code=201)
async def create(body: NewSession, request: Request, user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    source, task = body.source.model_dump(), body.task.strip()
    if source["type"] == "demo":
        source, task = {"type": "demo"}, DEMO_TASK
    elif source["type"] == "git":
        repo = parse_repo(source["url"])
        source = {k: source[k] for k in ("type", "url", "ref")}
        if repo["host"] == "github.com":
            async with GitHubService(settings) as github:
                await github.check_access(repo["slug"])
    elif source["type"] == "upload":
        if not uploads.find(user["id"], source["id"]):
            raise SDLCError("Upload the code first")
        source = {"type": "upload", "id": source["id"], "name": source["name"].strip() or "Uploaded project"}
    elif source["type"] == "local":
        if not _roots(settings):
            raise SDLCError("Local folders are turned off here. Start the server with `sdlc web`, or set WORKSPACE_ALLOWED_ROOTS.")
        folder = check_local(source["path"])
        source["path"] = str(check_in_place(folder) if source["in_place"] else folder)
    else:
        source = {"type": "empty"}
    if not task:
        raise SDLCError("Describe what you want")
    options = {"mode": body.mode, "permission": body.permission}
    session_id = await sessions(request).start(user, task, source, options, body.provider, body.model)
    return _view(sessions(request).get(session_id))


@router.post("/uploads", status_code=201)
async def upload(request: Request, user: dict = Depends(current_user)):
    """Send a project as a ZIP, as the raw body of the request. Start a session with the id this answers."""
    return await uploads.save(user["id"], request.stream())


@router.get("")
def recent(request: Request, limit: int = Query(50, ge=1, le=200), user: dict = Depends(current_user)):
    return [_view(s) for s in sessions(request).store.recent(user["id"], limit)]


@router.get("/{session_id}")
def read(session: dict = Depends(owned)):
    return _view(session)


@router.patch("/{session_id}")
async def change(body: Change, request: Request, session: dict = Depends(owned)):
    """Change how much the agent may do without asking, or hand the session to another model."""
    if body.permission:
        sessions(request).configure(session, permission=body.permission)
    if body.model or body.provider:
        await sessions(request).use_model(session, body.provider, body.model)
    return _view(sessions(request).get(session["id"]))


@router.delete("/{session_id}", status_code=204)
async def delete(request: Request, session: dict = Depends(owned)):
    await sessions(request).forget(session)


@router.get("/{session_id}/events")
async def events(request: Request, after: int = Query(0, ge=0), session: dict = Depends(owned)):
    """Server-sent events. Reconnect with `after` set to the last id, or let the browser send Last-Event-ID."""
    last = request.headers.get("last-event-id", "")
    after = max(after, int(last)) if last.isdigit() else after

    async def stream():
        async for event in sessions(request).subscribe(session, after):
            if event is None:
                yield ": ping\n\n"
                continue
            head = f"id: {event['seq']}\n" if "seq" in event else ""
            yield f"{head}data: {json.dumps(event, default=str)}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{session_id}/messages")
async def message(body: Message, request: Request, session: dict = Depends(owned)):
    return {"status": await sessions(request).message(session, body.text.strip(), body.mode)}


@router.post("/{session_id}/approvals/{approval_id}")
async def answer(approval_id: str, body: Approval, request: Request, session: dict = Depends(owned)):
    if not sessions(request).approve(session["id"], approval_id, body.allowed, body.always):
        raise ConflictError("Answer this in the terminal" if alive_elsewhere(session) else "That request is no longer waiting")
    return {"ok": True}


@router.post("/{session_id}/undo")
async def undo(request: Request, session: dict = Depends(owned)):
    """Take back the file changes of the latest request. Files changed since then are left alone and listed in `kept`."""
    return await sessions(request).undo(session)


@router.post("/{session_id}/cancel")
async def cancel(request: Request, session: dict = Depends(owned)):
    return {"cancelled": await sessions(request).cancel(session["id"])}


@router.get("/{session_id}/diff", response_class=PlainTextResponse)
def diff(session: dict = Depends(owned)):
    return session["diff"] or ""


@router.get("/{session_id}/code.zip")
async def code(request: Request, session: dict = Depends(owned)):
    """The whole project as the agent left it."""
    ws = sessions(request).workspace(session["id"])
    if session["status"] in ACTIVE:
        raise ConflictError("Wait for the session to finish")
    if not ws.exists:
        raise ConflictError("The workspace has expired. Download the patch instead.")
    path = ws.dir / f"download-{uuid.uuid4().hex}.zip"
    await ws.archive(path)
    return FileResponse(path, media_type="application/zip", filename=f"code-{session['id'][:8]}.zip", background=BackgroundTask(path.unlink, missing_ok=True))


@router.get("/{session_id}/trace")
def trace(request: Request, session: dict = Depends(owned)):
    """Every model call, tool call and check, without the bulky text."""
    return sessions(request).store.spans(session["id"])


@router.get("/{session_id}/trace/{span_id}")
def span(span_id: str, request: Request, session: dict = Depends(owned)):
    found = sessions(request).store.span(session["id"], span_id)
    if not found:
        raise ConflictError("That step is not recorded")
    return found


@router.get("/{session_id}/graph")
def graph(request: Request, symbol: str = Query("", max_length=300), session: dict = Depends(owned)):
    """The neighbourhood of a symbol, or the most used symbols when none is given."""
    ws = sessions(request).workspace(session["id"])
    if not ws.exists:
        raise ConflictError("The code map is not ready, or its workspace has expired")
    live = LiveGraph(ws.repo, ws.files_now, sessions(request).cache)
    return live.neighbourhood(symbol) if symbol else {"stats": live.stats(), "top": live.hubs()}


@router.post("/{session_id}/pull-request", status_code=201)
async def pull_request(body: PullRequest, request: Request, session: dict = Depends(owned), settings: Settings = Depends(user_settings)):
    """Push the changes to a new branch and open a draft pull request with the user's own GitHub token. Once there is
    one, push what changed since to the same branch."""
    result, ws = session["result"] or {}, sessions(request).workspace(session["id"])
    there = result.get("pull_request")
    if session["status"] in ACTIVE:
        raise ConflictError("Wait for the session to finish")
    if session["source"]["type"] != "git" or not (there or result.get("files")):
        raise ConflictError("There is nothing to open a pull request for")
    if there and not result.get("unpushed"):
        raise ConflictError("The pull request already has these changes")
    repo = parse_repo(session["source"]["url"])
    if repo["host"] != "github.com":
        raise ConflictError("Pull requests can only be opened on GitHub. Download the patch instead.")
    if not (settings.github_token and settings.enable_pr_creation):
        raise ConflictError("Connect GitHub in Settings first")
    if not ws.exists:
        raise ConflictError("The workspace has expired. Download the patch instead.")
    title = body.title.strip() or session["title"]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "change"
    branch = result["branch"] if there else f"sdlc-agent/{slug}-{session['id'][:6]}"
    checked = f"Checked with `{result['evidence']}`." if result.get("evidence") else f"Not verified: {result.get('reason') or 'no check was run'}."
    async with GitHubService(settings) as github:
        base = "" if there else session["source"].get("ref") or await github.default_branch(repo["slug"])
        try:
            await ws.push_branch(branch, title, repo, settings.github_token)
        except WorkspaceError as e:
            if "Someone else" in str(e):
                raise
            raise SDLCError("GitHub refused the push. The token needs write access to contents and pull requests.") from e
        url = there or await github.open_pull(repo["slug"], base, branch, title, f"{result.get('summary') or session['title']}\n\n{checked}")
    done = {"pull_request": url, "branch": branch, "pushed": await ws.tree(), "unpushed": False}
    sessions(request).store.update(session["id"], result={**result, **done})
    return {"url": url, "branch": branch}
