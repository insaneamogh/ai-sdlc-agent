"""Turns a ticket reference into task text. Never invents one."""

from app import credentials as creds
from app.services import github_service as github
from app.services.jira_service import TicketError, read_ticket


async def find(user_id: str, reference: str) -> str:
    issue = github.parse_reference(reference)
    if issue:
        return await github.read_issue(*issue, creds.github_token(user_id))
    login = creds.jira_login(user_id)
    if not login:
        raise TicketError("Connect Jira in Settings to use a ticket ID, or give a GitHub issue such as owner/name#12")
    return await read_ticket(login, reference.strip().upper())
