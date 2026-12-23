"""Understands what a person pasted: a ticket, a pull request, or a task in their own words."""

import asyncio
import json
import re
from dataclasses import dataclass
from typing import List, Optional

from app.config import PROJECT_ROOT, Settings
from app.errors import NotFoundError, SDLCError
from app.services.clickup_service import ClickUpService
from app.services.github_service import NAME, GitHubService, parse_reference
from app.services.jira_service import JiraService

KEY = r"[A-Za-z][A-Za-z0-9_]+-\d+"
MAX_COMMENTS, MAX_COMMENT_CHARS = 10, 2_000
_PATTERNS = [
    ("github", re.compile(rf"https?://[^/\s]+/({NAME}/{NAME})/(?:pull|issues)/(\d+)[^\s]*")),
    ("github", re.compile(rf"(?<![\w/])({NAME}/{NAME})#(\d+)\b")),
    ("clickup", re.compile(r"https?://app\.clickup\.com/(?:(\d+)/)?t/(?:(\d+)/)?([\w-]+)[^\s]*")),
    ("clickup", re.compile(r"\b()()CU-([a-z0-9]{5,})\b")),
    ("jira", re.compile(rf"https?://[^/\s]+/(?:jira/)?browse/({KEY})[^\s]*")),
    ("jira", re.compile(rf"https?://[^\s]+[?&]selectedIssue=({KEY})[^\s]*")),
]
_REPO = re.compile(rf"https?://github\.com/({NAME}/{NAME}?)(?:\.git)?(?=[/\s).,]|$)")


@dataclass
class Reference:
    source: str  # github, clickup, jira or key (Jira, ClickUp or a sample)
    id: str
    team: Optional[str] = None  # the ClickUp workspace
    note: str = ""  # what the person wrote around the link


def find_reference(text: str) -> Optional[Reference]:
    text = text.strip()
    if re.fullmatch(KEY, text):
        return Reference("key", text)
    if re.fullmatch(r"(?=.*\d)(?=.*[a-z])[a-z0-9]{7,12}", text):
        return Reference("clickup", text)
    for source, pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            note = " ".join((text[: match.start()] + text[match.end() :]).split()).strip(" :,-")
            if source == "github":
                return Reference(source, f"{match[1]}#{match[2]}", note=note)
            if source == "clickup":
                return Reference(source, match[3], match[1] or match[2] or None, note)
            return Reference(source, match[1], note=note)
    return None


def find_repo(text: str) -> Optional[str]:
    match = _REPO.search(text)
    return match[1].removesuffix(".git") if match else None


def sample_tickets() -> List[dict]:
    data = json.loads((PROJECT_ROOT / "data" / "sample_tickets.json").read_text("utf-8"))
    keys = ("ticket_id", "title", "description", "acceptance_criteria", "status")
    return [{**{k: t.get(k) for k in keys}, "source": "sample"} for t in data["tickets"]]


def _with_comments(ticket: dict) -> dict:
    """Decisions are often made in the comments, so they belong to the ticket."""
    comments = [c for c in ticket.pop("comments", []) if c["text"].strip()][-MAX_COMMENTS:]
    if comments:
        lines = [f"{c['author']}: {c['text'].strip()[:MAX_COMMENT_CHARS]}" for c in comments]
        ticket["description"] = f"{ticket['description']}\n\nComments, oldest first:\n" + "\n\n".join(lines)
    return ticket


async def find_ticket(ticket_id: str, settings: Settings) -> dict:
    """The ticket behind an id or link. Never invents one."""
    reference = find_reference(ticket_id) or Reference("key", ticket_id.strip())
    if reference.source == "github":
        async with GitHubService(settings) as github:
            return _with_comments(await github.get_ticket(*parse_reference(reference.id)))
    if reference.source == "clickup":
        async with ClickUpService(settings) as clickup:
            return _with_comments(await clickup.get_ticket(reference.id, reference.team))
    if reference.source == "jira" and not settings.jira_configured:
        raise SDLCError("Connect Jira in Settings to use its tickets.")
    missing: Optional[NotFoundError] = None
    if settings.jira_configured:
        try:
            async with JiraService(settings) as jira:
                return _with_comments(await jira.get_ticket(reference.id))
        except NotFoundError as exc:
            if reference.source == "jira" or not settings.clickup_token:
                raise
            missing = exc
    if settings.clickup_token:  # custom ids look like Jira keys
        try:
            async with ClickUpService(settings) as clickup:
                return _with_comments(await clickup.get_ticket(reference.id))
        except NotFoundError as exc:
            missing = exc
    if not settings.jira_configured:
        for ticket in sample_tickets():
            if ticket["ticket_id"].lower() == reference.id.lower():
                return ticket
    if missing:
        raise missing
    raise NotFoundError(
        f"Ticket {ticket_id!r} not found: neither Jira nor ClickUp is connected and it is not a bundled sample. "
        "Connect them in Settings, or describe the task in your own words."
    )


