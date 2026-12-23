"""Coding agent tasks: start, follow, steer, inspect and ship."""

import json
import re
from typing import Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update

from app import credentials as creds
from app.codegraph import spannercg
from app.codegraph.store import CodeGraph
from app.config import get_settings
from app.db import engine, runs, spans
from app.harness.runner import RunBusy, get_run, list_runs, manager, workspace_for
from app.harness.sandbox import sandbox_mode
from app.harness.workspace import WorkspaceError, check_in_place, check_local, parse_repo
from app.llm.demo import TASK as DEMO_TASK
from app.lsp.manager import installed
from app.security import current_user
from app.services import ticket_service
from app.services.github_service import client as github_client, parse_reference
from app.services.jira_service import TicketError

router = APIRouter()
User = Dict[str, str]


Permission = Literal["ask", "edits", "auto"]  # ask about edits and commands, about commands only, or about neither


class Source(BaseModel):
    type: Literal["git", "local", "empty", "demo"] = "git"
    url: str = Field(default="", max_length=500)
    ref: str = Field(default="", max_length=200)
    path: str = Field(default="", max_length=1000)
    in_place: bool = Field(default=False, description="local only: change the folder itself instead of a copy")


class NewRun(BaseModel):
    task: str = Field(default="", max_length=60_000)
    ticket_id: str = Field(default="", max_length=300, description="PROJ-123, owner/name#12, or a GitHub issue or pull request address")
    source: Source
    mode: Literal["build", "plan"] = "build"
    permission: Permission = "auto"
    requirements: bool = Field(default=False, description="Extract numbered requirements before coding")
    credential_id: Optional[str] = None
    model: Optional[str] = Field(default=None, max_length=200)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=60_000)
    mode: Optional[Literal["build", "plan"]] = Field(default=None, description="Switch, for example to build a plan you agree with")


class Change(BaseModel):
    permission: Optional[Permission] = None
    credential_id: Optional[str] = None
    model: Optional[str] = Field(default=None, min_length=1, max_length=200)


class Approval(BaseModel):
    allowed: bool
    always: bool = False


class PullRequest(BaseModel):
    title: str = Field(default="", max_length=200)
    draft: bool = True


