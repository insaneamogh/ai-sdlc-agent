"""Settings, read from environment variables and .env. Model keys are not here: each user brings their own."""

from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).parent.parent
ENV_FILE_PATH = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE_PATH, env_file_encoding="utf-8", extra="ignore")

    # ---- server ----
    app_env: str = Field(default="development", description="development or production")
    log_level: str = "INFO"
    api_title: str = "AI SDLC Agent"
    cors_origins: str = Field(default="http://localhost:5000,http://127.0.0.1:5000", description="Comma-separated")

    # ---- accounts, storage and secrets ----
    app_secret_key: str = Field(default="", description="Encrypts stored API keys. Required in production; generated into data_dir in development.")
    data_dir: str = Field(default=str(PROJECT_ROOT / "data" / "runtime"), description="Database, workspaces and indexes")
    database_url: str = Field(default="", description="SQLAlchemy URL; defaults to SQLite inside data_dir")
    signup_enabled: bool = Field(default=True, description="Allow new accounts")
    allow_private_llm_endpoints: Optional[bool] = Field(
        default=None, description="Allow custom model URLs on private addresses (Ollama, vLLM). Defaults to on in development only.")

    # ---- this server's own credentials, shared with users only when allowed ----
    allow_server_credentials: bool = Field(
        default=False, description="Let signed-in users fall back to the credentials below. Leave off when more than one person can sign up.")
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    github_token: str = ""
    jira_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""

    # ---- coding agent ----
    workspace_allowed_roots: str = Field(default="", description="Comma-separated folders users may open as local projects")
    git_allowed_hosts: str = Field(default="github.com,gitlab.com,bitbucket.org", description="Hosts repositories may be cloned from")
    workspace_retention_days: int = Field(default=7, description="Finished workspaces older than this are removed at startup")
    max_concurrent_runs_per_user: int = 3
    run_max_steps: int = Field(default=80, description="Model turns allowed per request")
    run_max_tokens: int = Field(default=3_000_000, description="Input plus output tokens allowed per request")
    sandbox_mode: str = Field(default="auto", description="auto, docker, bwrap, seatbelt, none (unsandboxed) or off (no shell)")
    sandbox_network: str = Field(default="", description="off, ask (a person approves each command that needs it) or on. "
                                                         "Defaults to ask in development and off in production.")
    sandbox_image: str = Field(default="nikolaik/python-nodejs:python3.12-nodejs22", description="Image for sandbox_mode=docker")
    command_timeout_seconds: int = 180

    # ---- code graph ----
    spannercg_enabled: bool = Field(default=False, description="Query a SpannerCG shared graph for onboarded repositories")
    spannercg_bin: str = "spannercg"
    spannercg_repos: str = Field(default="", description="Comma-separated owner/name repositories onboarded to SpannerCG")

    # ---- tracing ----
    otel_exporter_otlp_endpoint: str = Field(default="", description="OTLP/HTTP collector; spans are also always stored locally")
    otel_exporter_otlp_headers: str = Field(default="", description="k=v,k2=v2 headers for the collector")

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def private_llm_endpoints_ok(self) -> bool:
        return not self.is_production if self.allow_private_llm_endpoints is None else self.allow_private_llm_endpoints

    @property
    def network(self) -> str:
        want = self.sandbox_network.strip().lower()
        want = {"true": "on", "1": "on", "false": "off", "0": "off"}.get(want, want)
        return want if want in ("off", "ask", "on") else ("off" if self.is_production else "ask")


@lru_cache()
def get_settings() -> Settings:
    return Settings()


def problems() -> List[str]:
    """Reasons this server must not start."""
    s = get_settings()
    # Model keys belong to users, so the server itself needs none.
    return ["APP_SECRET_KEY must be set in production"] if s.is_production and not s.app_secret_key else []


def warnings() -> List[str]:
    s, out = get_settings(), []
    if s.allow_server_credentials:
        out.append("ALLOW_SERVER_CREDENTIALS is on: every signed-in user can spend this server's own keys")
    if s.sandbox_mode == "none":
        out.append("SANDBOX_MODE=none: agent commands run unsandboxed on this machine")
    return out
