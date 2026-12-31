"""Sign-up, sign-in, and each user's own connections to models, GitHub and Jira."""

import asyncio
import re
import secrets
from typing import List, Optional
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.api.auth import COOKIE, accounts, current_user
from app.errors import NotFoundError, SDLCError, UpstreamError
from app.llm.backends import make_backend
from app.llm.demo import DEMO_TICKET
from app.llm.mcp import PRESETS, MCPClient, summarize
from app.llm.providers import PROVIDERS, Connection, catalog
from app.net import check_url
from app.services.clickup_service import ClickUpService
from app.services import git_hosts
from app.services.github_service import GitHubService
from app.services.jira_service import JiraService
from app.services.sandbox import execution_mode

router = APIRouter()
VERIFY_TIMEOUT = 45


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1000)


class PasswordChange(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


class ProviderInput(BaseModel):
    api_key: Optional[str] = Field(None, max_length=1000, description="Leave out to keep the stored key")
    base_url: Optional[str] = Field(None, max_length=500, description="Only for the provider 'custom'")
    model: Optional[str] = Field(None, max_length=200)


class DefaultProvider(BaseModel):
    provider: str


class GitHubInput(BaseModel):
    token: str = Field(min_length=1, max_length=1000)


class HostInput(BaseModel):
    token: str = Field(min_length=1, max_length=1000)
    organisation: str = Field("", max_length=100, description="Azure DevOps only")


class JiraInput(BaseModel):
    url: str = Field(max_length=500)
    email: str = Field("", max_length=254, description="Empty for a Data Center personal access token")
    token: str = Field(min_length=1, max_length=1000)


class ClickUpInput(BaseModel):
    token: str = Field(min_length=1, max_length=1000)


class MCPInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    url: str = Field(max_length=500)
    token: Optional[str] = Field(None, max_length=4000, description="Leave out to keep the stored key")
    tools: List[str] = Field([], max_length=100, description="Names of the tools agents may use")


def hint(secret: str) -> str:
    return f"…{secret[-4:]}" if len(secret) >= 12 else "stored"


def describe(request: Request, user: dict) -> dict:
    """Everything the interface needs to know about a user. No credentials."""
    store = accounts(request)
    settings, connected = store.settings_for(user), store.credentials(user["id"])
    return {
        "email": user["email"],
        "is_owner": bool(user["is_owner"]),
        "providers": store.connections(user),
        "default_provider": store.default_provider(user),
        "agent": store.agent(user),
        "demo_ticket": DEMO_TICKET,
        "github": connected.get("github") or ({"login": "from .env"} if settings.github_token else None),
        "hosts": {name[4:]: public for name, public in connected.items() if name.startswith("git:")},
        "jira": connected.get("jira") or ({"url": settings.jira_url} if settings.jira_configured else None),
        "clickup": connected.get("clickup") or ({"user": "from .env"} if settings.clickup_token else None),
        "mcp": {name[4:]: public for name, public in connected.items() if name.startswith("mcp:")},
        "can_create_pull_requests": settings.enable_pr_creation and bool(settings.github_token),
        "test_execution": execution_mode(settings),
        "team_graph": bool(settings.spannercg_command),
    }


def open_session(request: Request, response: Response, user: dict) -> dict:
    store = accounts(request)
    response.set_cookie(
        COOKIE,
        store.open_session(user["id"]),
        max_age=store.settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=store.settings.cookie_secure,
    )
    return describe(request, user)


# Hashing a password takes a moment, so these are plain functions: FastAPI runs them in a thread.
@router.get("/auth/options")
def options(request: Request):
    from app.api import signin

    store = accounts(request)
    return {"signup": not store.settings.local_token and (store.settings.allow_signup or store.is_empty), "first_account": store.is_empty and not store.settings.local_token, "local": bool(store.settings.local_token), "github": bool(store.settings.github_client_id and store.settings.github_client_secret), **signin.offered(store.settings)}


def _home(problem: str = "") -> RedirectResponse:
    return RedirectResponse(f"/#/sign-in?problem={quote(problem)}" if problem else "/", 303)


@router.get("/auth/open")
def open_locally(token: str, request: Request):
    """The link that `sdlc web` opens in the browser. It works once."""
    store = accounts(request)
    if not store.use_local_token(token):
        return _home("That link was used already. Run `sdlc web` again for a new one, or sign in here.") if COOKIE not in request.cookies else _home()
    response = _home()
    open_session(request, response, store.local_user())
    return response


@router.get("/auth/github")
def github_start(request: Request):
    settings = accounts(request).settings
    if not (settings.github_client_id and settings.github_client_secret):
        raise NotFoundError("Signing in with GitHub is not set up here.")
    state = secrets.token_urlsafe(24)
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + urlencode({"client_id": settings.github_client_id, "scope": "read:user user:email", "state": state}), 303)
    response.set_cookie("sdlc_state", state, max_age=600, httponly=True, samesite="lax", secure=settings.cookie_secure, path="/api/v1/auth/github")
    return response


