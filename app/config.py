"""
Application Configuration Module

This module handles all configuration settings using Pydantic Settings.
Settings are loaded from environment variables and .env file.
"""

from pydantic_settings import BaseSettings
from pydantic import Field
from functools import lru_cache
from typing import Optional
from pathlib import Path

# Get the project root directory (parent of app/)
PROJECT_ROOT = Path(__file__).parent.parent
ENV_FILE_PATH = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.
    
    All settings can be overridden by setting the corresponding
    environment variable (case-insensitive).
    """
    
    # ===========================================
    # OpenAI Configuration
    # ===========================================
    openai_api_key: str = Field(
        default="",
        description="OpenAI API key for LLM access"
    )
    openai_model: str = Field(
        default="gpt-4o",
        description="OpenAI model to use"
    )
    
    # ===========================================
    # Jira Configuration
    # ===========================================
    jira_url: str = Field(
        default="",
        description="Jira instance URL"
    )
    jira_email: str = Field(
        default="",
        description="Jira account email"
    )
    jira_api_token: str = Field(
        default="",
        description="Jira API token"
    )
    
    # ===========================================
    # GitHub Configuration
    # ===========================================
    github_token: str = Field(
        default="",
        description="GitHub personal access token"
    )
    
    # ===========================================
    # Application Settings
    # ===========================================
    debug: bool = Field(
        default=True,
        description="Enable debug mode"
    )
    log_level: str = Field(
        default="INFO",
        description="Logging level"
    )
    
    # ===========================================
    # Vector Database Settings
    # ===========================================
    chroma_persist_directory: str = Field(
        default="./chroma_data",
        description="Directory to persist ChromaDB data"
    )
    
    # ===========================================
    # API Settings
    # ===========================================
    api_title: str = Field(
        default="AI SDLC Agent",
        description="API title for documentation"
    )
    api_version: str = Field(
        default="0.1.0",
        description="API version"
    )
    cors_origins: str = Field(
        default="*",
        description="CORS allowed origins (comma-separated or '*')"
    )
    
    # ===========================================
    # Accounts, storage and secrets
    # ===========================================
    app_env: str = Field(default="development", description="development or production")
    app_secret_key: str = Field(
        default="",
        description="Encrypts stored API keys. Required in production; generated into data_dir in development."
    )
    data_dir: str = Field(default=str(PROJECT_ROOT / "data" / "runtime"), description="Database, workspaces and indexes")
    database_url: str = Field(default="", description="SQLAlchemy URL; defaults to SQLite inside data_dir")
    signup_enabled: bool = Field(default=True, description="Allow new accounts")
    allow_server_credentials: bool = Field(
        default=False,
        description="Let signed-in users fall back to this server's own OPENAI/GITHUB/JIRA credentials. "
                    "Leave off when more than one person can sign up."
    )
    allow_private_llm_endpoints: Optional[bool] = Field(
        default=None,
        description="Allow custom model URLs on private addresses (Ollama, vLLM). Defaults to on in development only."
    )

    # ===========================================
    # Coding agent
    # ===========================================
    workspace_allowed_roots: str = Field(default="", description="Comma-separated folders users may open as local projects")
    git_allowed_hosts: str = Field(default="github.com,gitlab.com,bitbucket.org", description="Hosts repositories may be cloned from")
    workspace_retention_days: int = Field(default=7, description="Finished workspaces older than this are removed at startup")
    max_concurrent_runs_per_user: int = Field(default=3)
    run_max_steps: int = Field(default=80, description="Model turns allowed per request")
    run_max_tokens: int = Field(default=3_000_000, description="Input plus output tokens allowed per request")
    sandbox_mode: str = Field(default="auto", description="auto, docker, bwrap, seatbelt, none (unsandboxed) or off (no shell)")
    sandbox_network: bool = Field(default=False, description="Let sandboxed commands reach the network")
    sandbox_image: str = Field(default="nikolaik/python-nodejs:python3.12-nodejs22", description="Image for sandbox_mode=docker")
    command_timeout_seconds: int = Field(default=180)

    # ===========================================
    # Code graph (SpannerCG is optional)
    # ===========================================
    spannercg_enabled: bool = Field(default=False, description="Query a SpannerCG shared graph for onboarded repositories")
    spannercg_bin: str = Field(default="spannercg", description="Path to the spannercg CLI")
    spannercg_repos: str = Field(default="", description="Comma-separated owner/name repositories onboarded to SpannerCG")

    # ===========================================
    # Tracing
    # ===========================================
    otel_exporter_otlp_endpoint: str = Field(default="", description="OTLP/HTTP collector; spans are also always stored locally")
    otel_exporter_otlp_headers: str = Field(default="", description="k=v,k2=v2 headers for the collector")

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def private_llm_endpoints_ok(self) -> bool:
        if self.allow_private_llm_endpoints is None:
            return not self.is_production
        return self.allow_private_llm_endpoints

    class Config:
        """Pydantic configuration"""
        extra = "ignore"
        env_file = str(ENV_FILE_PATH)
        env_file_encoding = "utf-8"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    """
    Get cached settings instance.
    
    Uses lru_cache to ensure settings are only loaded once
    and reused across the application.
    
    Returns:
        Settings: Application settings instance
    """
    return Settings()


# Convenience function to check if required settings are configured
def validate_settings() -> dict:
    """
    Validate that required settings are configured.
    
    Returns:
        dict: Validation results with status and missing settings
    """
    settings = get_settings()
    missing = []
    warnings = []
    
    # Model keys belong to users, so the server itself needs none.
    if settings.is_production and not settings.app_secret_key:
        missing.append("APP_SECRET_KEY")
    if settings.allow_server_credentials:
        warnings.append("ALLOW_SERVER_CREDENTIALS is on: every signed-in user can spend this server's own keys")
    if settings.sandbox_mode == "none":
        warnings.append("SANDBOX_MODE=none: agent commands run unsandboxed on this machine")
    
    return {
        "valid": len(missing) == 0,
        "missing": missing,
        "warnings": warnings
    }
