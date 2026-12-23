"""Reads issues and opens pull requests on GitHub with the user's own token."""

import re
from typing import Optional, Tuple

import httpx

from app.services.jira_service import TicketError

API = "https://api.github.com"
_NAME = r"[A-Za-z0-9_.-]+"


def client(token: str = "") -> httpx.AsyncClient:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ai-sdlc-agent"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(base_url=API, timeout=30, headers=headers)


def parse_reference(text: str) -> Optional[Tuple[str, int]]:
    """('owner/name', number) from an issue or pull request address, or from owner/name#12."""
    text = text.strip()
    m = re.match(rf"^https://github\.com/({_NAME}/{_NAME})/(?:pull|issues)/(\d+)", text) or re.match(rf"^({_NAME}/{_NAME})#(\d+)$", text)
    return (m[1], int(m[2])) if m else None


async def read_issue(repo: str, number: int, token: str = "") -> str:
    """An issue or pull request as task text. Pull requests are issues to this API, so both work."""
    try:
        async with client(token) as gh:
            r = await gh.get(f"/repos/{repo}/issues/{number}")
    except httpx.HTTPError as e:
        raise TicketError("Could not reach GitHub") from e
    if r.status_code == 404:
        raise TicketError(f"{repo}#{number} was not found. For a private repository, add a GitHub token in Settings.")
    if r.status_code != 200:
        limited = r.headers.get("x-ratelimit-remaining") == "0"
        raise TicketError("GitHub is limiting requests. Add a GitHub token in Settings for a higher limit." if limited
                          else f"GitHub could not return {repo}#{number}")
    issue = r.json()
    return f"{repo}#{number}: {issue['title']}\n\n{issue.get('body') or ''}".strip()
