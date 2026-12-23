"""Who is asking, from the session cookie."""

from fastapi import Depends, Request

from app.accounts import Accounts
from app.config import Settings

COOKIE = "sdlc_session"


def accounts(request: Request) -> Accounts:
    return request.app.state.accounts


async def current_user(request: Request) -> dict:
    return accounts(request).user_of_session(request.cookies.get(COOKIE))


async def user_settings(request: Request, user: dict = Depends(current_user)) -> Settings:
    return accounts(request).settings_for(user)