def _own(run_id: str, user: User) -> dict:
    run = get_run(run_id)
    if not run or run["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="No such task")
    return run


def _view(run: dict) -> dict:
    return {k: v for k, v in run.items() if k not in ("user_id", "diff", "archived")}


@router.get("/capabilities")
def capabilities(user: User = Depends(current_user)):
    """What this server can do, so the interface can explain what is missing."""
    s = get_settings()
    return {"sandbox": sandbox_mode(), "network": s.network, "language_servers": installed(),
            "local_folders": [r.strip() for r in s.workspace_allowed_roots.split(",") if r.strip()], "git_hosts": [h.strip() for h in s.git_allowed_hosts.split(",") if h.strip()],
            "github": bool(creds.github_token(user["id"])), "jira": creds.jira_login(user["id"]) is not None,
            "spannercg": s.spannercg_enabled, "otlp": bool(s.otel_exporter_otlp_endpoint)}


@router.post("/runs", status_code=201)
async def create_run(body: NewRun, user: User = Depends(current_user)):
    task = body.task.strip()
    source = body.source.model_dump()
    if source["type"] != "local":
        source.pop("in_place")
    if source["type"] == "demo":
        run_id = await _start(user, DEMO_TASK, source, {"mode": "build", "permission": "auto"}, {"id": None, "provider": "demo"}, "scripted demo")
        return _view(get_run(run_id))
    if body.ticket_id.strip():
        try:
            ticket = await ticket_service.find(user["id"], body.ticket_id)
        except TicketError as e:
            raise HTTPException(status_code=422, detail=str(e))
        issue = parse_reference(body.ticket_id)
        if issue and source["type"] == "git" and not source["url"].strip():
            source["url"] = issue[0]  # an issue already says which repository it is about
        task = f"{ticket}\n\nNotes from the user:\n{task}" if task else ticket
    if not task:
        raise HTTPException(status_code=422, detail="Describe the task")
    try:
        if source["type"] == "git":
            parse_repo(source["url"])
        elif source["type"] == "local":
            source["path"] = str(check_local(source["path"]))
            if source["in_place"]:
                check_in_place(check_local(source["path"]))
    except WorkspaceError as e:
        raise HTTPException(status_code=422, detail=str(e))
    credential = creds.find_llm(user["id"], body.credential_id)
    model = body.model or credential["meta"].get("model")
    if not model:
        raise HTTPException(status_code=422, detail="Choose a model")
    run_id = await _start(user, task, source, {"mode": body.mode, "permission": body.permission, "requirements": body.requirements}, credential, model)
    return _view(get_run(run_id))


async def _start(user: User, task: str, source: dict, options: dict, credential: dict, model: str) -> str:
    try:
        return await manager.start(user["id"], task, source, options, credential, model)
    except RunBusy as e:
        raise HTTPException(status_code=429, detail=str(e))


@router.get("/runs")
def get_runs(limit: int = Query(50, ge=1, le=200), user: User = Depends(current_user)):
    return {"runs": [{k: v for k, v in r.items() if k != "user_id"} for r in list_runs(user["id"], limit)]}


@router.get("/runs/{run_id}")
def read_run(run_id: str, user: User = Depends(current_user)):
    return _view(_own(run_id, user))


@router.patch("/runs/{run_id}")
async def change_run(run_id: str, body: Change, user: User = Depends(current_user)):
    """Change how much the agent may do without asking, or hand the task to another model."""
    run = _own(run_id, user)
    if body.permission:
        run = manager.configure(run, permission=body.permission)
    if body.model:
        try:
            await manager.use_model(run, creds.find_llm(user["id"], body.credential_id or run["credential_id"]), body.model)
        except RunBusy as e:
            raise HTTPException(status_code=409, detail=str(e))
    return _view(get_run(run_id))


@router.delete("/runs/{run_id}", status_code=204)
async def delete_run(run_id: str, user: User = Depends(current_user)):
    _own(run_id, user)
    await manager.forget(run_id)
    with engine().begin() as c:
        c.execute(delete(runs).where(runs.c.id == run_id))


@router.get("/runs/{run_id}/events")
async def run_events_stream(run_id: str, request: Request, after: int = Query(0, ge=0), user: User = Depends(current_user)):
    """Server-sent events. Reconnect with `after` set to the last id, or let the browser send Last-Event-ID."""
    run = _own(run_id, user)
    last = request.headers.get("last-event-id", "")
    after = max(after, int(last)) if last.isdigit() else after

    async def stream():
        async for event in manager.subscribe(run, after):
            if event is None:
                yield ": ping\n\n"
                continue
            head = f"id: {event['seq']}\n" if "seq" in event else ""
            yield f"{head}data: {json.dumps(event, default=str)}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/runs/{run_id}/messages")
async def send_message(run_id: str, body: Message, user: User = Depends(current_user)):
    run = _own(run_id, user)
    try:
        return {"status": await manager.message(run, body.text.strip(), body.mode)}
    except RunBusy as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/runs/{run_id}/approvals/{approval_id}")
async def answer_approval(run_id: str, approval_id: str, body: Approval, user: User = Depends(current_user)):
    _own(run_id, user)
    if not manager.approve(run_id, approval_id, body.allowed, body.always):
        raise HTTPException(status_code=409, detail="That request is no longer waiting")
    return {"ok": True}


@router.post("/runs/{run_id}/undo")
async def undo_run(run_id: str, user: User = Depends(current_user)):
    """Take back the file changes of the latest request. Files changed since then are left alone and listed in `kept`."""
    run = _own(run_id, user)
    try:
        return await manager.undo(run)
    except RunBusy as e:
        raise HTTPException(status_code=409, detail=str(e))
    except WorkspaceError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, user: User = Depends(current_user)):
    _own(run_id, user)
    return {"cancelled": await manager.cancel(run_id)}


@router.get("/runs/{run_id}/diff", response_class=PlainTextResponse)
async def read_diff(run_id: str, user: User = Depends(current_user)):
    return _own(run_id, user)["diff"] or ""


