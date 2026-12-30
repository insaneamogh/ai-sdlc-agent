"""HTTP API."""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.api.auth import current_user, user_settings
from app.config import Settings
from app.llm.demo import DEMO_TICKET
from app.errors import ConflictError, NotFoundError, SDLCError
from app.orchestration.graph import mermaid
from app.orchestration.runner import FINAL_EVENTS, RunManager, outdated
from app.schemas.pipeline import ActionType
from app.services.github_service import GitHubService, parse_reference, parse_repo
from app.services.jira_service import JiraService
from app.services.ticket_service import find_ticket, manual_ticket, open_work, resolve, sample_tickets, sample_tickets

# Everything here needs a signed-in user, except /health in app/main.py.
router = APIRouter(dependencies=[Depends(current_user)])


class AnalyzeRequest(BaseModel):
    """What to work on: `input` takes anything, the other fields say it explicitly."""

    input: Optional[str] = Field(
        None,
        max_length=100_000,
        description="A Jira, ClickUp or GitHub link or id, a pull request, or the task in your own words",
        examples=["https://github.com/owner/repo/pull/42"],
    )
    ticket_id: Optional[str] = Field(None, max_length=300, examples=["PROJ-125", "owner/repo#12"])
    title: Optional[str] = Field(None, max_length=500)
    description: Optional[str] = Field(None, max_length=100_000)
    acceptance_criteria: Optional[str] = Field(None, max_length=50_000)
    action: Optional[ActionType] = Field(
        None, description="By default a pull request is reviewed, and anything else goes through the full pipeline"
    )
    github_repo: Optional[str] = Field(None, max_length=300, examples=["owner/repo"])
    github_pr: Optional[str] = Field(None, max_length=300, description="Work on top of this pull request, or review it")
    provider: Optional[str] = Field(None, max_length=50, description="A connected provider; your default if empty")
    model: Optional[str] = Field(None, max_length=200, description="Another model of that provider")
    review_requirements: bool = Field(False, description="Wait for approval before writing code")

    @model_validator(mode="after")
    def _has_a_source(self):
        for name, value in self:
            if isinstance(value, str) and not isinstance(value, ActionType):
                setattr(self, name, value.strip() or None)
        if not (self.input or self.ticket_id or self.title or self.github_pr):
            raise ValueError("Provide input, ticket_id, title or github_pr")
        return self


class ResolveRequest(BaseModel):
    input: str = Field(min_length=1, max_length=100_000)


class FindingsRequest(BaseModel):
    ids: List[str] = Field(min_length=1, max_length=200)


class TicketInput(BaseModel):
    title: str = Field(min_length=1)
    description: str
    acceptance_criteria: Optional[str] = None


class ManualAnalyzeRequest(BaseModel):
    ticket: TicketInput
    action: ActionType = ActionType.ANALYZE_REQUIREMENTS
    github_repo: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None


class GitHubFileRequest(BaseModel):
    repo: str
    path: str


class ReplyRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)


class AddressRequest(BaseModel):
    ids: List[str] = Field(min_length=1, max_length=200)


class ResumeRequest(BaseModel):
    thread_id: str


def manager(request: Request) -> RunManager:
    return request.app.state.runs


async def start_run(request: Request, user: dict, body: AnalyzeRequest) -> dict:
    settings = request.app.state.accounts.settings_for(user)
    repo = parse_repo(body.github_repo) if body.github_repo else None
    ticket = pull = linked = None
    if body.input:
        found = await resolve(body.input, settings)
        ticket, pull = found["ticket"], found["pull_request"]
        # A pull request or issue says where the code is. A link inside a ticket is only a hint.
        certain = pull or ticket["source"] == "github"
        repo = found["repo"] if certain and not repo else repo or found["repo"]
    if body.github_pr:
        reference = parse_reference(body.github_pr)
        if not reference:
            raise SDLCError("Not a pull request. Use its URL or owner/repo#12.")
        async with GitHubService(settings) as github:
            pull = await github.find_pull(*reference)
        if not pull:
            raise NotFoundError(f"{body.github_pr} is not a pull request, or your GitHub token cannot see it.")
    if body.title:
        ticket = manual_ticket(body.ticket_id, body.title, body.description or "", body.acceptance_criteria)
    elif body.ticket_id == DEMO_TICKET and body.provider == "demo":  # whatever trackers are connected
        ticket = next(t for t in sample_tickets() if t["ticket_id"] == DEMO_TICKET)
    elif body.ticket_id:
        ticket = await find_ticket(body.ticket_id, settings)
    explicit = ticket if not body.input else None
    if not ticket:
        ticket = manual_ticket(f"PR-{pull['number']}", pull["title"], pull["description"], None)
    action = body.action or (ActionType.REVIEW_PULL_REQUEST if pull else ActionType.FULL_PIPELINE)
    base = None
    if action == ActionType.REVIEW_PULL_REQUEST:
        if not pull:
            raise SDLCError("Reviewing needs a pull request. Paste its link.")
        if explicit:  # the ticket says what the pull request should do
            linked, ticket = explicit, manual_ticket(f"PR-{pull['number']}", pull["title"], pull["description"], None)
        repo = pull["repo"]
    elif pull:
        repo = repo or pull["repo"]
        if repo == pull["repo"] and pull["state"] == "open":
            base = {"branch": None if pull["fork"] else pull["head_branch"], "sha": pull["head_sha"]}
        async with GitHubService(settings) as github:
            pull = {**pull, "diff": await github.pull_diff(pull["repo"], pull["number"])}
    if action == ActionType.GENERATE_TESTS and not repo:
        raise SDLCError("Generating tests on their own needs a repository whose code they test.")
    return manager(request).start(
        user, ticket, action.value, repo, pull, body.provider, body.model, body.review_requirements, base, linked
    )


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
        "verdict": (state.get("review_result") or {}).get("verdict")
        if state["action"] == ActionType.REVIEW_PULL_REQUEST
        else (state.get("verification") or {}).get("verdict"),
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
        "usage": record.get("usage", {}),
        "conversation": state.get("conversation", []),
        "review": state.get("review_result"),
        "review_url": record.get("review_url"),
        "reviewed": {k: v for k, v in (state.get("pull_request") or {}).items() if k != "diff"} or None,
        "linked_ticket": state.get("linked_ticket"),
        "other_files": state.get("other_files", []),
        "pull_request_url": record["pull_request_url"],
        "pull_request_outdated": outdated(record),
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


