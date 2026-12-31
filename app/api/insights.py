"""Understanding a codebase: start an analysis, read its map, ask about parts of it, and take the documents along."""

import re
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
from app.insight import ask, documents, lean, tracing, versions
from app.insight.change import looks_like_diff
from app.insight.manager import InsightManager, display_name, snippet_file
from app.proof.trace import NoTrace
from app.services.github_service import GitHubService

router = APIRouter(prefix="/insights")
Level = Literal["new", "experienced"]


class Source(BaseModel):
    type: Literal["auto", "git", "change", "diff", "session", "upload", "local", "edits", "snippet", "demo", "example", "robot_example", "system"] = "auto"
    text: str = Field("", max_length=1_000_000, description="auto only: a link to a repository, pull request or commit, a diff, or code")
    url: str = Field("", max_length=500)
    urls: List[str] = Field([], max_length=5, description="system only: 2 to 5 links to repositories, pull requests or commits that belong together")
    ref: str = Field("", max_length=200)
    path: str = Field("", max_length=1000)
    id: str = Field("", max_length=64, description="upload: what POST /sessions/uploads answered. session: the coding session")
    name: str = Field("", max_length=200, description="upload and snippet only: what to call it")
    code: str = Field("", max_length=1_000_000, description="snippet and diff only")
    language: str = Field("", max_length=20, description="snippet only; found out when left empty")


class NewInsight(BaseModel):
    source: Source
    level: Level = "new"


class Told(BaseModel):
    level: Level = "new"


