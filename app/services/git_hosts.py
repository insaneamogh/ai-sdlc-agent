"""Merge requests on GitLab and pull requests on Azure DevOps: which two versions of the code they compare."""

import re
from typing import Dict, Optional
from urllib.parse import quote, unquote, urlsplit

import httpx

from app.config import Settings
from app.errors import NotFoundError, SDLCError, UpstreamError

GITLAB, AZURE = "gitlab.com", "dev.azure.com"
NAMES = {GITLAB: "GitLab", AZURE: "Azure DevOps"}
_MERGE = re.compile(r"^/(?P<slug>[\w.-]+(?:/[\w.-]+)+?)/-/merge_requests/(?P<number>\d+)(?:[/?#].*)?$")
_AZURE_PULL = re.compile(r"^/(?P<org>[\w.-]+)/(?P<project>[\w .-]+)/_git/(?P<repo>[\w .-]+)/pullrequest/(?P<number>\d+)(?:[/?#].*)?$", re.I)


def parse(url: str) -> Optional[Dict[str, str]]:
    parts = urlsplit(url.strip())
    if parts.scheme != "https":
        return None
    found = _MERGE.match(parts.path) if parts.hostname == GITLAB else _AZURE_PULL.match(unquote(parts.path)) if parts.hostname == AZURE else None
    return {"host": parts.hostname, **found.groupdict()} if found else None


async def _get(client: httpx.AsyncClient, host: str, url: str, what: str) -> dict:
    try:
        answer = await client.get(url)
    except httpx.HTTPError as e:
        raise UpstreamError(f"Could not reach {NAMES[host]}: {type(e).__name__}") from None
    # Azure answers a missing sign-in with a page or a redirect to one, not with an error.
    if answer.status_code in (203, 302, 401, 403):
        raise SDLCError(f"{NAMES[host]} did not accept the token for {what}. Connect {NAMES[host]} in Settings with a token that can read code.")
    if answer.status_code == 404:
        raise NotFoundError(f"{what} was not found on {NAMES[host]}. If it is private, connect {NAMES[host]} in Settings.")
    if not answer.is_success:
        raise UpstreamError(f"{NAMES[host]} returned {answer.status_code} for {what}")
    try:
        return answer.json()
    except ValueError:
        raise UpstreamError(f"{NAMES[host]} sent something unreadable for {what}") from None


def _client(host: str, token: str, transport: Optional[httpx.AsyncBaseTransport] = None) -> httpx.AsyncClient:
    signed = {"headers": {"PRIVATE-TOKEN": token}} if token and host == GITLAB else {"auth": ("", token)} if token else {}
    return httpx.AsyncClient(timeout=30, follow_redirects=False, transport=transport, **signed)


async def describe(place: Dict[str, str], settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict:
    """{title, url, before, after} of a merge request or pull request."""
    host, number = place["host"], place["number"]
    async with _client(host, settings.git_tokens.get(host, ""), transport) as client:
        if host == GITLAB:
            found = await _get(client, host, f"https://{GITLAB}/api/v4/projects/{quote(place['slug'], safe='')}/merge_requests/{number}", f"Merge request {number}")
            refs = found.get("diff_refs") or {}
            if not refs.get("head_sha"):
                raise SDLCError("GitLab is still preparing this merge request. Try again in a moment.")
            return {"title": found["title"], "url": f"https://{GITLAB}/{place['slug']}", "name": f"{found['title']} · {place['slug']}!{number}", "before": refs["base_sha"], "after": refs["head_sha"]}
        base = f"https://{AZURE}/{quote(place['org'])}/{quote(place['project'])}"
        api = f"{base}/_apis/git/repositories/{quote(place['repo'])}"
        found = await _get(client, host, f"{api}/pullrequests/{number}?api-version=7.1", f"Pull request {number}")
        try:
            after, target = found["lastMergeSourceCommit"]["commitId"], found["lastMergeTargetCommit"]["commitId"]
        except (KeyError, TypeError):
            raise SDLCError("Azure DevOps does not say yet which commits this pull request compares. Try again in a moment.") from None
        try:  # where the branch began, so that later work on the target does not look like part of the change
            shared = await _get(client, host, f"{api}/commits/{after}/mergebases?otherCommitId={target}&api-version=7.1", "The common commit")
            before = shared["value"][0]["commitId"]
        except (NotFoundError, UpstreamError, KeyError, IndexError, TypeError):
            before = target
        return {"title": found["title"], "url": f"{base}/_git/{quote(place['repo'])}", "name": f"{found['title']} · {place['repo']} {number}", "before": before, "after": after}


async def whoami(host: str, token: str, organisation: str = "", transport: Optional[httpx.AsyncBaseTransport] = None) -> str:
    """Checks a token by asking whose it is."""
    async with _client(host, token, transport) as client:
        if host == GITLAB:
            return (await _get(client, host, f"https://{GITLAB}/api/v4/user", "your account")).get("username") or "connected"
        if not re.fullmatch(r"[\w.-]+", organisation):
            raise SDLCError("Enter the name of your organisation, as in dev.azure.com/NAME.")
        await _get(client, host, f"https://{AZURE}/{organisation}/_apis/projects?$top=1&api-version=7.1", f"the organisation {organisation}")
        return organisation
