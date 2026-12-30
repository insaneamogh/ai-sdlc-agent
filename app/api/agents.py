"""The coding agents installed on this computer: connect them to a project, see what they did, and let one think for this app.

Only for the owner, and only when the app runs on their own computer (`sdlc web`).
"""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.auth import accounts, current_user, user_settings
from app.api.sessions import _roots
from app.bridge import clients, memory, review
from app.bridge.helper import THINKERS
from app.bridge.repo import NotHere, uncommitted
from app.cli import program
from app.coding.workspace import check_local
from app.config import Settings
from app.errors import ConflictError, SDLCError

router = APIRouter(prefix="/my-agents")
Agent = Literal["claude", "codex", "antigravity", "grok", "cursor", "kiro", "vscode"]


class Folder(BaseModel):
    folder: str = Field(max_length=1000)


class Connection(Folder):
    agent: Agent


class Thinker(BaseModel):
    agent: Literal["", "claude", "codex", "antigravity"] = Field("", description="empty: use the connected model key again")


def local(settings: Settings = Depends(user_settings)) -> Settings:
    if not (settings.local_agents and settings.is_owner):
        raise ConflictError("Your own agents are on your own computer. Run `sdlc web` there to use them.")
    return settings


def _project(folder: str) -> Path:
    try:
        root = clients.root_of(check_local(folder))
    except NotHere:
        raise SDLCError("That folder is not a git repository. Run `git init` in it first.") from None
    return check_local(str(root))  # the repository may start above the folder that may be opened


@router.get("")
def overview(user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """What this computer has. `here` is false on a server, where the page explains how to run the app at home."""
    here = settings.local_agents and settings.is_owner
    found = clients.installed() if here else []
    return {"here": here, "folders": _roots(settings) if here else [], "agents": [{"id": c.id, "name": c.name, "program": c.program, "plan": c.plan, "installed": c.id in found, "thinks": c.id in THINKERS} for c in clients.CLIENTS.values()]}


@router.post("/project")
def project(body: Folder, _: Settings = Depends(local)):
    root = _project(body.folder)
    return {
        "folder": str(root), "agents": {a: clients.state(root, a) for a in clients.CLIENTS}, "sessions": memory.sessions(root)[:12],
        "review": review.latest(root) or None, "uncommitted": uncommitted(root)[:50], "facts": memory.facts(root)[:60], "by_hand": clients.by_hand(program(), root),
    }  # fmt: skip


@router.post("/connect")
def connect(body: Connection, _: Settings = Depends(local)):
    return _try(lambda root: clients.connect(root, body.agent, program()), body)


@router.post("/disconnect")
def disconnect(body: Connection, _: Settings = Depends(local)):
    return _try(lambda root: clients.disconnect(root, body.agent), body)


def _try(work, body: Connection) -> dict:
    try:
        return work(_project(body.folder))
    except NotHere as e:
        raise SDLCError(str(e)) from None


@router.post("/forget", status_code=204)
def forget(body: Folder, _: Settings = Depends(local)):
    """Delete the notes of a project."""
    memory.clear(_project(body.folder))


class Fact(Folder):
    text: str = Field("", max_length=1200)
    about: str = Field("", max_length=1000)
    forget: str = Field("", max_length=20, description="id of a fact to delete, instead of a new one")


@router.post("/facts")
def facts(body: Fact, _: Settings = Depends(local)):
    """Teach the agents of a project something, or take it back."""
    root = _project(body.folder)
    try:
        if body.forget:
            memory.forget(root, body.forget)
        elif body.text.strip():
            memory.remember(root, "you", body.text, body.about.strip())
    except ValueError as e:
        raise SDLCError(str(e).capitalize()) from None
    return memory.facts(root)[:60]


@router.put("/thinker")
def thinker(body: Thinker, request: Request, user: dict = Depends(current_user), _: Settings = Depends(local)):
    """Which installed agent writes explanations and reviews in this app, on the user's own plan."""
    if body.agent and body.agent not in clients.installed():
        raise SDLCError(f"{clients.CLIENTS[body.agent].name} is not installed on this computer")
    accounts(request).choose_agent(user["id"], body.agent)
    return {"agent": body.agent}
