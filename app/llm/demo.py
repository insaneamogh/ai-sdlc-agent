"""Demo provider: a fixed, bundled answer for one sample ticket, so the whole pipeline
can be tried without an API key.

The first version of the code has a deliberate off-by-one bug. The generated tests catch
it and the repair step fixes it, exactly as in a run with a real model.
"""

import re
from typing import Callable, Optional, Type

from pydantic import BaseModel

from app.errors import SDLCError
from app.schemas.pipeline import CodeOutput, RepairOutput, RequirementSpec, TestOutput

DEMO_TICKET = "PROJ-125"

_LIMITER = '''"""Fixed-window request rate limiting."""

import math
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

WINDOW_SECONDS = 60
LIMITS: Dict[str, Optional[int]] = {"anonymous": 100, "user": 1000, "admin": None}


@dataclass(frozen=True)
class Decision:
    """The outcome for one request: an HTTP status and the headers to send."""

    status: int
    headers: Dict[str, str]

    @property
    def allowed(self) -> bool:
        return self.status == 200


class RateLimiter:
    """Counts requests per client in fixed windows. Not shared between processes."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._counts: Dict[str, Tuple[int, int]] = {}

    def check(self, ip: str, user_id: Optional[str] = None, role: str = "user") -> Decision:
        """Count a request. Signed-in users are counted by id, everyone else by IP."""
        tier, client = (role, f"user:{user_id}") if user_id else ("anonymous", f"ip:{ip}")
        limit = LIMITS[tier]
        if limit is None:
            return Decision(200, {"X-RateLimit-Limit": "unlimited", "X-RateLimit-Remaining": "unlimited"})

        now = self._clock()
        window = int(now // WINDOW_SECONDS)
        self._forget_before(window)
        _, used = self._counts.get(client, (window, 0))
        allowed = used @@ limit
        if allowed:
            used += 1
            self._counts[client] = (window, used)
        headers = {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(max(0, limit - used))}
        if not allowed:
            headers["Retry-After"] = str(math.ceil((window + 1) * WINDOW_SECONDS - now))
        return Decision(200 if allowed else 429, headers)

    def _forget_before(self, window: int) -> None:
        """Drop finished windows so memory does not grow with every client ever seen."""
        for client in [c for c, (seen, _) in self._counts.items() if seen < window]:
            del self._counts[client]
'''

_TESTS = """from rate_limiter import LIMITS, WINDOW_SECONDS, RateLimiter


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_anonymous_requests_over_the_limit_get_429():
    limiter = RateLimiter(Clock())
    assert all(limiter.check("1.1.1.1").status == 200 for _ in range(100))
    assert limiter.check("1.1.1.1").status == 429


def test_each_ip_has_its_own_budget():
    limiter = RateLimiter(Clock())
    for _ in range(100):
        limiter.check("1.1.1.1")
    assert limiter.check("2.2.2.2").allowed


def test_signed_in_users_are_limited_by_id():
    limiter = RateLimiter(Clock())
    for i in range(1000):
        assert limiter.check(f"10.0.0.{i % 250}", user_id="ada").allowed
    assert not limiter.check("10.0.0.1", user_id="ada").allowed
    assert limiter.check("10.0.0.1", user_id="bob").allowed


def test_admins_are_unlimited():
    limiter = RateLimiter(Clock())
    assert all(limiter.check("1.1.1.1", user_id="root", role="admin").allowed for _ in range(2000))


def test_every_response_has_rate_limit_headers():
    headers = RateLimiter(Clock()).check("1.1.1.1").headers
    assert headers == {"X-RateLimit-Limit": str(LIMITS["anonymous"]), "X-RateLimit-Remaining": "99"}


def test_budget_returns_in_the_next_window():
    clock = Clock()
    limiter = RateLimiter(clock)
    for _ in range(100):
        limiter.check("1.1.1.1")
    clock.now = WINDOW_SECONDS - 5
    blocked = limiter.check("1.1.1.1")
    assert (blocked.status, blocked.headers["Retry-After"]) == (429, "5")
    clock.now = WINDOW_SECONDS
    assert limiter.check("1.1.1.1").allowed
"""


def _requirement(id: str, type: str, description: str, priority: str, accept: list, edge: list = ()) -> dict:
    return {
        "id": id, "type": type, "description": description, "priority": priority,
        "acceptance_criteria": accept, "edge_cases": list(edge),
    }  # fmt: skip


