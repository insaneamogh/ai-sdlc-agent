"""Application settings, loaded from environment variables and `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # Model. Any server that speaks the OpenAI chat-completions API works.
    llm_provider: str = Field("auto", pattern="^(auto|openai|demo)$")
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = "gpt-4o"
    llm_timeout_seconds: float = 180
    llm_max_output_tokens: int = 8192
    # Upper bound on repository text put into one prompt (~4 characters per token).
    max_context_chars: int = 60_000

    # Ticket sources
    jira_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    github_token: str = ""
    github_api_url: str = "https://api.github.com"

    # Verification. Running generated tests executes model-written code on this
    # machine, so it is opt-in. See "Security" in the README.
    run_generated_tests: bool = False
    test_timeout_seconds: int = 60
    max_repair_attempts: int = 2

    # Lets a user turn a finished run into a draft pull request.
    enable_pr_creation: bool = False

    data_dir: str = str(PROJECT_ROOT / ".sdlc")
    debug: bool = False
    log_level: str = "INFO"
    api_title: str = "AI SDLC Agent"
    api_version: str = "1.0.0"
    cors_origins: str = "http://localhost:5000,http://127.0.0.1:5000"

    @property
    def provider(self) -> str:
        """The provider in use: `auto` means OpenAI if configured, else the demo."""
        if self.llm_provider != "auto":
            return self.llm_provider
        return "openai" if self.openai_api_key or self.openai_base_url else "demo"

    @property
    def jira_configured(self) -> bool:
        return bool(self.jira_url and self.jira_api_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()
