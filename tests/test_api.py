"""
API Tests Module

This module contains tests for the FastAPI endpoints.
"""

import json

SPEC = {"text": json.dumps({
    "functional_requirements": [{"id": "REQ-001", "type": "functional", "priority": "high",
                                 "description": "Users can reset a forgotten password"}],
    "context_summary": "Account access"})}


class TestAnalyzeEndpoints:
    """The ticket pipeline runs on the signed-in user's own model key"""
    
    def test_analyze_ticket_basic(self, keyed, provider):
        provider.script = [SPEC]
        r = keyed.post("/api/v1/analyze", json={"ticket_id": "TEST-123", "action": "analyze_requirements"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["status"] == "completed"
        assert data["requirements"][0]["description"] == "Users can reset a forgotten password"
        assert provider.requests[0]["model"] == "fake-coder"
    
    def test_analyze_manual_ticket(self, keyed, provider):
        provider.script = [SPEC]
        r = keyed.post("/api/v1/analyze/manual", json={"ticket": {"title": "Reset", "description": "Let people reset passwords"}})
        data = r.json()
        assert data["ticket_id"].startswith("MANUAL-")
        assert data["requirements"][0]["id"] == "REQ-001"
        assert "Let people reset passwords" in json.dumps(provider.requests[0])
    
    def test_model_failure_is_reported_not_faked(self, keyed, provider):
        provider.script = [{"text": "sorry"}, {"text": "sorry"}]
        data = keyed.post("/api/v1/analyze", json={"ticket_id": "TEST-1", "action": "analyze_requirements"}).json()
        assert data["status"] == "failed"
        assert data["requirements"] == []
    
    def test_analyze_without_a_key(self, client):
        assert client.post("/api/v1/analyze", json={"ticket_id": "TEST-1"}).status_code == 409
    
    def test_repository_context_reaches_the_model(self, keyed, provider, monkeypatch):
        from app.services.github_service import GitHubFile, GitHubService
        
        async def files(self, repo, path="", ref=None):
            return [{"name": "README.md", "type": "file", "path": "README.md", "size": 5}]
        
        async def content(self, repo, path, ref=None):
            return GitHubFile(path=path, content="A payments service", sha="1", size=5)
        monkeypatch.setattr(GitHubService, "list_files", files)
        monkeypatch.setattr(GitHubService, "get_file", content)
        body = {"ticket_id": "TEST-1", "action": "analyze_requirements", "github_repo": "https://github.com/acme/pay"}
        provider.script = [SPEC, SPEC]
        assert "workflow_complete" in keyed.post("/api/v1/analyze/stream", json=body).text
        assert keyed.post("/api/v1/analyze", json=body).json()["status"] == "completed"
        assert all("Analysis of acme/pay" in json.dumps(r) and "A payments service" in json.dumps(r) for r in provider.requests)
    
    def test_stream_state_is_private_to_its_owner(self, keyed, provider, new_client):
        provider.script = [SPEC]
        r = keyed.post("/api/v1/analyze/stream", json={"ticket_id": "TEST-9", "action": "analyze_requirements"})
        thread = json.loads(r.text.split("data: ")[1].split("\n")[0])["thread_id"]
        assert "workflow_complete" in r.text
        assert keyed.get(f"/api/v1/workflow/{thread}/state").json()["status"] == "completed"
        assert new_client().get(f"/api/v1/workflow/{thread}/state").status_code == 404


class TestTicketEndpoints:
    def test_ticket_without_jira_is_an_error_not_a_mock(self, client):
        assert client.get("/api/v1/tickets/PROJ-123").status_code == 409


class TestHealthEndpoints:
    """Tests for health check endpoints"""
    
    def test_root_endpoint(self, client):
        """Test the root endpoint returns correct response"""
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "AI SDLC Agent is running"
        assert "version" in data
        assert data["status"] == "healthy"
    
    def test_health_endpoint(self, client):
        """Test the health check endpoint"""
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
    
    def test_api_health_endpoint(self, client):
        """Test the API health endpoint"""
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["service"] == "AI SDLC Agent"


class TestAgentEndpoints:
    """Tests for agent-related endpoints"""
    
    def test_list_agents(self, client):
        """Test listing available agents"""
        response = client.get("/api/v1/agents")
        assert response.status_code == 200
        data = response.json()
        assert "agents" in data
        assert len(data["agents"]) == 3  # RequirementAnalyzer, CodeGenerator, TestGenerator
        
        agent_names = [a["name"] for a in data["agents"]]
        assert "RequirementAnalyzer" in agent_names
        assert "CodeGenerator" in agent_names
        assert "TestGenerator" in agent_names
    
    def test_get_request_status(self, client):
        """Test getting request status"""
        assert client.get("/api/v1/status/abc123").status_code == 404


class TestValidation:
    """Tests for input validation"""
    
    def test_analyze_missing_ticket_id(self, client):
        """Test that missing ticket_id returns error"""
        response = client.post(
            "/api/v1/analyze",
            json={
                "action": "analyze_requirements"
            }
        )
        assert response.status_code == 422  # Validation error
    
    def test_analyze_invalid_action(self, client):
        """Test that invalid action returns error"""
        response = client.post(
            "/api/v1/analyze",
            json={
                "ticket_id": "TEST-123",
                "action": "invalid_action"
            }
        )
        assert response.status_code == 422  # Validation error
