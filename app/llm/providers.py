"""The model providers people can connect with their own key."""

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str = ""
    kind: str = "openai"  # the API it speaks: openai (chat completions) or anthropic (messages)
    key_url: str = ""
    key_example: str = ""
    preferred: tuple = ()  # model ids to preselect, when the account has them
    needs_key: bool = True


PROVIDERS: Dict[str, Provider] = {
    "anthropic": Provider(
        "Anthropic", "https://api.anthropic.com", "anthropic",
        "https://platform.claude.com/settings/keys", "sk-ant-…", ("claude-opus-5-6",),
    ),
    "openai": Provider("OpenAI", "https://api.openai.com/v1", key_url="https://platform.openai.com/api-keys", key_example="sk-…"),
    "gemini": Provider(
        "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
        key_url="https://aistudio.google.com/apikey", key_example="AIza…",
    ),
    "openrouter": Provider(
        "OpenRouter", "https://openrouter.ai/api/v1", key_url="https://openrouter.ai/keys", key_example="sk-or-…",
    ),
    "xai": Provider("xAI", "https://api.x.ai/v1", key_url="https://console.x.ai", key_example="xai-…"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com", key_url="https://platform.deepseek.com/api_keys", key_example="sk-…"),
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1", key_url="https://console.mistral.ai/api-keys"),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", key_url="https://console.groq.com/keys", key_example="gsk_…"),
    "together": Provider("Together AI", "https://api.together.xyz/v1", key_url="https://api.together.ai/settings/api-keys"),
    "custom": Provider("Other server", needs_key=False),
}  # fmt: skip


@dataclass(frozen=True)
class Connection:
    """Everything needed to call one model. Holds the key, so it is never stored or shown."""

    provider: str
    kind: str
    api_key: str = field(repr=False, default="")
    base_url: str = ""
    model: str = ""
    allow_private: bool = False


DEMO = Connection("demo", "demo", model="demo")


def catalog() -> List[dict]:
    return [
        {"id": key, "name": p.name, "key_url": p.key_url, "key_example": p.key_example, "needs_key": p.needs_key,
         "needs_url": key == "custom"}
        for key, p in PROVIDERS.items()
    ]  # fmt: skip
