"""Finds the ticket a run is about. Never invents one."""

import json
from typing import List, Optional

from app.config import PROJECT_ROOT, Settings
from app.errors import NotFoundError
from app.services.github_service import GitHubService, parse_reference
from app.services.jira_service import JiraService


def sample_tickets() -> List[dict]:
    data = json.loads((PROJECT_ROOT / "data" / "sample_tickets.json").read_text("utf-8"))
    keys = ("ticket_id", "title", "description", "acceptance_criteria", "status")
    return [{**{k: t.get(k) for k in keys}, "source": "sample"} for t in data["tickets"]]


async def find_ticket(ticket_id: str, settings: Settings) -> dict:
    """GitHub issue reference, then Jira, then the bundled samples when Jira is not set up."""
    reference = parse_reference(ticket_id)
    if reference:
        async with GitHubService(settings) as github:
            issue = await github.get_issue(*reference)
        return {
            "ticket_id": f"{reference[0]}#{reference[1]}",
            "title": issue["title"],
            "description": issue.get("body") or "",
            "acceptance_criteria": None,
            "status": issue["state"],
            "source": "github",
        }
    if settings.jira_configured:
        async with JiraService(settings) as jira:
            return await jira.get_ticket(ticket_id)
    for ticket in sample_tickets():
        if ticket["ticket_id"].lower() == ticket_id.strip().lower():
            return ticket
    raise NotFoundError(
        f"Ticket {ticket_id!r} not found: Jira is not configured and it is not a bundled sample. "
        "Type the ticket in, or use a GitHub issue such as owner/repo#12."
    )


def manual_ticket(ticket_id: Optional[str], title: str, description: str, criteria: Optional[str]) -> dict:
    return {
        "ticket_id": ticket_id or "MANUAL",
        "title": title,
        "description": description,
        "acceptance_criteria": criteria,
        "status": "Manual",
        "source": "manual",
    }
