"""ClickUp client (REST v2)."""

import re
from typing import Any, List, Optional
from urllib.parse import quote

import httpx

from app.config import Settings
from app.errors import NotFoundError, SDLCError, UpstreamError
from app.services.jira_service import acceptance_criteria

CUSTOM_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+$")
DONE = {"done", "closed"}


class ClickUpService:
    def __init__(self, settings: Settings):
        if not settings.clickup_token:
            raise SDLCError("ClickUp is not connected. Add it in Settings.")
        self._client = httpx.AsyncClient(
            base_url=settings.clickup_api_url, headers={"Authorization": settings.clickup_token}, timeout=30
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    async def _get(self, url: str, what: str, **params) -> Any:
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Could not reach ClickUp: {exc}") from exc
        code = ""
        if not response.is_success:
            try:
                code = str(response.json().get("ECODE", ""))
            except ValueError:
                pass
        # ClickUp answers 401 with these codes for a task that does not exist or that the user cannot see.
        if response.status_code == 404 or code in ("ITEM_013", "ITEM_015", "OAUTH_023", "OAUTH_027"):
            raise NotFoundError(f"{what} not found in ClickUp, or this account cannot see it.")
        if response.status_code in (401, 403):
            raise UpstreamError("ClickUp refused the token. Check it in Settings.")
        if response.status_code == 429:
            raise UpstreamError("ClickUp's rate limit is reached. Try again in a minute.")
        if not response.is_success:
            raise UpstreamError(f"ClickUp returned {response.status_code} for {what}.")
        return response.json()

    async def whoami(self) -> dict:
        return (await self._get("/user", "Your account"))["user"]

    async def _teams(self) -> List[str]:
        return [str(team["id"]) for team in (await self._get("/team", "Your workspaces"))["teams"]]

    async def _task(self, task_id: str, team: Optional[str]) -> dict:
        path, params = f"/task/{quote(task_id, safe='')}", {"include_markdown_description": "true"}
        if not CUSTOM_ID.match(task_id):
            return await self._get(path, task_id, **params)
        for candidate in [team] if team else await self._teams():
            try:
                return await self._get(path, task_id, custom_task_ids="true", team_id=candidate, **params)
            except NotFoundError:
                continue
        raise NotFoundError(f"{task_id} not found in ClickUp, or this account cannot see it.")

    async def get_ticket(self, task_id: str, team: Optional[str] = None) -> dict:
        """A task by its id or custom id. `team` is the workspace a custom id belongs to."""
        task = await self._task(task_id, team)
        description = (task.get("markdown_description") or task.get("description") or "").strip()
        fields = {f["id"]: f.get("value") for f in task.get("custom_fields", [])}
        names = {f["id"]: f["name"] for f in task.get("custom_fields", [])}
        criteria = acceptance_criteria(fields, names, description)
        for checklist in task.get("checklists", []):
            items = [f"- [{'x' if i.get('resolved') else ' '}] {i['name']}" for i in checklist.get("items", [])]
            if items:
                description += f"\n\n{checklist['name']}:\n" + "\n".join(items)
        comments = (await self._get(f"/task/{task['id']}/comment", task_id))["comments"]
        return {
            "ticket_id": task.get("custom_id") or task["id"],
            "title": task["name"],
            "description": description,
            "acceptance_criteria": criteria,
            "comments": [
                {"author": c["user"].get("username") or "", "text": c.get("comment_text") or ""}
                for c in reversed(comments)  # newest first
            ],
            "status": (task.get("status") or {}).get("status", "Unknown"),
            "url": task.get("url"),
            "source": "clickup",
        }

    async def my_tickets(self) -> List[dict]:
        user, found = await self.whoami(), []
        for team in (await self._teams())[:5]:
            query = {"assignees[]": user["id"], "order_by": "updated", "page": 0, "subtasks": "true"}
            found += (await self._get(f"/team/{team}/task", "Your tasks", **query))["tasks"]
        return [
            {
                "id": task.get("custom_id") or task["id"],
                "title": task["name"],
                "status": (task.get("status") or {}).get("status", ""),
                "input": task.get("url") or f"https://app.clickup.com/t/{task['id']}",
                "source": "clickup",
            }
            for task in found
            if (task.get("status") or {}).get("type") not in DONE
        ]