_ANSWERS = {
    RequirementSpec: {
        "context_summary": "Limit how many API requests each client can make, to prevent abuse and keep usage fair.",
        "requirements": [
            _requirement("REQ-001", "functional", "Limit unauthenticated requests to 100 per minute per IP address", "high",
                         ["The 101st request in a minute is refused"], ["Several clients behind one IP address"]),
            _requirement("REQ-002", "functional", "Limit authenticated users to 1000 requests per minute per user", "high",
                         ["The limit follows the user across IP addresses"]),
            _requirement("REQ-003", "functional", "Refuse requests over the limit with status 429", "high",
                         ["Requests are accepted again in the next window"], ["A request exactly at the limit"]),
            _requirement("REQ-004", "functional", "Report the limit and the remaining requests in response headers", "medium",
                         ["X-RateLimit-Limit and X-RateLimit-Remaining are always present"]),
            _requirement("REQ-005", "functional", "Never limit requests made by administrators", "medium",
                         ["An administrator can exceed 1000 requests per minute"]),
        ],
        "assumptions": ["One server process. Sharing counts between processes needs a shared store."],
    },
    CodeOutput: {
        "changes": [
            {
                "filepath": "rate_limiter.py", "action": "create", "content": _LIMITER.replace("@@", "<="),
                "purpose": "Rate limiter with per-IP and per-user budgets",
                "implements_requirements": ["REQ-001", "REQ-002", "REQ-003", "REQ-004", "REQ-005"],
            }
        ],
        "integration_steps": ["Call RateLimiter.check() in the API middleware and copy the headers to the response"],
        "assumptions": ["No repository was provided, so the module stands alone"],
    },
    TestOutput: {
        "testing_framework": "pytest",
        "framework_evidence": "No existing tests; pytest is the usual choice for Python",
        "files": [{"filepath": "tests/test_rate_limiter.py", "content": _TESTS}],
        "tests": [
            {"name": "test_anonymous_requests_over_the_limit_get_429", "description": "The 101st request is refused", "covers_requirements": ["REQ-001", "REQ-003"]},
            {"name": "test_each_ip_has_its_own_budget", "description": "One IP does not use up another's budget", "covers_requirements": ["REQ-001"]},
            {"name": "test_signed_in_users_are_limited_by_id", "description": "1000 per user across IP addresses", "covers_requirements": ["REQ-002"]},
            {"name": "test_admins_are_unlimited", "description": "2000 administrator requests pass", "covers_requirements": ["REQ-005"]},
            {"name": "test_every_response_has_rate_limit_headers", "description": "Headers show limit and remaining", "covers_requirements": ["REQ-004"]},
            {"name": "test_budget_returns_in_the_next_window", "description": "Refused requests recover after a minute", "covers_requirements": ["REQ-003"]},
        ],
        "setup_instructions": ["Run: python -m pytest tests/test_rate_limiter.py"],
    },
    RepairOutput: {
        "diagnosis": "The code is wrong: it compares with `<=`, so one request more than the limit is accepted. "
                     "The requirement allows exactly 100, so the comparison must be `<`.",
        "files": [{"filepath": "rate_limiter.py", "content": _LIMITER.replace("@@", "<")}],
    },
}  # fmt: skip


class DemoClient:
    def __init__(self, on_span: Callable[[dict], None]):
        self.on_span = on_span

    async def close(self) -> None:
        pass

    async def ask(
        self, agent: str, system: str, user: str, schema: Type[BaseModel], check: Optional[Callable] = None, tools=None
    ):
        if schema is RequirementSpec and not re.search(rf"<ticket>\n{DEMO_TICKET}:", user):
            raise SDLCError(
                f"Demo mode only answers sample ticket {DEMO_TICKET}. Connect a model in Settings to run your own."
            )
        result = schema.model_validate(_ANSWERS[schema])
        if check:
            check(result)
        self.on_span(
            {
                "kind": "model", "name": agent, "attempt": 1, "model": "demo", "latency_ms": 0, "failed": False,
                "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0,
                "input": f"{system}\n\n{user}", "output": result.model_dump_json(indent=2),
            }
        )  # fmt: skip
        return result
