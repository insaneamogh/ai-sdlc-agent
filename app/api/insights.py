"""Understanding a codebase: start an analysis, read its map, ask about parts of it, and take the documents along."""

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.auth import current_user, user_settings
from app.api.sessions import _roots, _view
from app.coding import uploads
from app.coding.workspace import check_local, parse_repo
from app.config import Settings
from app.errors import ConflictError, NotFoundError, SDLCError
from app.insight import ask, documents
from app.insight.manager import InsightManager, display_name, snippet_file
from app.llm.client import LLMClient
from app.services.github_service import GitHubService

router = APIRouter(prefix="/insights")
Level = Literal["new", "experienced"]


class Source(BaseModel):
    type: Literal["git", "upload", "local", "snippet", "demo"] = "git"
    url: str = Field("", max_length=500)
    ref: str = Field("", max_length=200)
    path: str = Field("", max_length=1000)
    id: str = Field("", max_length=64, description="upload only: what POST /sessions/uploads answered")
    name: str = Field("", max_length=200, description="upload and snippet only: what to call it")
    code: str = Field("", max_length=200_000, description="snippet only")
    language: str = Field("", max_length=20, description="snippet only; found out when left empty")


class NewInsight(BaseModel):
    source: Source


class Model(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = Field(None, max_length=200)


class Explain(Model):
    target: str = Field("", max_length=1000, description="a file, a symbol, or `file::symbol`")
    question: str = Field("", max_length=4000)
    level: Level = "new"


class Choice(Model):
    ids: Optional[List[str]] = Field(None, max_length=2000, description="findings to include; all when left out")
    permission: Literal["ask", "edits", "auto"] = "auto"


def insights(request: Request) -> InsightManager:
    return request.app.state.insights


def owned(insight_id: str, request: Request, user: dict = Depends(current_user)) -> dict:
    return insights(request).get(insight_id, user)


def _public(record: dict) -> dict:
    return {k: v for k, v in record.items() if k != "user_id"}


@router.get("")
def recent(request: Request, user: dict = Depends(current_user)):
    return [_public(r) for r in insights(request).recent(user)]


@router.post("", status_code=201)
async def create(body: NewInsight, request: Request, user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """Start an analysis. No model is needed for it."""
    given = body.source
    if given.type == "git":
        repo = parse_repo(given.url)
        source = {"type": "git", "url": given.url.strip(), "ref": given.ref.strip()}
        if repo["host"] == "github.com":
            async with GitHubService(settings) as github:
                await github.check_access(repo["slug"])
    elif given.type == "upload":
        if not uploads.find(user["id"], given.id):
            raise SDLCError("Upload the code first")
        source = {"type": "upload", "id": given.id, "name": given.name.strip() or "Uploaded project"}
    elif given.type == "local":
        if not _roots(settings):
            raise SDLCError("Local folders are turned off here. Start the server with `sdlc web`, or set WORKSPACE_ALLOWED_ROOTS.")
        source = {"type": "local", "path": str(check_local(given.path))}
    elif given.type == "snippet":
        if not given.code.strip():
            raise SDLCError("Paste some code first")
        source = {"type": "snippet", "code": given.code.replace("\r\n", "\n"), "file": snippet_file(given.name, given.language, given.code)}
    else:
        source = {"type": "demo"}
    return _public(await insights(request).start(user, source, display_name(source)))


@router.get("/{insight_id}")
def read(record: dict = Depends(owned)):
    return _public(record)


@router.delete("/{insight_id}", status_code=204)
async def delete(request: Request, record: dict = Depends(owned)):
    await insights(request).forget(record)


@router.get("/{insight_id}/result")
def result(request: Request, record: dict = Depends(owned)):
    """The map, the flows, the findings and everything else the pages show."""
    return insights(request).result(record["id"])


@router.get("/{insight_id}/file")
def file(path: str = Query(max_length=1000), request: Request = None, record: dict = Depends(owned)):
    """One file: its code, what is in it, where its imports come from and who uses it."""
    found = insights(request).index(record["id"]).file(path)
    if not found:
        raise NotFoundError("There is no such file, or it is too large to show")
    return found


@router.get("/{insight_id}/search")
def search(q: str = Query(max_length=200), request: Request = None, record: dict = Depends(owned)):
    return insights(request).index(record["id"]).search(q)


@router.get("/{insight_id}/symbol")
def symbol(target: str = Query(max_length=1000), request: Request = None, record: dict = Depends(owned)):
    """A function or class with who calls it and what it calls."""
    found = insights(request).index(record["id"]).around(target)
    if not found:
        raise NotFoundError(f"Nothing here is called {target}")
    return found


@router.get("/{insight_id}/impact")
def impact(target: str = Query(max_length=1000), request: Request = None, record: dict = Depends(owned)):
    """What may break when a file or a symbol changes."""
    found = insights(request).index(record["id"]).impact(target)
    if not found:
        raise NotFoundError(f"Nothing here is called {target}")
    return found


@router.get("/{insight_id}/context", response_class=PlainTextResponse)
def context(q: str = Query(min_length=1, max_length=2000), request: Request = None, record: dict = Depends(owned)):
    """The code that matters for a question, in one answer, for a model or a person."""
    return insights(request).index(record["id"]).context(q)


@router.get("/{insight_id}/documents/{name}.md", response_class=PlainTextResponse)
def document(name: str, request: Request, record: dict = Depends(owned)):
    if name not in documents.DOCUMENTS:
        raise NotFoundError(f"There is no document {name}")
    text = documents.DOCUMENTS[name](record["name"], insights(request).result(record["id"]))
    return PlainTextResponse(text, headers={"Content-Disposition": f'inline; filename="{documents.FILENAMES[name]}"'})


def _fixes(manager: InsightManager, record: dict, ids: Optional[List[str]]) -> str:
    data = manager.result(record["id"])
    chosen = [f for f in data["findings"] if ids is None or f["id"] in set(ids)]
    if ids is not None and not chosen:
        raise SDLCError("Choose at least one finding")
    return documents.fixes(record["name"], data, chosen)


@router.post("/{insight_id}/fixes.md", response_class=PlainTextResponse)
def fixes(body: Choice, request: Request, record: dict = Depends(owned)):
    """The chosen findings as work for Claude Code or another agent, with exact lines."""
    return _fixes(insights(request), record, body.ids)


def _client(request: Request, user: dict, body: Model, settings: Settings) -> LLMClient:
    connection = request.app.state.accounts.connection(user, body.provider, body.model)
    if connection.kind == "demo":
        raise ConflictError("Connect a model in Settings first. Everything else on this page works without one.")
    return LLMClient(connection, settings)


@router.post("/{insight_id}/explain")
async def explain(body: Explain, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """Let the connected model explain a file or symbol, or answer a question about the code."""
    manager = insights(request)
    index, data = manager.index(record["id"]), manager.result(record["id"])
    llm = _client(request, user, body, settings)
    try:
        if body.question.strip():
            text = await ask.answer(llm, index, data, body.question.strip(), body.level, settings.max_context_chars)
        else:
            text = await ask.explain(llm, index, data, body.target, body.level, settings.max_context_chars)
    finally:
        await llm.close()
    if text is None:
        raise NotFoundError(f"Nothing here is called {body.target}")
    return {"text": text, "model": llm.connection.model, "tokens": llm.tokens}


@router.post("/{insight_id}/review")
async def review(body: Model, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """A second reading by the connected model. Its findings join those of the rules."""
    manager = insights(request)
    index, data = manager.index(record["id"]), manager.result(record["id"])
    llm = _client(request, user, body, settings)
    try:
        found = await ask.review(llm, index, data, settings.max_context_chars * 2)
    finally:
        await llm.close()
    data = manager.add_findings(record["id"], found["findings"])
    return {"summary": found["summary"], "files": found["files"], "findings": data["findings"], "model": llm.connection.model, "tokens": llm.tokens}


@router.post("/{insight_id}/fix", status_code=201)
async def fix(body: Choice, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user)):
    """Hand the chosen findings to a coding session of this app."""
    manager, sessions = insights(request), request.app.state.sessions
    task = _fixes(manager, record, body.ids)
    if len(task) > 60_000:
        raise SDLCError("That is too much for one session. Choose fewer findings, or do them in batches.")
    source = {k: v for k, v in record["source"].items() if k in ("type", "url", "ref")} if record["source"]["type"] == "git" else {"type": "copy", "id": record["id"], "name": record["name"]}
    session_id = await sessions.start(user, f"Fix review findings in {record['name']}\n\n{task}", source, {"mode": "build", "permission": body.permission}, body.provider, body.model)
    return _view(sessions.get(session_id))