@router.post("/analyze")
async def analyze(body: AnalyzeRequest, request: Request, user: dict = Depends(current_user)):
    """Run the pipeline and answer when it has finished."""
    record = await start_run(request, user, body)
    return present(await manager(request).wait(record["id"]))


@router.post("/analyze/manual")
async def analyze_manual(body: ManualAnalyzeRequest, request: Request, user: dict = Depends(current_user)):
    """Like /analyze, for a ticket that is typed in."""
    fields = body.ticket.model_dump()
    rest = body.model_dump(exclude={"ticket"})
    return await analyze(AnalyzeRequest(**fields, **rest), request, user)


@router.post("/analyze/stream")
async def analyze_stream(body: AnalyzeRequest, request: Request, user: dict = Depends(current_user)):
    """Run the pipeline and stream its events. The run continues if the client disconnects."""
    record = await start_run(request, user, body)
    return stream(manager(request), record["id"])


@router.post("/resolve")
async def resolve_input(body: ResolveRequest, request: Request, user: dict = Depends(current_user)):
    """What a pasted link, id or text refers to, and the repository it is probably about."""
    found = await resolve(body.input, request.app.state.accounts.settings_for(user))
    if not found["repo"]:
        found["repo"] = manager(request).usual_repo(user, found["ticket"]["ticket_id"])
        found["repo_is_guess"] = bool(found["repo"])
    return found


@router.get("/work")
async def list_open_work(settings: Settings = Depends(user_settings)):
    """Your open tickets in Jira, ClickUp and GitHub, and pull requests that wait for your review."""
    return await open_work(settings)


@router.get("/repositories")
async def list_repositories(settings: Settings = Depends(user_settings)) -> List[dict]:
    if not settings.github_token:
        return []
    async with GitHubService(settings) as github:
        return await github.repositories()


@router.get("/repositories/branches")
async def list_branches(repo: str, settings: Settings = Depends(user_settings)) -> List[str]:
    async with GitHubService(settings) as github:
        return await github.branches(parse_repo(repo))


@router.post("/runs/{run_id}/fix", status_code=202)
async def fix_findings(run_id: str, body: FindingsRequest, request: Request, user: dict = Depends(current_user)):
    """Start a new run that fixes the chosen problems of a review. Answers with the new run."""
    return present(manager(request).fix(run_id, user, body.ids))


@router.post("/runs/{run_id}/post-review")
async def post_review(run_id: str, body: FindingsRequest, request: Request, user: dict = Depends(current_user)):
    """Post the chosen problems as review comments on the pull request."""
    return present(await manager(request).post_review(run_id, user, body.ids))


@router.post("/runs", status_code=202)
async def create_run(body: AnalyzeRequest, request: Request, user: dict = Depends(current_user)):
    """Start the pipeline and return at once. Follow it with /runs/{id}/events."""
    return present(await start_run(request, user, body))


@router.get("/runs")
async def list_runs(
    request: Request, limit: int = Query(20, ge=1, le=100), user: dict = Depends(current_user)
) -> List[dict]:
    keys = ("request_id", "ticket_id", "ticket", "action", "status", "verdict", "model", "started_at", "completed_at")
    runs = [(present(r), r["state"].get("github_repo")) for r in manager(request).store.recent(user["id"], limit)]
    return [{**{key: run[key] for key in keys}, "repo": repo} for run, repo in runs]


@router.get("/runs/{run_id}")
@router.get("/status/{run_id}")
@router.get("/workflow/{run_id}/state")
async def get_run(run_id: str, request: Request, user: dict = Depends(current_user)):
    return present(manager(request).get(run_id, user))


