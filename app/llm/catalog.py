"""Model providers a user can bring a key for, and checks on the URLs we call for them."""

import ipaddress
import socket
from dataclasses import dataclass
from typing import Dict, List
from urllib.parse import urlsplit

from app.config import get_settings


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str
    api: str = "openai"          # how to speak to it: openai, anthropic or ollama
    key_url: str = ""            # where the user creates a key
    key_prefixes: tuple = ()     # used to recognise a pasted key
    key_required: bool = True
    custom_url: bool = False
    echo_reasoning: bool = False  # provider wants its reasoning_content sent back with tool calls
    default_context: int = 128_000
    note: str = ""


PROVIDERS: Dict[str, Provider] = {p.id: p for p in [
    Provider("anthropic", "Anthropic", "https://api.anthropic.com", api="anthropic",
             key_url="https://platform.claude.com/settings/keys", key_prefixes=("sk-ant-",), default_context=200_000),
    Provider("openai", "OpenAI", "https://api.openai.com/v1",
             key_url="https://platform.openai.com/api-keys", key_prefixes=("sk-proj-", "sk-svcacct-")),
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
             key_url="https://aistudio.google.com/apikey", key_prefixes=("AIza",), default_context=1_000_000),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1",
             key_url="https://openrouter.ai/settings/keys", key_prefixes=("sk-or-",), note="One key, hundreds of models"),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1",
             key_url="https://console.groq.com/keys", key_prefixes=("gsk_",)),
    Provider("mistral", "Mistral", "https://api.mistral.ai/v1", key_url="https://console.mistral.ai/api-keys"),
    Provider("deepseek", "DeepSeek", "https://api.deepseek.com",
             key_url="https://platform.deepseek.com/api_keys", echo_reasoning=True),
    Provider("xai", "xAI", "https://api.x.ai/v1", key_url="https://console.x.ai", key_prefixes=("xai-",)),
    Provider("together", "Together AI", "https://api.together.xyz/v1", key_url="https://api.together.ai/settings/api-keys"),
    Provider("fireworks", "Fireworks", "https://api.fireworks.ai/inference/v1",
             key_url="https://fireworks.ai/account/api-keys", key_prefixes=("fw_",)),
    Provider("ollama", "Ollama", "http://localhost:11434/v1", api="ollama", key_required=False, custom_url=True, default_context=16_384,
             note="Runs on your machine, no key needed"),
    Provider("custom", "Any OpenAI-compatible API", "", key_required=False, custom_url=True, default_context=32_768,
             note="vLLM, LM Studio, LiteLLM, Azure or your own gateway"),
]}


def public_catalog() -> List[dict]:
    return [{"id": p.id, "name": p.name, "base_url": p.base_url, "key_url": p.key_url, "key_prefixes": list(p.key_prefixes),
             "key_required": p.key_required, "custom_url": p.custom_url, "note": p.note} for p in PROVIDERS.values()]


def check_endpoint(url: str) -> str:
    """Return a normalised URL, or raise ValueError. Stops a pasted URL from reaching this server's private network."""
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a full URL, such as https://my-gateway.example.com/v1")
    if parts.username or parts.password:
        raise ValueError("Put the key in the key field, not in the URL")
    if get_settings().private_llm_endpoints_ok:
        return url
    if parts.scheme != "https":
        raise ValueError("The URL must start with https://")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError(f"Could not find {parts.hostname}")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("That address is on a private network, which this server does not allow")
    return url
