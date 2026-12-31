"""Signing in with an account people have elsewhere: Claude or Google, by OpenID Connect.

This only says who somebody is. It never lets this app use their plan or bill them, and neither company offers that here.
Every step their documents ask for is checked: state, issuer, PKCE, signature, audience, expiry and nonce.
"""

import asyncio
import base64
import hashlib
import json
import secrets
from typing import Dict, NamedTuple, Tuple
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.api.account import _home, open_session
from app.api.auth import accounts
from app.config import Settings
from app.errors import NotFoundError, SDLCError, UpstreamError

router = APIRouter()
COOKIE = "sdlc_signin"
KEPT = ("who", "state", "nonce", "verifier")


class Issuer(NamedTuple):
    name: str
    issuer: str
    authorize: str
    token: str
    keys: str
    algorithm: str
    plain: bool  # the token request is a form, not JSON


ISSUERS: Dict[str, Issuer] = {
    # https://platform.claude.com/docs/en/manage-claude/oauth-apps/sign-in-with-claude-flow
    "claude": Issuer("Claude", "https://identity.anthropic.com/users", "https://auth.claude.com/oauth/authorize", "https://auth.claude.com/v1/oauth/token", "https://identity.anthropic.com/users/jwks.json", "ES256", False),
    # https://developers.google.com/identity/openid-connect/openid-connect
    "google": Issuer("Google", "https://accounts.google.com", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", "https://www.googleapis.com/oauth2/v3/certs", "RS256", True),
}  # fmt: skip
_keys: Dict[str, jwt.PyJWKClient] = {}


def client_of(settings: Settings, who: str) -> Tuple[str, str]:
    return getattr(settings, f"{who}_client_id", ""), getattr(settings, f"{who}_client_secret", "")


def offered(settings: Settings) -> Dict[str, bool]:
    return {who: all(client_of(settings, who)) for who in ISSUERS}


def _cookie(request: Request) -> str:
    """`__Host-` is a promise browsers enforce: no neighbouring subdomain can plant this cookie, and with it a sign-in of its own."""
    return f"__Host-{COOKIE}" if accounts(request).settings.cookie_secure else COOKIE


def _kept(request: Request) -> Dict[str, str]:
    """What `start` left in this browser. Anything that does not look exactly like it is nothing."""
    try:
        kept = json.loads(base64.urlsafe_b64decode(request.cookies.get(_cookie(request), "")))
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) and all(isinstance(kept.get(k), str) and kept[k] for k in KEPT) else {}


def _back(request: Request, who: str) -> str:
    """The address the browser returns to. The other side only accepts the one that was registered there."""
    scheme = "https" if accounts(request).settings.cookie_secure else request.url.scheme
    return f"{scheme}://{request.url.netloc}/api/v1/auth/with/{who}/callback"


def _known(request: Request, who: str) -> Tuple[Issuer, str, str]:
    settings = accounts(request).settings
    if who not in ISSUERS or not offered(settings)[who]:
        raise NotFoundError("This way of signing in is not set up here.")
    return (ISSUERS[who], *client_of(settings, who))


@router.get("/auth/with/{who}")
def start(who: str, request: Request):
    there, client_id, _ = _known(request, who)
    kept = {"who": who, "state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32), "verifier": secrets.token_urlsafe(64)}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(kept["verifier"].encode()).digest()).rstrip(b"=").decode()
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": _back(request, who), "scope": "openid email", "state": kept["state"], "nonce": kept["nonce"], "code_challenge": challenge, "code_challenge_method": "S256"}
    response = RedirectResponse(f"{there.authorize}?{urlencode(query)}", 303)
    # Tied to this browser: a link that somebody else began and forwarded does not sign anyone in.
    response.set_cookie(_cookie(request), base64.urlsafe_b64encode(json.dumps(kept).encode()).decode(), max_age=600, httponly=True, samesite="lax", secure=accounts(request).settings.cookie_secure, path="/")
    return response


@router.get("/auth/with/{who}/callback")
async def finish(who: str, request: Request, code: str = "", state: str = "", iss: str = "", error: str = ""):
    there, client_id, secret = _known(request, who)
    store = accounts(request)
    kept = _kept(request)
    right = kept.get("who") == who and secrets.compare_digest(state.encode(), kept["state"].encode())
    if not right or (iss or who == "claude") and iss != there.issuer or error or not code:
        return _done(request, _home(f"Signing in with {there.name} was not finished. Try again, or use another way."))
    try:
        told = await _exchange(there, {"grant_type": "authorization_code", "code": code, "code_verifier": kept["verifier"], "redirect_uri": _back(request, who), "client_id": client_id, "client_secret": secret})
        claims = await asyncio.to_thread(check, there, told, client_id, kept["nonce"])
        first = store.owner_id() is None
        user = await asyncio.to_thread(store.sign_in_with, f"{who}:{claims['sub']}", claims["email"] if claims.get("email_verified") is True else "", there.name)
        if user["is_owner"] and first:
            request.app.state.runs.store.adopt(user["id"])
    except SDLCError as e:
        return _done(request, _home(str(e)))
    response = _home()
    open_session(request, response, user)
    return _done(request, response)


def _done(request: Request, response: RedirectResponse) -> RedirectResponse:
    response.delete_cookie(_cookie(request), path="/", secure=accounts(request).settings.cookie_secure, httponly=True, samesite="lax")
    return response


async def _exchange(there: Issuer, body: dict) -> str:
    try:
        async with httpx.AsyncClient(timeout=20, headers={"Accept": "application/json"}) as http:
            reply = await http.post(there.token, **({"data": body} if there.plain else {"json": body}))
            token = reply.json().get("id_token") if reply.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as e:
        raise UpstreamError(f"{there.name} could not be reached: {type(e).__name__}") from None
    if not isinstance(token, str):
        raise UpstreamError(f"{there.name} did not accept the sign-in. Try again.")
    return token


def signing_key(there: Issuer, token: str):
    client = _keys.setdefault(there.keys, jwt.PyJWKClient(there.keys, timeout=20))
    return client.get_signing_key_from_jwt(token).key


def check(there: Issuer, token: str, client_id: str, nonce: str) -> dict:
    """What the token says about the person, after its signature and every claim held."""
    try:
        claims = jwt.decode(token, signing_key(there, token), algorithms=[there.algorithm], audience=client_id, issuer=there.issuer, leeway=60, options={"require": ["exp", "iat", "sub", "aud", "iss"]})
    except jwt.PyJWKClientConnectionError:
        raise UpstreamError(f"{there.name} could not be reached. Try again.") from None
    except jwt.PyJWTError:
        raise UpstreamError(f"The answer from {there.name} could not be verified. Try again.") from None
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise UpstreamError(f"The answer from {there.name} belongs to another sign-in. Try again.")
    return claims