@router.get("/auth/github/callback")
async def github_done(request: Request, code: str = "", state: str = ""):
    store = accounts(request)
    if not code or not state or not secrets.compare_digest(state.encode(), request.cookies.get("sdlc_state", "").encode()):
        return _home("Signing in with GitHub was not finished. Try again.")
    try:
        who, email = await github_identity(store.settings, code)
        is_first = store.owner_id() is None
        user = await asyncio.to_thread(store.sign_in_with, f"github:{who}", email)
        if user["is_owner"] and is_first:
            request.app.state.runs.store.adopt(user["id"])
    except SDLCError as e:
        return _home(str(e))
    response = _home()
    open_session(request, response, user)
    response.delete_cookie("sdlc_state", path="/api/v1/auth/github")
    return response


async def github_identity(settings, code: str) -> tuple:
    """(id, checked email address or nothing) of the person whom GitHub sent back with `code`."""
    try:
        async with httpx.AsyncClient(timeout=20, headers={"Accept": "application/json"}) as http:
            given = (await http.post("https://github.com/login/oauth/access_token", data={"client_id": settings.github_client_id, "client_secret": settings.github_client_secret, "code": code})).json()
            token = given.get("access_token")
            if not token:
                raise UpstreamError("GitHub did not accept the sign-in. Try again.")
            auth = {"Authorization": f"Bearer {token}"}
            person = (await http.get("https://api.github.com/user", headers=auth)).raise_for_status().json()
            emails = (await http.get("https://api.github.com/user/emails", headers=auth)).raise_for_status().json()
    except (httpx.HTTPError, ValueError) as e:
        raise UpstreamError(f"GitHub could not be reached: {type(e).__name__}") from None
    checked = sorted((e for e in emails if e.get("verified")), key=lambda e: not e.get("primary"))
    return person["id"], checked[0]["email"] if checked else ""


@router.post("/auth/signup", status_code=201)
def sign_up(body: Login, request: Request, response: Response):
    user = accounts(request).sign_up(body.email, body.password)
    if user["is_owner"]:
        request.app.state.runs.store.adopt(user["id"])
    return open_session(request, response, user)


@router.post("/auth/login")
def log_in(body: Login, request: Request, response: Response):
    return open_session(request, response, accounts(request).sign_in(body.email, body.password))


@router.post("/auth/logout", status_code=204)
def log_out(request: Request, response: Response):
    if request.cookies.get(COOKIE):
        accounts(request).close_session(request.cookies[COOKIE])
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(request: Request, user: dict = Depends(current_user)):
    return describe(request, user)


@router.post("/me/password")
def change_password(body: PasswordChange, request: Request, response: Response, user: dict = Depends(current_user)):
    """Signs out every other session."""
    accounts(request).change_password(user, body.current, body.new)
    return open_session(request, response, user)


@router.get("/providers")
def list_providers():
    """The model providers that can be connected."""
    return catalog()


async def _candidate(request: Request, user: dict, provider: str, body: ProviderInput) -> Connection:
    """The connection described by `body`, with stored values where it leaves them out."""
    spec = PROVIDERS.get(provider)
    if not spec:
        raise NotFoundError(f"Unknown model provider {provider!r}")
    store = accounts(request)
    stored = provider in store.credentials(user["id"])
    secret, public = store.credential(user["id"], provider) if stored else ("", {})
    base_url = ((body.base_url or "").strip() or public.get("base_url", "")) if provider == "custom" else spec.base_url
    if not base_url:
        raise SDLCError("Enter the address of the server, for example http://localhost:11434/v1")
    if provider == "custom":
        await check_url(base_url, bool(user["is_owner"]))
        if public.get("base_url") != base_url:
            secret = ""  # never send a stored key to a new address
    key = body.api_key.strip() if body.api_key is not None else secret
    if spec.needs_key and not key:
        raise SDLCError(f"Paste your {spec.name} API key.")
    if not key.isascii() or any(c.isspace() for c in key):
        raise SDLCError("That is not a valid key: it contains spaces or unusual characters.")
    return Connection(provider, spec.kind, key, base_url, (body.model or "").strip(), bool(user["is_owner"]))


@router.post("/providers/{provider}/models")
async def list_models(provider: str, body: ProviderInput, request: Request, user: dict = Depends(current_user)):
    """Check a key by listing its models. Nothing is stored."""
    backend = make_backend(await _candidate(request, user, provider, body), VERIFY_TIMEOUT, 1000)
    try:
        models = await backend.models()
    finally:
        await backend.close()
    preferred = [m for m in PROVIDERS[provider].preferred if m in models]
    return {"models": models, "suggested": (preferred or models or [None])[0]}


@router.put("/providers/{provider}")
async def connect_provider(provider: str, body: ProviderInput, request: Request, user: dict = Depends(current_user)):
    """Store a key and model, after one very small request proves that they work."""
    connection = await _candidate(request, user, provider, body)
    if not connection.model:
        raise SDLCError("Choose a model.")
    backend = make_backend(connection, VERIFY_TIMEOUT, 1000)
    try:
        await backend.probe()
    finally:
        await backend.close()
    public = {"model": connection.model, "hint": hint(connection.api_key) if connection.api_key else "no key"}
    if provider == "custom":
        public["base_url"] = connection.base_url
    store = accounts(request)
    first = not store.connections(user)
    store.save_credential(user["id"], provider, connection.api_key, public)
    if first:
        store.set_default_provider(user, provider)
    return describe(request, user)


