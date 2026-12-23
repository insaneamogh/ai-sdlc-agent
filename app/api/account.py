"""Sign-up, sign-in, and each user's own connections to models, GitHub and Jira."""

from typing import Optional

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.api.auth import COOKIE, accounts, current_user
from app.errors import NotFoundError, SDLCError
from app.llm.backends import make_backend
from app.llm.demo import DEMO_TICKET
from app.llm.providers import PROVIDERS, Connection, catalog
from app.net import check_url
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


class JiraInput(BaseModel):
    url: str = Field(max_length=500)
    email: str = Field("", max_length=254, description="Empty for a Data Center personal access token")
    token: str = Field(min_length=1, max_length=1000)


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
        "demo_ticket": DEMO_TICKET,
        "github": connected.get("github") or ({"login": "from .env"} if settings.github_token else None),
        "jira": connected.get("jira") or ({"url": settings.jira_url} if settings.jira_configured else None),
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
    store = accounts(request)
    return {"signup": store.settings.allow_signup or store.is_empty, "first_account": store.is_empty}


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
        login = await github.whoami()
    store.save_credential(user["id"], "github", token, {"login": login, "hint": hint(token)})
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


@router.delete("/connections/{name}")
def disconnect(name: str, request: Request, user: dict = Depends(current_user)):
    """Forget a model provider, GitHub or Jira, and delete its key."""
    accounts(request).delete_credential(user["id"], name)
    return describe(request, user)