async def resolve(text: str, settings: Settings) -> dict:
    """What `text` refers to: {kind, ticket, pull_request, repo}."""
    reference = find_reference(text)
    if reference and reference.source == "github":
        repo, number = parse_reference(reference.id)
        async with GitHubService(settings) as github:
            pull = await github.find_pull(repo, number)
        if pull:
            description = f"{reference.note}\n\n{pull['description']}".strip()
            ticket = manual_ticket(f"PR-{number}", pull["title"], description, None)
            return {
                "kind": "pull_request",
                "ticket": {**ticket, "url": pull["url"]},
                "pull_request": pull,
                "repo": repo,
            }
    if reference:
        ticket = await find_ticket(text if not reference.note else _bare(reference), settings)
        if reference.note:
            ticket["description"] = f"{reference.note}\n\n{ticket['description']}"
        repo = parse_reference(reference.id)[0] if reference.source == "github" else find_repo(ticket["description"])
        return {"kind": "ticket", "ticket": ticket, "pull_request": None, "repo": repo}
    title, _, rest = text.strip().partition("\n")
    if len(title) > 120:
        title, rest = title[:117].rsplit(" ", 1)[0] + "…", text.strip()
    ticket = manual_ticket(None, title, rest.strip() or title, None)
    return {"kind": "text", "ticket": ticket, "pull_request": None, "repo": find_repo(text)}


def _bare(reference: Reference) -> str:
    """The link again, without the words around it."""
    if reference.source == "clickup":
        team = f"{reference.team}/" if reference.team else ""
        return f"https://app.clickup.com/t/{team}{reference.id}"
    return f"https://jira/browse/{reference.id}" if reference.source == "jira" else reference.id


async def linked_ticket(text: str, repo: str, settings: Settings) -> Optional[dict]:
    """The ticket a pull request says it is for, if it can be read."""
    issue = re.search(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)", text, re.I)
    candidates = [f"{repo}#{issue[1]}"] if issue else []
    reference = find_reference(text)
    if reference and reference.source != "key":
        candidates.append(_bare(reference))
    if settings.jira_configured or settings.clickup_token:
        candidates += re.findall(r"\b[A-Z][A-Z0-9_]+-\d+\b", text)[:2]
    for candidate in dict.fromkeys(candidates):
        try:
            return await find_ticket(candidate, settings)
        except SDLCError:
            continue
    return None


async def open_work(settings: Settings) -> dict:
    """Tickets assigned to the user and pull requests waiting for them, from everything they connected."""

    async def load(service) -> List[dict]:
        async with service(settings) as client:
            return await client.my_tickets()

    sources = {
        "github": GitHubService if settings.github_token else None,
        "jira": JiraService if settings.jira_configured else None,
        "clickup": ClickUpService if settings.clickup_token else None,
    }
    active = {name: service for name, service in sources.items() if service}
    results = await asyncio.gather(*(load(service) for service in active.values()), return_exceptions=True)
    items, errors = [], []
    for name, result in zip(active, results):
        if isinstance(result, BaseException):
            errors.append(str(result) if isinstance(result, SDLCError) else f"{name} could not be read.")
        else:
            items += result[:25]
    return {"items": items, "errors": errors}


def manual_ticket(ticket_id: Optional[str], title: str, description: str, criteria: Optional[str]) -> dict:
    return {
        "ticket_id": ticket_id or "MANUAL",
        "title": title,
        "description": description,
        "acceptance_criteria": criteria,
        "status": "Manual",
        "source": "manual",
    }
