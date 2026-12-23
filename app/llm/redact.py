"""Hides credentials that sit inside ordinary code or logs before a model sees them."""

import re
from typing import Any

MARKER = "[REDACTED SECRET]"
_PATTERNS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}"  # AWS key id
    r"|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,}|glpat-[\w-]{20,}"
    r"|sk-[A-Za-z0-9_-]{32,}|[rs]k_live_[A-Za-z0-9]{20,}"  # OpenAI, Anthropic, Stripe
    r"|xox[abeprs]-[A-Za-z0-9-]{20,}|AIza[\w-]{35}|npm_[A-Za-z0-9]{36}"
    r")(?![A-Za-z0-9])"
)
_ASSIGNED = re.compile(r"(aws_secret_access_key\W{1,5})[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])", re.I)


def redact(text: str) -> str:
    return _ASSIGNED.sub(rf"\1{MARKER}", _PATTERNS.sub(MARKER, text))


def has_secret(text: str) -> bool:
    return redact(text) != text


def refuse_marker(value: Any, key: str = "") -> None:
    """Keep the placeholder out of files: writing it would destroy the real value."""
    if isinstance(value, dict):
        for name, item in value.items():
            refuse_marker(item, name)
    elif isinstance(value, list):
        for item in value:
            refuse_marker(item, key)
    elif isinstance(value, str) and key in ("content", "search", "replace") and MARKER in value:
        raise ValueError(f"{MARKER} stands for a value you cannot see. Make a smaller edit that leaves that line alone")
