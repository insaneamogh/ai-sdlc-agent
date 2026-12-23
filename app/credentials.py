"""The keys a user has saved. Plain values leave this module only to call the provider they belong to."""

from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select

from app.config import get_settings
from app.db import credentials, engine
from app.llm.client import LLMClient
from app.security import decrypt

PUBLIC = ("id", "kind", "provider", "label", "base_url", "hint", "meta", "created_at")
SERVER_KEY = "server"  # stands for this server's own OPENAI_API_KEY, when the operator shares it


def rows(user_id: str, kind: Optional[str] = None) -> List[dict]:
    q = select(credentials).where(credentials.c.user_id == user_id).order_by(credentials.c.created_at)
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q.where(credentials.c.kind == kind) if kind else q).mappings()]


def public(row: dict) -> dict:
    return {k: row[k] for k in PUBLIC}


def llm_credentials(user_id: str) -> List[dict]:
    found = rows(user_id, "llm")
    s = get_settings()
    if s.allow_server_credentials and s.openai_api_key:
        found.append({"id": SERVER_KEY, "kind": "llm", "provider": "openai", "label": "Shared by this server", "base_url": "", "hint": "",
                      "meta": {"model": s.openai_model}, "created_at": 0, "secret_enc": ""})
    return found


def find_llm(user_id: str, credential_id: Optional[str]) -> dict:
    found = llm_credentials(user_id)
    row = next((r for r in found if r["id"] == credential_id), None) if credential_id else (found[0] if found else None)
    if row is None:
        raise HTTPException(status_code=409, detail="That model key was removed. Choose another one." if credential_id
                            else "Add a model key in Settings first")
    return row


def open_llm(user_id: str, credential_id: Optional[str], model: Optional[str] = None) -> LLMClient:
    row = find_llm(user_id, credential_id)
    key = get_settings().openai_api_key if row["id"] == SERVER_KEY else decrypt(row["secret_enc"])
    model = model or row["meta"].get("model")
    if not model:
        raise HTTPException(status_code=422, detail="Choose a model")
    contexts = row["meta"].get("contexts") or {}
    try:
        return LLMClient(row["provider"], key, model, row["base_url"], row["meta"].get("context") or contexts.get(model))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def github_token(user_id: str) -> str:
    saved = rows(user_id, "github")
    if saved:
        return decrypt(saved[-1]["secret_enc"])
    s = get_settings()
    return s.github_token if s.allow_server_credentials else ""


def jira_login(user_id: str) -> Optional[dict]:
    saved = rows(user_id, "jira")
    if saved:
        return {"url": saved[-1]["base_url"], "email": saved[-1]["meta"].get("email", ""), "token": decrypt(saved[-1]["secret_enc"])}
    s = get_settings()
    if s.allow_server_credentials and s.jira_url and s.jira_api_token:
        return {"url": s.jira_url, "email": s.jira_email, "token": s.jira_api_token}
    return None


def secrets_of(user_id: str) -> List[str]:
    s = get_settings()
    out = [s.openai_api_key, s.github_token, s.jira_api_token, s.app_secret_key]
    for r in rows(user_id):
        try:
            out.append(decrypt(r["secret_enc"]))
        except HTTPException:
            pass
    return [x for x in out if x]