class Model(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = Field(None, max_length=200)


class Depth(Model):
    depth: lean.Depth = Field("balanced", description="how much the model reads of a change: lean, balanced (it may look things up) or full")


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


def recognise(given: Source) -> Source:
    """What a person put into the one box."""
    text = given.text.strip()
    if not text:
        raise SDLCError("Paste a link or some code first")
    if looks_like_diff(text):
        return Source(type="diff", code=given.text)
    links = text.split()
    if 2 <= len(links) <= 5 and all(re.fullmatch(r"(https://|git@)\S+|[\w.-]+/[\w.-]+(#\d+)?", x) for x in links):
        return Source(type="system", urls=links)
    if "\n" not in text and versions.parse_change(text):
        return Source(type="change", url=text)
    if "\n" not in text and re.fullmatch(r"(https://|git@)\S+|[\w.-]+/[\w.-]+", text):
        return Source(type="git", url=text, ref=given.ref)
    if "\n" not in text and not re.search(r"[(){}=;<>]", text):
        raise SDLCError("That is neither a link nor code. Paste a link to a repository, a pull request or a commit, or paste code.")
    return Source(type="snippet", code=given.text, name=given.name)


@router.get("")
def recent(request: Request, user: dict = Depends(current_user)):
    return [_public(r) for r in insights(request).recent(user)]


async def _system(urls: List[str], settings: Settings) -> dict:
    """Repositories that make up one system. A link to a change brings its repository in two versions."""
    if len(urls) < 2:
        raise SDLCError("A system needs at least two repositories. For one, paste its link alone.")
    parts, used = [], set()
    for url in urls:
        if versions.parse_change(url):
            part = await versions.describe({"url": url}, settings)
        else:
            repo = parse_repo(url)
            if repo["host"] == "github.com":
                async with GitHubService(settings) as github:
                    await github.check_access(repo["slug"])
            part = {"type": "git", "url": url.strip(), "ref": ""}
        name = re.sub(r"[^\w.-]", "-", parse_repo(part["url"])["slug"].split("/")[-1]).lstrip(".-") or "repository"
        while name in used:
            name += "-2"
        used.add(name)
        parts.append({**part, "folder": name})
    return {"type": "system_change" if any(p["type"] == "change" for p in parts) else "system", "parts": parts}


@router.post("", status_code=201)
async def create(body: NewInsight, request: Request, user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """Start an analysis. No model is needed for it."""
    given, session = body.source if body.source.type != "auto" else recognise(body.source), None
    if given.type == "change":
        source = await versions.describe({"url": given.url, "name": given.name.strip()}, settings)
    elif given.type == "diff":
        source = {"type": "diff", "code": given.code}
    elif given.type == "session":
        found = request.app.state.sessions.get(given.id, user)
        source, session = {"type": "session", "id": given.id, "name": found["title"]}, request.app.state.sessions.workspace(given.id)
    elif given.type == "edits":
        if not _roots(settings):
            raise SDLCError("Local folders are turned off here. Start the server with `sdlc web`.")
        source = {"type": "edits", "path": str(check_local(given.path)), "ref": given.ref.strip()}
    elif given.type in ("example", "robot_example"):
        source = {"type": given.type}
    elif given.type == "system":
        source = await _system(given.urls, settings)
    elif given.type == "git":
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
        if len(given.code) > 200_000:
            raise SDLCError("That is too much for one paste. Upload the folder instead.")
        source = {"type": "snippet", "code": given.code.replace("\r\n", "\n"), "file": snippet_file(given.name, given.language, given.code)}
    else:
        source = {"type": "demo"}
    return _public(await insights(request).start(user, source, display_name(source), body.level, session))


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


@router.post("/{insight_id}/story", status_code=202)
async def story(body: Told, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user)):
    """Let the connected model write the explanation again, for another reader or after a failure."""
    store = request.app.state.accounts
    if not store.agent(user) and store.connection(user).kind == "demo":
        raise ConflictError("Connect a model in Settings first")
    insights(request).tell_again(record, user, body.level)
    return {"telling": True}


@router.get("/{insight_id}/file")
def file(path: str = Query(max_length=1000), request: Request = None, record: dict = Depends(owned)):
    """One file: its code, what is in it, where its imports come from and who uses it."""
    found = insights(request).index(record["id"]).file(path)
    if not found:
        raise NotFoundError("There is no such file, or it is too large to show")
    return found


@router.get("/{insight_id}/robot")
def robot(file: str = Query(max_length=1000), request: Request = None, record: dict = Depends(owned)):
    """A robot model with the shape files it names, for the 3D page. Only files of the analysed project are sent."""
    manager = insights(request)
    found = manager.robot(record["id"], file)
    if not found:
        raise NotFoundError("There is no such robot model in this analysis")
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


class Follow(BaseModel):
    target: str = Field(max_length=1000, description="path::function")
    arguments: str = Field("", max_length=20_000, description="a JSON list. Left out: fitting inputs are chosen")
    case: int = Field(0, ge=0, le=20, description="which of the chosen inputs to follow")


@router.post("/{insight_id}/trace")
def follow(body: Follow, request: Request, record: dict = Depends(owned)):
    """One function on one input, step by step: values, calls into other files, errors, and what stays in memory. Nothing is run."""
    manager = insights(request)
    try:
        return tracing.follow(manager.index(record["id"]), manager.result(record["id"]), manager.place(record["id"]) / "before", body.target, body.arguments, body.case)
    except NoTrace as e:
        raise SDLCError(str(e)) from None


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
    if name not in documents.DOCUMENTS or name == "change" and not insights(request).result(record["id"])["change"]:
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


def _client(request: Request, record: dict, user: dict, body: Model):
    llm = insights(request).thinker(record["id"], user, body.provider, body.model)
    if not llm:
        raise ConflictError("Connect a model in Settings first. Everything else on this page works without one.")
    return llm


@router.post("/{insight_id}/explain")
async def explain(body: Explain, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """Let the connected model explain a file or symbol, or answer a question about the code."""
    manager = insights(request)
    index, data = manager.index(record["id"]), manager.result(record["id"])
    llm = _client(request, record, user, body)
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


@router.get("/{insight_id}/reading")
def reading(request: Request, record: dict = Depends(owned), settings: Settings = Depends(user_settings)):
    """How much a model would read to review this change, before any token is spent."""
    manager = insights(request)
    index, data = manager.index(record["id"]), manager.result(record["id"])
    return lean.estimate(index, data, settings.max_context_chars) if data["change"] and index.slices else {}


@router.post("/{insight_id}/review")
async def review(body: Depth, request: Request, record: dict = Depends(owned), user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """A second reading by the connected model. Its findings join those of the rules."""
    manager = insights(request)
    index, data = manager.index(record["id"]), manager.result(record["id"])
    llm = _client(request, record, user, body)
    try:
        if data["change"] and index.slices:
            found = await lean.review(llm, index, data, record["name"], body.depth, settings.max_context_chars * (3 if body.depth == "full" else 1))
        else:
            found = await ask.review(llm, index, data, settings.max_context_chars * 2)
    finally:
        await llm.close()
    data = manager.add_findings(record["id"], found["findings"])
    return {"summary": found["summary"], "files": found["files"], "reading": found.get("reading"), "findings": data["findings"], "model": llm.connection.model, "tokens": llm.tokens}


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
