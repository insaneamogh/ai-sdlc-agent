"""
API Routes Module

This module defines all API endpoints for the AI SDLC Agent.

Enhanced with:
- Server-Sent Events (SSE) streaming for real-time progress
- Workflow state retrieval and resume endpoints
- Thread-based execution tracking
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from enum import Enum
from datetime import datetime
import json
import asyncio
from app.credentials import github_token, jira_login, open_llm
from app.security import current_user
from app.services.github_service import GitHubService
from app.services.jira_service import JiraNotConfigured, JiraService
from app.utils.logger import logger

router = APIRouter()

User = Dict[str, str]


async def _read_ticket(user: User, ticket_id: str) -> Optional[Any]:
    """The Jira ticket behind an id, or None when Jira is not connected."""
    login = jira_login(user["id"])
    if not login:
        return None
    jira = JiraService(login)
    try:
        return await jira.get_ticket(ticket_id)
    finally:
        await jira.close()

def _parse_github_pr_url(url: str) -> Optional[Dict[str, Any]]:
    """
    Parse a GitHub PR URL into repo and PR number.
    Returns {"repo": "owner/repo", "number": 123} or None if invalid.
    """
    if not url:
        return None
    import re
    # Accept full URL or owner/repo#number format
    pr_url = url.strip().rstrip("/")
    match = re.search(r"github\.com/([^/]+/[^/]+)/pull/(\d+)", pr_url)
    if match:
        return {"repo": match.group(1), "number": int(match.group(2))}
    match = re.search(r"^([^/]+/[^#]+)#(\d+)$", pr_url)
    if match:
        return {"repo": match.group(1), "number": int(match.group(2))}
    return None


# ===========================================
# Enums
# ===========================================

class ActionType(str, Enum):
    """Available actions for ticket analysis"""
    ANALYZE_REQUIREMENTS = "analyze_requirements"
    GENERATE_CODE = "generate_code"
    GENERATE_TESTS = "generate_tests"
    FULL_PIPELINE = "full_pipeline"


class AgentStatus(str, Enum):
    """Status of agent execution"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


# ===========================================
# Request Models
# ===========================================

class AnalyzeRequest(BaseModel):
    """Request model for analyze endpoint"""
    ticket_id: str = Field(
        ...,
        description="Jira ticket ID (e.g., PROJ-123)",
        example="PROJ-123"
    )
    action: ActionType = Field(
        default=ActionType.ANALYZE_REQUIREMENTS,
        description="Action to perform on the ticket"
    )
    github_repo: Optional[str] = Field(
        default=None,
        description="GitHub repository URL for code context",
        example="https://github.com/org/repo"
    )
    github_pr: Optional[str] = Field(
        default=None,
        description="GitHub PR URL for additional context",
        example="https://github.com/org/repo/pull/42"
    )
    credential_id: Optional[str] = Field(
        default=None,
        description="Which of your saved model keys to use; the first one if left out"
    )
    model: Optional[str] = Field(
        default=None,
        description="Any model your key can use; the key's default if left out"
    )


class GitHubFileRequest(BaseModel):
    """Request to fetch a single file from a repository"""
    repo: str
    path: str


class TicketInput(BaseModel):
    """Manual ticket input when Jira is not connected"""
    title: str = Field(..., description="Ticket title")
    description: str = Field(..., description="Ticket description")
    acceptance_criteria: Optional[str] = Field(
        default=None,
        description="Acceptance criteria"
    )


class ManualAnalyzeRequest(BaseModel):
    """Request model for manual analysis without Jira"""
    ticket: TicketInput
    action: ActionType = Field(default=ActionType.ANALYZE_REQUIREMENTS)
    github_repo: Optional[str] = None
    credential_id: Optional[str] = None
    model: Optional[str] = None


# ===========================================
# Response Models
# ===========================================

class Requirement(BaseModel):
    """Extracted requirement"""
    id: str
    type: str  # functional, non-functional, constraint
    description: str
    priority: Optional[str] = None


class AgentResult(BaseModel):
    """Result from a single agent"""
    agent_name: str
    status: AgentStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    result: Optional[dict] = None
    error: Optional[str] = None


