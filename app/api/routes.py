"""HTTP API."""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.config import get_settings
from app.errors import ConflictError, SDLCError
from app.llm.demo import DEMO_TICKET
from app.orchestration.graph import mermaid
from app.orchestration.runner import FINAL_EVENTS, RunManager
from app.schemas.pipeline import ActionType
from app.services.github_service import GitHubService, parse_reference, parse_repo
from app.services.jira_service import JiraService
from app.services.ticket_service import find_ticket, manual_ticket, sample_tickets

router = APIRouter()


class AnalyzeRequest(BaseModel):
    """A ticket by id, or typed in as title and description, or taken from a pull request."""

    ticket_id: Optional[str] = Field(None, max_length=300, examples=["PROJ-125", "owner/repo#12"])
    title: Optional[str] = Field(None, max_length=500)
    description: Optional[str] = Field(None, max_length=100_000)
    acceptance_criteria: Optional[str] = Field(None, max_length=50_000)
    action: ActionType = ActionType.FULL_PIPELINE
    github_repo: Optional[str] = Field(None, max_length=300, examples=["owner/repo"])
    github_pr: Optional[str] = Field(None, max_length=300, examples=["https://github.com/owner/repo/pull/42"])
    model: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def _has_a_source(self):
        for name, value in self:
            if isinstance(value, str) and not isinstance(value, ActionType):
                setattr(self, name, value.strip() or None)
        if not (self.ticket_id or self.title or self.github_pr):
            raise ValueError("Provide ticket_id, title or github_pr")
        return self


class TicketInput(BaseModel):
    title: str = Field(min_length=1)
    description: str
    acceptance_criteria: Optional[str] = None


class ManualAnalyzeRequest(BaseModel):
    ticket: TicketInput
    action: ActionType = ActionType.ANALYZE_REQUIREMENTS
    github_repo: Optional[str] = None
    model: Optional[str] = None


class GitHubFileRequest(BaseModel):
    repo: str
    path: str


class ResumeRequest(BaseModel):
    thread_id: str


def manager(request: Request) -> RunManager:
    return request.app.state.runs


async def start_run(request: Request, body: AnalyzeRequest) -> dict:
    repo = parse_repo(body.github_repo) if body.github_repo else None
    pull_request = None
    if body.github_pr:
        reference = parse_reference(body.github_pr)
        if not reference:
            raise SDLCError("Not a pull request. Use its URL or owner/repo#12.")
        async with GitHubService() as github:
            pull_request = await github.get_pr(*reference)
        repo = repo or reference[0]
    if body.title:
        ticket = manual_ticket(body.ticket_id, body.title, body.description or "", body.acceptance_criteria)
    elif body.ticket_id:
        ticket = await find_ticket(body.ticket_id)
    else:
        ticket = manual_ticket(
            f"PR-{pull_request['number']}", pull_request["title"], pull_request["description"], None
        )
    if body.action == ActionType.GENERATE_TESTS and not repo:
        raise SDLCError("Generating tests on their own needs a repository whose code they test.")
    return manager(request).start(ticket, body.action.value, repo, pull_request, body.model)


def _duration_ms(step: dict) -> Optional[int]:
    if not step["completed_at"]:
        return None
    start, end = (datetime.fromisoformat(step[key]) for key in ("started_at", "completed_at"))
    return round((end - start).total_seconds() * 1000)


def present(record: dict) -> Dict[str, Any]:
    """The public shape of a run."""
    state = record["state"]
    spec, files = state.get("requirements_spec") or {}, state["files"]
    diffs = {kind: "".join(f["diff"] for f in files if f["kind"] == kind) for kind in ("code", "test")}
    return {
        "request_id": record["id"],
        "thread_id": record["id"],
        "ticket_id": state["ticket"]["ticket_id"],
        "ticket": state["ticket"],
        "action": state["action"],
        "status": record["status"],
        "verdict": (state.get("verification") or {}).get("verdict"),
        "error": record["error"],
        "provider": record["provider"],
        "model": record["model"],
        "started_at": record["started_at"],
        "completed_at": record["completed_at"],
        "agents": [{**step, "agent_name": step["name"], "duration_ms": _duration_ms(step)} for step in record["steps"]],
        "context": state.get("context"),
        "context_summary": spec.get("context_summary"),
        "requirements": spec.get("requirements", []),
        "assumptions": spec.get("assumptions", [])
        + (state.get("code_output") or {}).get("assumptions", [])
        + (state.get("test_output") or {}).get("assumptions", []),
        "integration_steps": (state.get("code_output") or {}).get("integration_steps", []),
        "dependencies_required": (state.get("code_output") or {}).get("dependencies_required", []),
        "generated_code": diffs["code"] or None,
        "generated_tests": diffs["test"] or None,
        "files": files,
        "tests": (state.get("test_output") or {}).get("tests", []),
        "testing_framework": (state.get("test_output") or {}).get("testing_framework"),
        "verification": state.get("verification"),
        "repairs": state["repairs"],
        "repair_error": state.get("repair_error"),
        "model_calls": record["model_calls"],
        "pull_request_url": record["pull_request_url"],
    }


def stream(runs: RunManager, run_id: str, after: int = 0) -> StreamingResponse:
    async def body():
        async for event in runs.events(run_id, after):
            if event["event"] in FINAL_EVENTS:
                event = {**event, "result": present(runs.get(run_id))}
            yield f"id: {event['seq']}\nevent: {event['event']}\ndata: {json.dumps(event)}\n\n"

    return StreamingResponse(
        body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "AI SDLC Agent", "version": get_settings().api_version}