@router.get("/runs/{run_id}/trace")
def read_trace(run_id: str, user: User = Depends(current_user)):
    """Every model call, tool call and check, without the bulky text."""
    _own(run_id, user)
    cols = [c for c in spans.c if c.name not in ("input", "output", "run_id")]
    with engine().connect() as c:
        rows = c.execute(select(*cols).where(spans.c.run_id == run_id).order_by(spans.c.start_ms, spans.c.id)).mappings().all()
    return {"trace_id": run_id, "spans": [dict(r) for r in rows]}


@router.get("/runs/{run_id}/trace/{span_id}")
def read_span(run_id: str, span_id: str, user: User = Depends(current_user)):
    _own(run_id, user)
    with engine().connect() as c:
        row = c.execute(select(spans).where(spans.c.run_id == run_id, spans.c.id == span_id)).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such span")
    return dict(row)


def _open_graph(run_id: str) -> CodeGraph:
    ws = workspace_for(run_id)
    if not (ws.dir / "graph.db").exists():
        raise HTTPException(status_code=409, detail="The code graph is not ready, or its workspace has expired")
    return CodeGraph(ws.repo, ws.dir / "graph.db", ws.files_now)


@router.get("/runs/{run_id}/graph")
def read_graph(run_id: str, symbol: str = Query("", max_length=200), user: User = Depends(current_user)):
    """The neighbourhood of a symbol, or the most connected symbols when none is given."""
    run = _own(run_id, user)
    graph = _open_graph(run_id)
    try:
        if symbol:
            return graph.neighbourhood(symbol)
        slug = parse_repo(run["source"]["url"])["slug"] if run["source"].get("type") == "git" else None
        return {"stats": graph.stats(), "languages": graph.languages(), "top": graph.hubs(), "shared": spannercg.available_for(slug)}
    finally:
        graph.close()


@router.post("/runs/{run_id}/pull-request", status_code=201)
async def open_pull_request(run_id: str, body: PullRequest, user: User = Depends(current_user)):
    """Push the changes to a new branch and open a pull request with the user's own GitHub token."""
    run = _own(run_id, user)
    result = run["result"] or {}
    if run["status"] in ("running", "queued", "waiting"):
        raise HTTPException(status_code=409, detail="Wait for the task to finish")
    if run["source"].get("type") != "git" or not result.get("files"):
        raise HTTPException(status_code=409, detail="There is nothing to open a pull request for")
    if result.get("pull_request"):
        raise HTTPException(status_code=409, detail="This task already has a pull request")
    repo, token, ws = parse_repo(run["source"]["url"]), creds.github_token(user["id"]), workspace_for(run_id)
    if repo["host"] != "github.com":
        raise HTTPException(status_code=409, detail="Pull requests can only be opened on GitHub. Download the patch instead.")
    if not token:
        raise HTTPException(status_code=409, detail="Add a GitHub token in Settings first")
    if not ws.exists:
        raise HTTPException(status_code=409, detail="The workspace has expired. Download the patch instead.")
    title = body.title.strip() or run["title"]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "change"
    branch = f"sdlc-agent/{slug}-{run_id[:6]}"
    checked = f"Checked with `{result['evidence']}`." if result.get("evidence") else f"Not verified: {result.get('reason') or 'no check was run'}."
    async with github_client(token) as gh:
        info = await gh.get(f"/repos/{repo['slug']}")
        if info.status_code != 200:
            raise HTTPException(status_code=422, detail="Your GitHub token cannot see this repository")
        base = run["source"].get("ref") or info.json()["default_branch"]
        try:
            await ws.push_branch(branch, title, repo, token)
        except WorkspaceError:
            raise HTTPException(status_code=422, detail="GitHub refused the push. The token needs write access to contents and pull requests.")
        made = await gh.post(f"/repos/{repo['slug']}/pulls", json={
            "title": title, "head": branch, "base": base, "draft": body.draft, "body": f"{result.get('summary') or run['title']}\n\n{checked}"})
    if made.status_code != 201:
        raise HTTPException(status_code=422, detail=f"The branch {branch} was pushed, but GitHub did not open the pull request")
    url = made.json()["html_url"]
    with engine().begin() as c:
        c.execute(update(runs).where(runs.c.id == run_id).values(result={**result, "pull_request": url}))
    return {"url": url, "branch": branch}