@router.get("/runs/{run_id}/events")
async def follow_run(
    run_id: str,
    request: Request,
    after: int = Query(0, ge=0),
    last_event_id: Optional[str] = Header(None),
    user: dict = Depends(current_user),
):
    """Replay a run's events from `after`, then follow it live. Works with EventSource."""
    manager(request).get(run_id, user)
    if last_event_id and last_event_id.isdigit():
        after = int(last_event_id)
    return stream(manager(request), run_id, after)


@router.get("/workflow/{run_id}/history")
async def get_history(run_id: str, request: Request, user: dict = Depends(current_user)):
    manager(request).get(run_id, user)
    history = manager(request).store.events(run_id)
    return {"thread_id": run_id, "history_count": len(history), "history": history}


@router.get("/runs/{run_id}/patch", response_class=PlainTextResponse)
async def get_patch(run_id: str, request: Request, user: dict = Depends(current_user)):
    """All changes as one patch for `git apply`."""
    files = manager(request).get(run_id, user)["state"]["files"]
    if not files:
        raise ConflictError("This run has not produced any files.")
    headers = {"Content-Disposition": f'attachment; filename="{run_id}.patch"'}
    return PlainTextResponse("".join(f["diff"] for f in files), headers=headers)


@router.post("/workflow/resume")
async def resume(body: ResumeRequest, request: Request, user: dict = Depends(current_user)):
    """Continue a failed or interrupted run at the step it stopped at. Follow it with /runs/{id}/events."""
    return present(manager(request).resume(body.thread_id, user))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request, user: dict = Depends(current_user)):
    """Stop an active run. What it finished is kept, and it can be resumed."""
    return present(await manager(request).cancel(run_id, user))


@router.get("/runs/{run_id}/trace")
async def get_trace(run_id: str, request: Request, user: dict = Depends(current_user)):
    """Every model and tool call of the run, in order, without their full text."""
    manager(request).get(run_id, user)
    return manager(request).store.spans(run_id)


@router.get("/runs/{run_id}/trace/{span_id}")
async def get_span(run_id: str, span_id: int, request: Request, user: dict = Depends(current_user)):
    """One call with what went in and what came out."""
    manager(request).get(run_id, user)
    span = manager(request).store.span(run_id, span_id)
    if not span:
        raise NotFoundError("No such step in this run.")
    return span


@router.post("/runs/{run_id}/pull-request")
async def create_pull_request(run_id: str, request: Request, user: dict = Depends(current_user)):
    """Open a draft pull request with the run's changes, or push later changes to it."""
    return {"url": (await manager(request).publish(run_id, user))["pull_request_url"]}


@router.get("/runs/{run_id}/pull-request/feedback")
async def get_feedback(run_id: str, request: Request, user: dict = Depends(current_user)):
    """New review comments and failed checks on the run's pull request."""
    return await manager(request).feedback(run_id, user)


@router.post("/runs/{run_id}/pull-request/address", status_code=202)
async def address_feedback(run_id: str, body: AddressRequest, request: Request, user: dict = Depends(current_user)):
    """Let the agent work on the chosen feedback. Nothing is pushed until /pull-request is called again."""
    return present(await manager(request).address(run_id, user, body.ids))


@router.post("/runs/{run_id}/approve", status_code=202)
async def approve(run_id: str, request: Request, user: dict = Depends(current_user)):
    """Approve the requirements of a waiting run, so that it writes the code."""
    return present(manager(request).approve(run_id, user))


@router.post("/runs/{run_id}/reply", status_code=202)
async def reply(run_id: str, body: ReplyRequest, request: Request, user: dict = Depends(current_user)):
    """Ask for something different, or ask a question, about a finished or waiting run."""
    return present(manager(request).reply(run_id, user, body.message))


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
            {"name": "Verifier", "description": "Checks syntax, requirement coverage, new and existing tests"},
            {"name": "Reviewer", "description": "Finds problems in a pull request, then tries to refute each one"},
            {"name": "Reviser", "description": "Changes the result after a reply or a review"},
            {"name": "Repair", "description": "Fixes changes that failed verification"},
        ]
    }


@router.get("/tickets")
async def list_sample_tickets():
    """The bundled sample tickets."""
    return sample_tickets()


@router.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, settings: Settings = Depends(user_settings)):
    return await find_ticket(ticket_id, settings)


@router.get("/jira/test")
async def test_jira(settings: Settings = Depends(user_settings)):
    if not settings.jira_configured:
        return {"configured": False, "connected": False}
    try:
        async with JiraService(settings) as jira:
            return {"configured": True, "connected": True, **await jira.server_info()}
    except SDLCError as exc:
        return {"configured": True, "connected": False, "error": str(exc)}


@router.post("/github/file")
async def fetch_github_file(body: GitHubFileRequest, settings: Settings = Depends(user_settings)):
    async with GitHubService(settings) as github:
        return await github.get_file(parse_repo(body.repo), body.path)