class AnalyzeResponse(BaseModel):
    """Response model for analyze endpoint"""
    request_id: str
    ticket_id: str
    action: ActionType
    status: AgentStatus
    agents: List[AgentResult] = []
    requirements: Optional[List[Requirement]] = None
    generated_code: Optional[str] = None
    generated_tests: Optional[str] = None
    github_pr: Optional[Dict[str, Any]] = None
    github_diff: Optional[str] = None
    github_files: Optional[List[Dict[str, Any]]] = None
    message: str


class TicketResponse(BaseModel):
    """Response model for ticket details"""
    ticket_id: str
    title: str
    description: str
    status: str
    acceptance_criteria: Optional[str] = None
    linked_prs: List[str] = []


# ===========================================
# API Endpoints
# ===========================================

@router.get("/health")
async def health_check():
    """
    Health check endpoint.
    
    Returns the current status of the API.
    """
    return {
        "status": "healthy",
        "service": "AI SDLC Agent",
        "timestamp": datetime.utcnow().isoformat()
    }


@router.get("/config/check")
async def check_config(user: User = Depends(current_user)):
    """
    What the signed-in user has connected. Never returns the keys themselves.
    """
    from app.config import validate_settings
    from app.credentials import llm_credentials
    
    return {
        "model_keys": len(llm_credentials(user["id"])),
        "github_token_configured": bool(github_token(user["id"])),
        "jira_configured": jira_login(user["id"]) is not None,
        "validation": validate_settings(),
        "hint": "Add keys in Settings. They belong to your account, not to the server."
    }


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_ticket(request: AnalyzeRequest, user: User = Depends(current_user)):
    """
    Analyze a Jira ticket and perform the requested action.
    
    This endpoint triggers the AI agent pipeline to:
    - Analyze requirements from the ticket
    - Generate code based on requirements
    - Generate tests for the code
    
    The action parameter determines which agents are executed.
    """
    import uuid
    # Use STRICT orchestrator that ACTUALLY fetches GitHub content
    from app.orchestration import SDLCOrchestrator
    
    request_id = str(uuid.uuid4())[:8]
    
    # Top-level GitHub context to include in response
    github_pr_info = None
    github_diff = None
    github_files: List[Dict[str, Any]] = []
    
    # Fetch GitHub context if provided
    llm = open_llm(user["id"], request.credential_id, request.model)
    ticket_title = f"Ticket {request.ticket_id}"
    ticket_description = f"Analysis request for ticket {request.ticket_id}"
    acceptance_criteria = None
    try:
        ticket = await _read_ticket(user, request.ticket_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if ticket:
        ticket_title, ticket_description, acceptance_criteria = ticket.title, ticket.description, ticket.acceptance_criteria
    
    if request.github_repo:
        gh_service = GitHubService(github_token(user["id"]))
        try:
            owner, repo_name = gh_service._parse_repo_url(request.github_repo)
            repo_ref = f"{owner}/{repo_name}" if owner and repo_name else request.github_repo
            github_files = await gh_service.list_files(repo_ref)
            
            # Try to get README for context
            readme_content = ""
            for f in github_files:
                if f.get("name", "").lower().startswith("readme"):
                    try:
                        rf = await gh_service.get_file(repo_ref, f.get("path"))
                        if rf and rf.content:
                            readme_content = rf.content
                            break
                    except Exception:
                        pass
            
            if not ticket:
                ticket_title = f"Analysis of {repo_ref}"
                ticket_description = f"Repository: {repo_ref}\n\nFiles: {len(github_files)} files found.\n\n{readme_content[:2000] if readme_content else 'No README found.'}"
            
        except Exception as e:
            logger.error(f"Failed to fetch GitHub context: {e}")
        finally:
            try:
                await gh_service.close()
            except Exception:
                pass

    # Fetch GitHub PR info if provided
    if request.github_pr:
        gh_service = GitHubService(github_token(user["id"]))
        try:
            pr_info = _parse_github_pr_url(request.github_pr)
            if pr_info:
                github_pr_info = (await gh_service.get_pr(pr_info["repo"], pr_info["number"])).model_dump()
                github_diff = await gh_service.get_pr_diff(pr_info["repo"], pr_info["number"])
            else:
                logger.warning(f"Invalid GitHub PR URL format: {request.github_pr}")
        except Exception as e:
            logger.error(f"Failed to fetch GitHub PR context: {e}")
        finally:
            try:
                await gh_service.close()
            except Exception:
                pass
    
    orchestrator = SDLCOrchestrator(llm, github_token(user["id"]), user["id"])
    try:
        result = await orchestrator.run(
            ticket_id=request.ticket_id,
            ticket_title=ticket_title,
            ticket_description=ticket_description,
            action=request.action.value,
            acceptance_criteria=acceptance_criteria,
            github_repo=request.github_repo,
            github_pr=request.github_pr
        )
    finally:
        await llm.close()
    
    # Convert orchestrator result to response format
    requirements = []
    if result.get("requirements"):
        for i, req in enumerate(result["requirements"]):
            requirements.append(Requirement(
                id=req.get("id", f"REQ-{i+1:03d}"),
                type=req.get("type", "functional"),
                description=req.get("description", ""),
                priority=req.get("priority", "medium")
            ))
    
    agents = []
    for agent_result in result.get("agent_results", []):
        # Handle both old and new orchestrator keys
        agent_name = agent_result.get("agent_name") or agent_result.get("agent", "Unknown")
        agents.append(AgentResult(
            agent_name=agent_name,
            status=AgentStatus.COMPLETED if agent_result.get("status") == "completed" else AgentStatus.FAILED,
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            result=agent_result.get("result"),
            error=agent_result.get("error")
        ))
    
    # If no agents ran successfully, add error info
    if not agents:
        agents.append(AgentResult(
            agent_name="Orchestrator",
            status=AgentStatus.FAILED if result.get("errors") else AgentStatus.COMPLETED,
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            error="; ".join(result.get("errors", [])) if result.get("errors") else None
        ))
    
    generated_code = result.get("generated_code") or "# No code generated"
    generated_tests = result.get("generated_tests") or "# No tests generated"

    return AnalyzeResponse(
        request_id=request_id,
        ticket_id=request.ticket_id,
        action=request.action,
        status=AgentStatus.COMPLETED if not result.get("errors") else AgentStatus.FAILED,
        agents=agents,
        requirements=requirements,
        generated_code=generated_code,
        generated_tests=generated_tests,
        github_pr=github_pr_info,
        github_diff=github_diff,
        github_files=github_files,
        message=f"Successfully analyzed ticket {request.ticket_id}" if not result.get("errors") else f"Errors: {'; '.join(result.get('errors', []))}"
    )


@router.post("/analyze/manual", response_model=AnalyzeResponse)
async def analyze_manual(request: ManualAnalyzeRequest, user: User = Depends(current_user)):
    """
    Analyze a manually provided ticket (without Jira integration).
    
    Use this endpoint when Jira is not configured or for testing.
    """
    import uuid
    from app.orchestration import SDLCOrchestrator
    
    request_id = str(uuid.uuid4())[:8]
    ticket_id = f"MANUAL-{request_id}"
    llm = open_llm(user["id"], request.credential_id, request.model)
    try:
        result = await SDLCOrchestrator(llm, github_token(user["id"]), user["id"]).run(
            ticket_id=ticket_id,
            ticket_title=request.ticket.title,
            ticket_description=request.ticket.description,
            action=request.action.value,
            acceptance_criteria=request.ticket.acceptance_criteria,
            github_repo=request.github_repo
        )
    finally:
        await llm.close()
    errors = result.get("errors") or []
    return AnalyzeResponse(
        request_id=request_id,
        ticket_id=ticket_id,
        action=request.action,
        status=AgentStatus.FAILED if errors else AgentStatus.COMPLETED,
        agents=[
            AgentResult(
                agent_name=r["agent_name"],
                status=AgentStatus.COMPLETED if r["status"] == "completed" else AgentStatus.FAILED,
                started_at=r["started_at"],
                completed_at=r["completed_at"],
                result=r.get("result"),
                error=r.get("error")
            )
            for r in result.get("agent_results", [])
        ],
        requirements=[Requirement(**r) for r in result.get("requirements") or []],
        generated_code=result.get("generated_code"),
        generated_tests=result.get("generated_tests"),
        message=f"Errors: {'; '.join(errors)}" if errors else f"Analyzed: {request.ticket.title}"
    )


@router.get("/jira/test")
async def test_jira_connection(user: User = Depends(current_user)):
    """
    Test the Jira connection and return server info.
    
    Use this endpoint to verify Jira credentials are configured correctly.
    Returns connection status and server information if successful.
    """
    jira = JiraService(jira_login(user["id"]))
    result = await jira.test_connection()
    await jira.close()
    
    return {
        "service": "Jira",
        "configured": jira.is_configured,
        "is_cloud": jira.is_cloud,
        **result
    }


@router.get("/tickets/{ticket_id}", response_model=TicketResponse)
async def get_ticket(ticket_id: str, user: User = Depends(current_user)):
    """
    Get details of a Jira ticket.
    
    Needs Jira connected in Settings.
    """
    jira = JiraService(jira_login(user["id"]))
    
    try:
        ticket = await jira.get_ticket(ticket_id)
        
        return TicketResponse(
            ticket_id=ticket.key,
            title=ticket.title,
            description=ticket.description,
            status=ticket.status,
            acceptance_criteria=ticket.acceptance_criteria,
            linked_prs=ticket.linked_prs
        )
    except JiraNotConfigured as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to fetch ticket {ticket_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch ticket: {str(e)}")
    finally:
        await jira.close()


@router.get("/agents")
async def list_agents():
    """
    List all available agents and their capabilities.
    """
    return {
        "agents": [
            {
                "name": "RequirementAnalyzer",
                "description": "Extracts structured requirements from Jira tickets",
                "capabilities": [
                    "Extract functional requirements",
                    "Extract non-functional requirements",
                    "Identify edge cases",
                    "Prioritize requirements"
                ]
            },
            {
                "name": "CodeGenerator",
                "description": "Generates code based on requirements and existing patterns",
                "capabilities": [
                    "Generate code snippets",
                    "Create diff patches",
                    "Follow existing code patterns",
                    "Apply coding standards"
                ]
            },
            {
                "name": "TestGenerator",
                "description": "Creates comprehensive test cases",
                "capabilities": [
                    "Generate unit tests",
                    "Create edge case tests",
                    "Match project test style",
                    "Generate test data"
                ]
            }
        ]
    }


@router.get("/status/{request_id}")
async def get_request_status(request_id: str, user: User = Depends(current_user)):
    """
    Get the status of a previous analysis request.
    
    Use this to check on long-running analysis tasks.
    """
    from app.harness.runner import get_run
    
    run = get_run(request_id)
    if not run or run["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="No such request")
    return {
        "request_id": request_id,
        "status": run["status"],
        "message": run["error"] or run["title"]
    }


@router.post("/github/file")
async def fetch_github_file(req: GitHubFileRequest, user: User = Depends(current_user)):
    """
    Return file content for a given repo and path.
    
    This endpoint fetches a single file from a GitHub repository.
    """
    gh_service = GitHubService(github_token(user["id"]))
    try:
        owner, repo_name = gh_service._parse_repo_url(req.repo)
        repo_ref = f"{owner}/{repo_name}" if owner and repo_name else req.repo
        gf = await gh_service.get_file(repo_ref, req.path)
        if not gf:
            raise HTTPException(status_code=404, detail="File not found")
        return {"path": gf.path, "content": gf.content, "sha": gf.sha, "size": gf.size}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        try:
            await gh_service.close()
        except Exception:
            pass


# ===========================================
# Streaming & Workflow Management Endpoints
# ===========================================

class StreamAnalyzeRequest(BaseModel):
    """Request model for streaming analyze endpoint"""
    ticket_id: str = Field(
        ...,
        description="Jira ticket ID (e.g., PROJ-123)",
        example="PROJ-123"
    )
    title: Optional[str] = Field(
        default=None,
        description="Ticket title (optional, will be fetched if not provided)"
    )
    description: Optional[str] = Field(
        default=None,
        description="Ticket description (optional, will be fetched if not provided)"
    )
    action: ActionType = Field(
        default=ActionType.FULL_PIPELINE,
        description="Action to perform on the ticket"
    )
    acceptance_criteria: Optional[str] = Field(
        default=None,
        description="Acceptance criteria for the ticket"
    )
    github_repo: Optional[str] = Field(
        default=None,
        description="GitHub repository URL for code context"
    )
    github_pr: Optional[str] = Field(
        default=None,
        description="GitHub PR URL for additional context"
    )
    thread_id: Optional[str] = Field(
        default=None,
        description="Thread ID for checkpointing (auto-generated if not provided)"
    )
    credential_id: Optional[str] = Field(
        default=None,
        description="Which of your saved model keys to use; the first one if left out"
    )
    model: Optional[str] = Field(
        default=None,
        description="Any model your key can use; the key's default if left out"
    )


class ResumeRequest(BaseModel):
    """Request model for resuming a workflow"""
    thread_id: str = Field(
        ...,
        description="Thread ID of the workflow to resume"
    )


class WorkflowStateResponse(BaseModel):
    """Response model for workflow state"""
    thread_id: str
    ticket_id: Optional[str] = None
    current_agent: Optional[str] = None
    status: str
    requirements: Optional[List[Dict[str, Any]]] = None
    generated_code: Optional[str] = None
    generated_tests: Optional[str] = None
    agent_results: List[Dict[str, Any]] = []
    errors: List[str] = []
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


@router.post("/analyze/stream")
async def analyze_stream(request: StreamAnalyzeRequest, user: User = Depends(current_user)):
    """
    Stream the analysis pipeline with real-time Server-Sent Events (SSE).
    
    This endpoint provides real-time progress updates as each agent executes.
    Events are streamed in SSE format for easy consumption by web clients.
    
    Event types:
    - workflow_start: Pipeline has started
    - node_start: An agent node has started execution
    - node_complete: An agent node has completed
    - node_error: An agent node encountered an error
    - workflow_complete: Pipeline has finished with final results
    - workflow_error: Pipeline encountered a fatal error
    
    Example usage with JavaScript:
    ```javascript
    const eventSource = new EventSource('/api/v1/analyze/stream', {
        method: 'POST',
        body: JSON.stringify({ ticket_id: 'PROJ-123', action: 'full_pipeline' })
    });
    
    eventSource.onmessage = (event) => {
        const data = JSON.parse(event.data);
        console.log(data.event, data);
    };
    ```
    """
    from app.orchestration import SDLCOrchestrator
    
    llm = open_llm(user["id"], request.credential_id, request.model)
    
    # Prepare ticket info: what the caller wrote wins, then Jira
    ticket = None
    if not request.description:
        try:
            ticket = await _read_ticket(user, request.ticket_id)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    ticket_title = request.title or (ticket.title if ticket else f"Ticket {request.ticket_id}")
    ticket_description = request.description or (ticket.description if ticket else f"Analysis request for ticket {request.ticket_id}")
    acceptance_criteria = request.acceptance_criteria or (ticket.acceptance_criteria if ticket else None)
    
    # Fetch GitHub context if provided
    if request.github_repo and not request.description:
        gh_service = GitHubService(github_token(user["id"]))
        try:
            owner, repo_name = gh_service._parse_repo_url(request.github_repo)
            repo_ref = f"{owner}/{repo_name}" if owner and repo_name else request.github_repo
            github_files = await gh_service.list_files(repo_ref)
            
            # Try to get README for context
            readme_content = ""
            for f in github_files:
                if f.get("name", "").lower().startswith("readme"):
                    try:
                        rf = await gh_service.get_file(repo_ref, f.get("path"))
                        if rf and rf.content:
                            readme_content = rf.content
                            break
                    except Exception:
                        pass
            
            if not ticket:
                ticket_title = f"Analysis of {repo_ref}"
                ticket_description = f"Repository: {repo_ref}\n\nFiles: {len(github_files)} files found.\n\n{readme_content[:2000] if readme_content else 'No README found.'}"
            
        except Exception as e:
            logger.error(f"Failed to fetch GitHub context: {e}")
        finally:
            try:
                await gh_service.close()
            except Exception:
                pass
    
    async def event_generator():
        """Generate SSE events from the orchestrator stream"""
        orchestrator = SDLCOrchestrator(llm, github_token(user["id"]), user["id"])
        
        try:
            async for event in orchestrator.stream(
                ticket_id=request.ticket_id,
                ticket_title=ticket_title,
                ticket_description=ticket_description,
                action=request.action.value,
                acceptance_criteria=acceptance_criteria,
                github_repo=request.github_repo,
                github_pr=request.github_pr,
                thread_id=request.thread_id
            ):
                # Format as SSE
                event_data = json.dumps(event, default=str)
                yield f"event: {event.get('event', 'message')}\n"
                yield f"data: {event_data}\n\n"
                
                # Small delay to prevent overwhelming the client
                await asyncio.sleep(0.01)
                
        except Exception as e:
            logger.error(f"Streaming error: {e}")
            error_event = {
                "event": "error",
                "error": str(e),
                "timestamp": datetime.utcnow().isoformat()
            }
            yield "event: error\n"
            yield f"data: {json.dumps(error_event)}\n\n"
        finally:
            await llm.close()
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # Disable nginx buffering
        }
    )


@router.get("/workflow/{thread_id}/state", response_model=WorkflowStateResponse)
async def get_workflow_state(thread_id: str, user: User = Depends(current_user)):
    """
    Get the current state of a workflow by thread ID.
    
    Use this to check the current state of a running or completed workflow.
    The state includes all accumulated results from executed agents.
    """
    from app.orchestration import SDLCOrchestrator
    
    orchestrator = SDLCOrchestrator(owner=user["id"])
    state = await orchestrator.get_state(thread_id)
    
    if not state:
        raise HTTPException(
            status_code=404,
            detail=f"No workflow found with thread_id: {thread_id}"
        )
    
    # Determine status based on state
    status = "unknown"
    if state.get("completed_at"):
        status = "completed" if not state.get("errors") else "failed"
    elif state.get("current_agent"):
        status = "running"
    elif state.get("started_at"):
        status = "started"
    
    return WorkflowStateResponse(
        thread_id=thread_id,
        ticket_id=state.get("ticket_id"),
        current_agent=state.get("current_agent"),
        status=status,
        requirements=state.get("requirements"),
        generated_code=state.get("generated_code"),
        generated_tests=state.get("generated_tests"),
        agent_results=state.get("agent_results", []),
        errors=state.get("errors", []),
        started_at=state.get("started_at"),
        completed_at=state.get("completed_at")
    )


@router.get("/workflow/{thread_id}/history")
async def get_workflow_history(thread_id: str, user: User = Depends(current_user)):
    """
    Get the state history of a workflow by thread ID.
    
    Returns a list of all state snapshots captured during workflow execution.
    Useful for debugging and understanding the workflow progression.
    """
    from app.orchestration import SDLCOrchestrator
    
    orchestrator = SDLCOrchestrator(owner=user["id"])
    history = await orchestrator.get_state_history(thread_id)
    
    if not history:
        raise HTTPException(
            status_code=404,
            detail=f"No history found for thread_id: {thread_id}"
        )
    
    return {
        "thread_id": thread_id,
        "history_count": len(history),
        "history": history
    }


@router.post("/workflow/resume")
async def resume_workflow(request: ResumeRequest, user: User = Depends(current_user)):
    """
    Resume a paused or interrupted workflow from its last checkpoint.
    
    Use this to continue a workflow that was interrupted or paused.
    The workflow will resume from the last saved state.
    """
    from app.orchestration import SDLCOrchestrator
    
    llm = open_llm(user["id"], None)
    orchestrator = SDLCOrchestrator(llm, github_token(user["id"]), user["id"])
    
    try:
        result = await orchestrator.resume(request.thread_id)
        
        return {
            "thread_id": request.thread_id,
            "status": "completed" if not result.get("errors") else "failed",
            "resumed": True,
            "result": result
        }
    except RuntimeError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Failed to resume workflow: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to resume workflow: {str(e)}"
        )
    finally:
        await llm.close()


@router.get("/workflow/diagram")
async def get_workflow_diagram():
    """
    Get the Mermaid diagram representation of the workflow.
    
    Returns a Mermaid diagram string that can be rendered to visualize
    the workflow structure and agent relationships.
    """
    from app.orchestration import SDLCOrchestrator
    
    orchestrator = SDLCOrchestrator()
    diagram = orchestrator.get_workflow_diagram()
    
    return {
        "format": "mermaid",
        "diagram": diagram,
        "description": "SDLC Agent Workflow - Shows the flow between RequirementAnalyzer, CodeGenerator, and TestGenerator agents"
    }
