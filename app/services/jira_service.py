"""Reads tickets from Jira Cloud (REST v3) and Server or Data Center (REST v2) with the user's own token."""

import re
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx


class TicketError(Exception):
    """The ticket could not be read. The text is for the user."""


def adf_to_text(node: Any) -> str:
    """Plain text from Atlassian Document Format; strings pass through."""
    if not isinstance(node, dict):
        return "" if node is None else str(node)
    kind, parts = node.get("type"), [adf_to_text(c) for c in node.get("content", [])]
    if kind == "text":
        return node.get("text", "")
    if kind == "hardBreak":
        return "\n"
    if kind == "heading":
        return "#" * node.get("attrs", {}).get("level", 1) + " " + "".join(parts) + "\n"
    if kind == "bulletList":
        return "".join(f"- {p.strip()}\n" for p in parts)
    if kind == "orderedList":
        return "".join(f"{i}. {p.strip()}\n" for i, p in enumerate(parts, 1))
    if kind == "codeBlock":
        return "```\n" + "".join(parts) + "\n```\n"
    return "".join(parts) + ("\n" if kind in ("doc", "paragraph") else "")


def acceptance_criteria(fields: dict, names: dict, description: str) -> str:
    """From the field *named* like it, since its id differs per site. Empty when the description already has them."""
    if re.search(r"^\W*acceptance criteria\W*$", description, re.I | re.M):
        return ""
    return next((adf_to_text(fields[f]).strip() for f, name in names.items()
                 if "acceptance criteria" in str(name).lower() and fields.get(f)), "")


def auth_for(email: str, token: str) -> Dict[str, Any]:
    """Cloud signs in with email and token; a Data Center personal access token is used on its own."""
    return {"auth": (email, token)} if email else {"headers": {"Authorization": f"Bearer {token}"}}


async def read_ticket(login: Dict[str, str], key: str, transport: Optional[httpx.AsyncBaseTransport] = None) -> str:
    """The ticket as task text."""
    base = login["url"].rstrip("/")
    version = 3 if "atlassian.net" in base else 2
    try:
        async with httpx.AsyncClient(base_url=base, timeout=30, transport=transport, **auth_for(login.get("email", ""), login["token"])) as c:
            r = await c.get(f"/rest/api/{version}/issue/{quote(key, safe='')}", params={"expand": "names"})
    except httpx.HTTPError as e:
        raise TicketError("Could not reach Jira") from e
    if r.status_code == 404:
        raise TicketError(f"{key} was not found in Jira, or your account cannot see it")
    if r.status_code in (401, 403):
        raise TicketError("Jira rejected your token. Connect it again in Settings.")
    try:
        data = r.raise_for_status().json()
    except (httpx.HTTPStatusError, ValueError) as e:
        raise TicketError(f"Jira could not return {key}. Check the address in Settings.") from e
    fields = data["fields"]
    description = adf_to_text(fields.get("description")).strip()
    criteria = acceptance_criteria(fields, data.get("names") or {}, description)
    return "\n\n".join(x for x in (f"{data['key']}: {fields.get('summary') or ''}", description,
                                   criteria and f"Acceptance criteria:\n{criteria}") if x)
