"""Accounts and the keys that belong to them."""

import re
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

import httpx

from app import credentials as creds
from app.config import get_settings
from app.db import credentials, engine, new_id, now_ms, users
from app.llm.catalog import PROVIDERS, check_endpoint, public_catalog
from app.llm.client import LLMClient, LLMError
from app.services.jira_service import auth_for
from app.security import (COOKIE, SESSION_DAYS, RateLimiter, create_session, current_user, dummy_hash, encrypt, end_session,
                          hash_password, verify_password)

router = APIRouter()
_by_ip = RateLimiter(20, 300)
_by_email = RateLimiter(8, 300)


class Login(BaseModel):
    email: str = Field(max_length=320, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")
    password: SecretStr = Field(max_length=200)


def _start_session(response: Response, user_id: str) -> None:
    response.set_cookie(COOKIE, create_session(user_id), max_age=SESSION_DAYS * 86_400, httponly=True, samesite="lax",
                        secure=get_settings().is_production, path="/")


def _throttle(request: Request, email: str) -> None:
    _by_ip.check(request.client.host if request.client else "?")
    _by_email.check(email)


@router.post("/auth/signup", status_code=201)
def signup(body: Login, request: Request, response: Response):
    if not get_settings().signup_enabled:
        raise HTTPException(status_code=403, detail="Sign up is closed on this server")
    email, password = body.email.strip().lower(), body.password.get_secret_value()
    _throttle(request, email)
    if len(password) < 10:
        raise HTTPException(status_code=422, detail="Use a password of at least 10 characters")
    user_id = new_id()
    try:
        with engine().begin() as c:
            c.execute(insert(users).values(id=user_id, email=email, password_hash=hash_password(password), created_at=now_ms()))
    except IntegrityError:
        raise HTTPException(status_code=409, detail="That email already has an account. Sign in instead.")
    _start_session(response, user_id)
    return {"id": user_id, "email": email}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    email = body.email.strip().lower()
    _throttle(request, email)
    with engine().connect() as c:
        row = c.execute(select(users).where(users.c.email == email)).first()
    ok = verify_password(body.password.get_secret_value(), row.password_hash if row else dummy_hash())
    if not (row and ok):
        raise HTTPException(status_code=401, detail="Email or password is wrong")
    _start_session(response, row.id)
    return {"id": row.id, "email": row.email}


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response):
    if token := request.cookies.get(COOKIE):
        end_session(token)
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me")
def me(user: Dict[str, str] = Depends(current_user)):
    return user


# ---- keys -------------------------------------------------------------------

class NewKey(BaseModel):
    kind: Literal["llm", "github", "jira"] = "llm"
    provider: str = Field(default="", max_length=32)
    secret: SecretStr = Field(default=SecretStr(""), max_length=4000)
    label: str = Field(default="", max_length=120)
    base_url: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    context: Optional[int] = Field(default=None, ge=4_000, le=10_000_000, description="Context window, if the provider does not report it")
    email: str = Field(default="", max_length=320, description="Jira account email")


class KeyChange(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=200)
    context: Optional[int] = Field(default=None, ge=4_000, le=10_000_000)


@router.get("/providers")
def providers():
    s = get_settings()
    hide = set() if s.private_llm_endpoints_ok else {"ollama"}
    return {"providers": [p for p in public_catalog() if p["id"] not in hide]}