@router.put("/me/default-provider")
def set_default_provider(body: DefaultProvider, request: Request, user: dict = Depends(current_user)):
    accounts(request).set_default_provider(user, body.provider)
    return describe(request, user)


@router.put("/connections/github")
async def connect_github(body: GitHubInput, request: Request, user: dict = Depends(current_user)):
    store = accounts(request)
    token = body.token.strip()
    if not token.isascii():
        raise SDLCError("That is not a valid token.")
    async with GitHubService(store.settings.model_copy(update={"github_token": token})) as github:
        found = await github.identity()
    store.save_credential(user["id"], "github", token, {**found, "hint": hint(token)})
    return describe(request, user)


@router.put("/connections/git:{host}")
async def connect_host(host: str, body: HostInput, request: Request, user: dict = Depends(current_user)):
    """GitLab or Azure DevOps, with a token that can read code."""
    if host not in git_hosts.NAMES:
        raise NotFoundError("Only gitlab.com and dev.azure.com can be connected here")
    token = body.token.strip()
    if not token.isascii() or any(c.isspace() for c in token):
        raise SDLCError("That is not a valid token.")
    who = await git_hosts.whoami(host, token, body.organisation.strip())
    accounts(request).save_credential(user["id"], f"git:{host}", token, {"login": who, "hint": hint(token)})
    return describe(request, user)


@router.put("/connections/jira")
async def connect_jira(body: JiraInput, request: Request, user: dict = Depends(current_user)):
    store = accounts(request)
    url, email, token = body.url.strip().rstrip("/"), body.email.strip(), body.token.strip()
    update = {"jira_url": url, "jira_email": email, "jira_api_token": token, "is_owner": bool(user["is_owner"])}
    async with JiraService(store.settings.model_copy(update=update)) as jira:
        await jira.whoami()
    store.save_credential(user["id"], "jira", token, {"url": url, "email": email, "hint": hint(token)})
    return describe(request, user)


@router.put("/connections/clickup")
async def connect_clickup(body: ClickUpInput, request: Request, user: dict = Depends(current_user)):
    store, token = accounts(request), body.token.strip()
    if not token.isascii():
        raise SDLCError("That is not a valid token.")
    async with ClickUpService(store.settings.model_copy(update={"clickup_token": token})) as clickup:
        me = await clickup.whoami()
    store.save_credential(user["id"], "clickup", token, {"user": me.get("username") or "", "hint": hint(token)})
    return describe(request, user)


@router.get("/mcp/presets")
def mcp_presets():
    """MCP servers that help with code and need no browser sign-in."""
    return PRESETS


async def _mcp_tools(request: Request, user: dict, body: MCPInput) -> tuple:
    """(credential name, key, the server's tools), after really asking the server."""
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")
    if not slug:
        raise SDLCError("Give the connector a name with letters or digits.")
    store, name, url = accounts(request), f"mcp:{slug}", body.url.strip()
    token = (body.token or "").strip()
    if body.token is None and name in store.credentials(user["id"]):
        stored, public = store.credential(user["id"], name)
        token = stored if public["url"] == url else ""  # never send a stored key to a new address
    if not token.isascii() or any(c.isspace() for c in token):
        raise SDLCError("That is not a valid key: it contains spaces or unusual characters.")
    await check_url(url, bool(user["is_owner"]))
    client = MCPClient(body.name.strip(), url, token, bool(user["is_owner"]), VERIFY_TIMEOUT)
    try:
        return name, token, summarize(await asyncio.to_thread(client.tools))
    finally:
        await asyncio.to_thread(client.close)


@router.post("/mcp/tools")
async def list_mcp_tools(body: MCPInput, request: Request, user: dict = Depends(current_user)):
    """The tools an MCP server offers. Nothing is stored."""
    return (await _mcp_tools(request, user, body))[2]


@router.put("/mcp")
async def connect_mcp(body: MCPInput, request: Request, user: dict = Depends(current_user)):
    """Let agents use the chosen tools of an MCP server."""
    name, token, tools = await _mcp_tools(request, user, body)
    unknown = set(body.tools) - {t["name"] for t in tools}
    if unknown or not body.tools:
        raise SDLCError(f"No such tool: {', '.join(sorted(unknown))}" if unknown else "Choose at least one tool.")
    public = {
        "name": body.name.strip(),
        "url": body.url.strip(),
        "hint": hint(token) if token else "no key",
        "tools": [{**t, "enabled": t["name"] in body.tools} for t in tools],
    }
    accounts(request).save_credential(user["id"], name, token, public)
    return describe(request, user)


@router.delete("/connections/{name}")
def disconnect(name: str, request: Request, user: dict = Depends(current_user)):
    """Forget a model provider, a ticket source, GitHub or an MCP server, and delete its key."""
    accounts(request).delete_credential(user["id"], name)
    return describe(request, user)