@router.get("/config/check")
async def check_config():
    """What is configured. Never returns the credentials themselves."""
    settings = get_settings()
    return {
        "provider": settings.provider,
        "model": "demo" if settings.provider == "demo" else settings.openai_model,
        "demo_ticket": DEMO_TICKET if settings.provider == "demo" else None,
        "openai_api_key_configured": bool(settings.openai_api_key),
        "github_token_configured": bool(settings.github_token),
        "jira_configured": settings.jira_configured,
        "runs_generated_tests": settings.run_generated_tests,
        "pr_creation_enabled": settings.enable_pr_creation and bool(settings.github_token),
    }


@router.post("/analyze")
async def analyze(body: AnalyzeRequest, request: Request):
    """Run the pipeline and answer when it has finished."""
    record = await start_run(request, body)
    return present(await manager(request).wait(record["id"]))


@router.post("/analyze/manual")
async def analyze_manual(body: ManualAnalyzeRequest, request: Request):
    """Like /analyze, for a ticket that is typed in."""
    fields = body.ticket.model_dump()
    return await analyze(
        AnalyzeRequest(**fields, action=body.action, github_repo=body.github_repo, model=body.model), request
    )


@router.post("/analyze/stream")
async def analyze_stream(body: AnalyzeRequest, request: Request):
    """Run the pipeline and stream its events. The run continues if the client disconnects."""
    record = await start_run(request, body)
    return stream(manager(request), record["id"])


@router.post("/runs", status_code=202)
async def create_run(body: AnalyzeRequest, request: Request):
    """Start the pipeline and return at once. Follow it with /runs/{id}/events."""
    return present(await start_run(request, body))


@router.get("/runs")
async def list_runs(request: Request, limit: int = Query(20, ge=1, le=100)) -> List[dict]:
    keys = ("request_id", "ticket_id", "ticket", "action", "status", "verdict", "model", "started_at", "completed_at")
    runs = [present(record) for record in manager(request).store.recent(limit)]
    return [{key: run[key] for key in keys} for run in runs]


@router.get("/runs/{run_id}")
@router.get("/status/{run_id}")
@router.get("/workflow/{run_id}/state")
async def get_run(run_id: str, request: Request):
    return present(manager(request).get(run_id))


@router.get("/runs/{run_id}/events")
async def follow_run(
    run_id: str, request: Request, after: int = Query(0, ge=0), last_event_id: Optional[str] = Header(None)
):
    """Replay a run's events from `after`, then follow it live. Works with EventSource."""
    manager(request).get(run_id)
    if last_event_id and last_event_id.isdigit():
        after = int(last_event_id)
    return stream(manager(request), run_id, after)


@router.get("/workflow/{run_id}/history")
async def get_history(run_id: str, request: Request):
    manager(request).get(run_id)
    history = manager(request).store.events(run_id)
    return {"thread_id": run_id, "history_count": len(history), "history": history}


@router.get("/runs/{run_id}/patch", response_class=PlainTextResponse)
async def get_patch(run_id: str, request: Request):
    """All changes as one patch for `git apply`."""
    files = manager(request).get(run_id)["state"]["files"]
    if not files:
        raise ConflictError("This run has not produced any files.")
    headers = {"Content-Disposition": f'attachment; filename="{run_id}.patch"'}
    return PlainTextResponse("".join(f["diff"] for f in files), headers=headers)


@router.post("/workflow/resume")
async def resume(body: ResumeRequest, request: Request):
    """Continue a failed or interrupted run at the step it stopped at. Follow it with /runs/{id}/events."""
    return present(manager(request).resume(body.thread_id))


@router.post("/runs/{run_id}/pull-request")
async def create_pull_request(run_id: str, request: Request):
    """Open a draft pull request with the run's changes."""
    return {"url": (await manager(request).publish(run_id))["pull_request_url"]}


@router.get("/workflow/diagram")
async def get_diagram():
    return {"format": "mermaid", "diagram": mermaid()}


@router.get("/agents")
async def list_agents():
    return {
        "agents": [
            {"name": "RequirementAnalyzer", "description": "Turns the ticket into testable requirements"},
            {"name": "CodeGenerator", "description": "Implements the requirements as edits to the repository"},
            {"name": "TestGenerator", "description": "Writes tests traced to the requirements"},
            {"name": "Verifier", "description": "Checks syntax, requirement coverage and test results"},
            {"name": "Repair", "description": "Fixes changes that failed verification"},
        ]
    }


@router.get("/tickets")
async def list_sample_tickets():
    """The bundled sample tickets."""
    return sample_tickets()


@router.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str):
    return await find_ticket(ticket_id)


@router.get("/jira/test")
async def test_jira():
    if not get_settings().jira_configured:
        return {"configured": False, "connected": False}
    try:
        async with JiraService() as jira:
            return {"configured": True, "connected": True, **await jira.server_info()}
    except SDLCError as exc:
        return {"configured": True, "connected": False, "error": str(exc)}


@router.post("/github/file")
async def fetch_github_file(body: GitHubFileRequest):
    async with GitHubService() as github:
        return await github.get_file(parse_repo(body.repo), body.path)
