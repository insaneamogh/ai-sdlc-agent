"""Application settings, loaded from environment variables and `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(PROJECT_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore")

    # A model for the owner's account, without going through the settings page.
    # Everyone else connects their own (see app/accounts.py).
    llm_provider: str = Field("auto", pattern="^(auto|openai|demo)$")
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = "gpt-4o"
    # The same with Claude. The key alone does nothing: on a developer's machine it is often there for other programs.
    use_anthropic_key: bool = False
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-6"

    llm_timeout_seconds: float = 600
    llm_max_output_tokens: int = 16_384
    # Upper bound on repository text put into one prompt (~4 characters per token).
    max_context_chars: int = 60_000
    # Bounds of one agent step, and of one run.
    max_agent_turns: int = 40
    max_tool_chars: int = 400_000
    max_run_tokens: int = 5_000_000
    max_active_runs: int = 3

    # Accounts. The first account is the owner; it alone can use the credentials in this file.
    allow_signup: bool = True
    share_server_credentials: bool = False
    session_days: int = 30
    cookie_secure: bool = False
    # "Continue with GitHub", from an OAuth app of yours whose callback is <this site>/api/v1/auth/github/callback
    github_client_id: str = ""
    github_client_secret: str = ""
    # "Continue with Claude" and "Continue with Google", callback <this site>/api/v1/auth/with/claude/callback or /google/callback
    claude_client_id: str = ""
    claude_client_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    # Signs the owner in once. `sdlc web` makes a new one each time and opens the browser with it.
    local_token: str = ""
    # Encrypts stored keys. When empty, one is created in DATA_DIR.
    app_secret_key: str = ""

    # A SpannerCG installation the owner's agents may query, e.g. "spannercg"
    spannercg_command: str = ""

    # Ticket sources
    jira_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    clickup_token: str = ""
    clickup_api_url: str = "https://api.clickup.com/api/v2"
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    # Set per user from what they connected: host -> token, for GitLab, Azure DevOps and Bitbucket.
    git_tokens: dict = Field({}, validation_alias="_git_tokens")

    # Running tests executes model-written code. auto: only in a sandbox. true: on this
    # machine when there is no sandbox (owner only). false: never.
    run_generated_tests: str = Field("auto", pattern="^(auto|true|false)$")
    test_timeout_seconds: int = 60
    # auto: bubblewrap on Linux, seatbelt on macOS, else Docker if `make sandbox` was run.
    sandbox: str = Field("auto", pattern="^(auto|bubblewrap|seatbelt|docker)$")
    sandbox_image: str = "ai-sdlc-sandbox"
    # Install the packages a repository declares before running its tests.
    install_dependencies: bool = True
    install_timeout_seconds: int = 600
    max_repair_attempts: int = 2

    # Coding sessions (the terminal app and "Code" in the browser)
    # Folders the owner may open from the browser, comma-separated. `sdlc web` sets this.
    workspace_allowed_roots: str = ""
    # Lets the owner use the coding agents installed on this machine. `sdlc web` sets this. Never set it on a public server.
    local_agents: bool = False
    git_allowed_hosts: str = "github.com,gitlab.com,bitbucket.org,dev.azure.com"
    # off, ask (each command that needs the network is asked for) or on. Empty: ask for the owner, off for others.
    sandbox_network: str = Field("", pattern="^(|off|ask|on)$")
    command_timeout_seconds: int = 180
    max_session_steps: int = 80
    workspace_retention_days: int = 14

    # Send traces of coding sessions to a collector: structure and token counts, never code or prompts.
    otel_exporter_otlp_endpoint: str = ""
    otel_exporter_otlp_headers: str = ""

    # Lets a user turn a finished run into a draft pull request.
    enable_pr_creation: bool = False

    data_dir: str = str(PROJECT_ROOT / ".sdlc")
    debug: bool = False
    log_level: str = "INFO"
    api_title: str = "AI SDLC Agent"
    api_version: str = "3.0.0"
    cors_origins: str = "http://localhost:5000,http://127.0.0.1:5000"

    # Set per user, never from the environment (see Accounts.settings_for).
    is_owner: bool = Field(True, validation_alias="_is_owner")
    mcp_servers: list = Field([], validation_alias="_mcp_servers")

    @property
    def anthropic_ready(self) -> bool:
        """A placeholder is not a key."""
        return self.use_anthropic_key and self.llm_provider == "auto" and self.anthropic_api_key.startswith("sk-ant-")

    @property
    def jira_configured(self) -> bool:
        return bool(self.jira_url and self.jira_api_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()