def _own(user_id: str, key_id: str) -> dict:
    row = next((r for r in creds.rows(user_id) if r["id"] == key_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="No such key")
    return row


@router.get("/keys")
def list_keys(user: Dict[str, str] = Depends(current_user)):
    saved = [creds.public(r) for r in creds.rows(user["id"]) if r["kind"] != "llm"]
    llm = [creds.public(r) for r in creds.llm_credentials(user["id"])]
    for k in llm:
        k["meta"] = {x: y for x, y in k["meta"].items() if x != "contexts"}
    return {"keys": llm + saved}


@router.post("/keys", status_code=201)
async def add_key(body: NewKey, user: Dict[str, str] = Depends(current_user)):
    """Check a key against its provider, then store it encrypted."""
    secret = body.secret.get_secret_value().strip()
    meta: Dict[str, Any] = {}
    base_url, models = "", []
    if body.kind == "llm":
        p = PROVIDERS.get(body.provider)
        if not p:
            raise HTTPException(status_code=422, detail="Choose a provider")
        if p.key_required and not secret:
            raise HTTPException(status_code=422, detail=f"Paste your {p.name} key")
        try:
            base_url = check_endpoint(body.base_url or p.base_url) if p.custom_url else ""
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        models = await _models(LLMClient(p.id, secret, base_url=base_url), tolerate_missing=p.id == "custom")
        ids = {m.id for m in models}
        model = body.model.strip()
        if model and ids and model not in ids and p.id in ("ollama",):
            raise HTTPException(status_code=422, detail=f"{model} is not installed. Run: ollama pull {model}")
        meta = {"model": model, "context": body.context, "contexts": {m.id: m.context for m in models if m.context}}
        provider, label = p.id, body.label.strip() or p.name
    elif body.kind == "github":
        if not secret:
            raise HTTPException(status_code=422, detail="Paste a GitHub token")
        login = await _probe("https://api.github.com/user", "GitHub", auth_for("", secret))
        provider, label = "github", body.label.strip() or f"GitHub ({login.get('login', 'connected')})"
    else:
        try:
            base_url = check_endpoint(body.base_url)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if not secret or ("atlassian.net" in base_url and not body.email):
            raise HTTPException(status_code=422, detail="Jira needs an API token, and your account email on atlassian.net")
        await _probe(f"{base_url}/rest/api/2/myself", "Jira", auth_for(body.email, secret))
        provider, label, meta = "jira", body.label.strip() or "Jira", {"email": body.email}
    row = {"id": new_id(), "user_id": user["id"], "kind": body.kind, "provider": provider, "label": label, "base_url": base_url,
           "secret_enc": encrypt(secret), "hint": f"...{secret[-4:]}" if len(secret) >= 12 else "", "meta": meta, "created_at": now_ms()}
    with engine().begin() as c:
        if body.kind != "llm":  # one GitHub and one Jira connection each
            c.execute(delete(credentials).where(credentials.c.user_id == user["id"], credentials.c.kind == body.kind))
        c.execute(insert(credentials).values(**row))
    return {**creds.public(row), "models": [m.__dict__ for m in models]}


async def _models(client: LLMClient, tolerate_missing: bool = False):
    try:
        return sorted(await client.list_models(), key=lambda m: m.id)
    except LLMError as e:
        if tolerate_missing and e.kind in ("not_found", "bad_request"):
            return []  # some gateways have no model list; the user types the model name
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        await client.close()


async def _probe(url: str, name: str, sign_in: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, **sign_in) as c:
            r = await c.get(url, headers={"User-Agent": "ai-sdlc-agent"})
    except httpx.HTTPError:
        raise HTTPException(status_code=422, detail=f"Could not reach {name}")
    if r.status_code in (401, 403):
        raise HTTPException(status_code=422, detail=f"{name} rejected that token")
    if r.status_code != 200:
        raise HTTPException(status_code=422, detail=f"{name} answered with status {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name} did not answer as expected. Check the URL.")


@router.get("/keys/{key_id}/models")
async def key_models(key_id: str, user: Dict[str, str] = Depends(current_user)):
    """Models this key can use, straight from the provider."""
    row = creds.find_llm(user["id"], key_id)
    models = await _models(creds.open_llm(user["id"], key_id, "-"), tolerate_missing=row["provider"] == "custom")
    contexts = {m.id: m.context for m in models if m.context}
    if contexts and key_id != creds.SERVER_KEY:
        with engine().begin() as c:
            c.execute(update(credentials).where(credentials.c.id == key_id).values(meta={**row["meta"], "contexts": contexts}))
    return {"models": [m.__dict__ for m in models]}


@router.patch("/keys/{key_id}")
def change_key(key_id: str, body: KeyChange, user: Dict[str, str] = Depends(current_user)):
    row = _own(user["id"], key_id)
    meta = {**row["meta"], **body.model_dump(include={"model", "context"}, exclude_unset=True)}
    label = re.sub(r"\s+", " ", body.label or "").strip() or row["label"]
    with engine().begin() as c:
        c.execute(update(credentials).where(credentials.c.id == key_id).values(meta=meta, label=label))
    return creds.public({**row, "meta": meta, "label": label})


@router.delete("/keys/{key_id}", status_code=204)
def remove_key(key_id: str, user: Dict[str, str] = Depends(current_user)):
    _own(user["id"], key_id)
    with engine().begin() as c:
        c.execute(delete(credentials).where(credentials.c.id == key_id))
