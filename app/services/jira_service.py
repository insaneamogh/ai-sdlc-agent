"""Jira client for Cloud (REST v3) and Server / Data Center (REST v2)."""

import re
from typing import Any, List, Optional
from urllib.parse import quote

import httpx

from app.config import Settings, get_settings
from app.errors import NotFoundError, SDLCError, UpstreamError
from app.net import check_url


def adf_to_text(node: Any) -> str:
    """Plain text from Atlassian Document Format; strings pass through."""
    if node is None:
        return ""
    if not isinstance(node, dict):
        return str(node)
    kind = node.get("type")
    children = [adf_to_text(child) for child in node.get("content", [])]
    if kind == "text":
        return node.get("text", "")
    if kind == "hardBreak":
        return "\n"
    if kind == "heading":
        return "#" * node.get("attrs", {}).get("level", 1) + " " + "".join(children) + "\n"
    if kind == "bulletList":
        return "".join(f"- {child.strip()}\n" for child in children)
    if kind == "orderedList":
        return "".join(f"{i}. {child.strip()}\n" for i, child in enumerate(children, 1))
    if kind == "codeBlock":
        return "```\n" + "".join(children) + "\n```\n"
    if kind in ("doc", "paragraph"):
        return "".join(children) + "\n"
    return "".join(children)


def acceptance_criteria(fields: dict, names: dict, description: str) -> Optional[str]:
    """From the field *named* like it (ids differ per site), else a description section."""
    for field_id, name in names.items():
        if "acceptance criteria" in str(name).lower() and fields.get(field_id):
            return adf_to_text(fields[field_id]).strip()
    match = re.search(
        r"^\W*acceptance criteria\W*$\n(.+?)(?=^(?:#|h\d\.)|\Z)",
        description,
        re.IGNORECASE | re.DOTALL | re.MULTILINE,
    )
    return match[1].strip() if match else None


class JiraService:
    def __init__(self, settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None):
        if not settings.jira_configured:
            raise SDLCError("Jira is not connected. Add it in Settings.")
        self._url = settings.jira_url
        self._allow_private = settings.is_owner or settings.jira_url == get_settings().jira_url
        self.is_cloud = "atlassian.net" in settings.jira_url
        headers, auth = {"Accept": "application/json"}, None
        if settings.jira_email:
            auth = (settings.jira_email, settings.jira_api_token)
        else:  # Data Center personal access token
            headers["Authorization"] = f"Bearer {settings.jira_api_token}"
        self._client = httpx.AsyncClient(
            base_url=settings.jira_url.rstrip("/"), auth=auth, headers=headers, timeout=30, transport=transport
        )

    async def __aenter__(self):
        await check_url(self._url, self._allow_private)
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    async def _get(self, url: str, what: str, **params) -> dict:
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Could not reach Jira: {exc}") from exc
        if response.status_code == 404:
            raise NotFoundError(f"{what} not found in Jira, or this account cannot see it.")
        if response.status_code in (401, 403):
            raise UpstreamError("Jira refused the credentials. Check the email address and token.")
        if not response.is_success:
            raise UpstreamError(f"Jira returned {response.status_code} for {what}.")
        try:
            return response.json()
        except ValueError as exc:
            raise UpstreamError("Jira did not return JSON. Check its address.") from exc

    async def whoami(self) -> str:
        return (await self._get("/rest/api/2/myself", "Your account")).get("displayName") or ""

    async def server_info(self) -> dict:
        # /myself needs valid credentials; /serverInfo answers anonymously.
        user = await self._get("/rest/api/2/myself", "Your account")
        info = await self._get("/rest/api/2/serverInfo", "Server info")
        return {"user": user.get("displayName"), "version": info.get("version"), "url": info.get("baseUrl")}

    async def get_ticket(self, key: str) -> dict:
        version = 3 if self.is_cloud else 2
        data = await self._get(f"/rest/api/{version}/issue/{quote(key, safe='')}", key, expand="names")
        fields = data["fields"]
        description = adf_to_text(fields.get("description")).strip()
        return {
            "ticket_id": data["key"],
            "title": fields.get("summary") or "",
            "description": description,
            "acceptance_criteria": acceptance_criteria(fields, data.get("names", {}), description),
            "comments": [
                {"author": (c.get("author") or {}).get("displayName", ""), "text": adf_to_text(c.get("body"))}
                for c in (fields.get("comment") or {}).get("comments", [])
            ],
            "status": (fields.get("status") or {}).get("name", "Unknown"),
            "url": f"{self._url.rstrip('/')}/browse/{data['key']}",
            "source": "jira",
        }

    async def my_tickets(self) -> List[dict]:
        path = "/rest/api/3/search/jql" if self.is_cloud else "/rest/api/2/search"
        jql = "assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC"
        data = await self._get(path, "Your tickets", jql=jql, fields="summary,status", maxResults=25)
        return [
            {
                "id": issue["key"],
                "title": issue["fields"].get("summary") or "",
                "status": (issue["fields"].get("status") or {}).get("name", ""),
                "input": f"{self._url.rstrip('/')}/browse/{issue['key']}",
                "source": "jira",
            }
            for issue in data["issues"]
        ]
