"""Spans for one run: stored in the database for the UI, and optionally exported over OTLP/HTTP."""

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, List, Optional

import httpx
from sqlalchemy import insert, update

from app.config import get_settings
from app.db import engine, now_ms, spans
from app.utils.logger import logger

MAX_TEXT = 24_000
_parent: ContextVar[Optional[str]] = ContextVar("span_parent", default=None)


class Span:
    def __init__(self, id: str, kind: str, name: str):
        self.id, self.kind, self.name = id, kind, name
        self.attrs: Dict[str, Any] = {}
        self.output: Optional[str] = None
        self.status = "ok"


class Tracer:
    def __init__(self, run_id: str, clean: Callable[[str], str]):
        self.run_id, self.clean = run_id, clean
        self._done: List[dict] = []

    def _text(self, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        if len(text) > MAX_TEXT:  # the end of a long prompt is the part that changed
            text = text[:MAX_TEXT // 3] + f"\n[{len(text) - MAX_TEXT} characters not stored]\n" + text[-MAX_TEXT * 2 // 3:]
        return self.clean(text)

    @asynccontextmanager
    async def span(self, kind: str, name: str, input: Any = None, **attrs):
        s = Span(secrets.token_hex(8), kind, name[:200])
        s.attrs.update(attrs)
        parent, start = _parent.get(), now_ms()
        with engine().begin() as c:
            c.execute(insert(spans).values(id=s.id, run_id=self.run_id, parent_id=parent, kind=kind, name=s.name, status="running",
                                           start_ms=start, attrs=s.attrs, input=self._text(input)))
        token = _parent.set(s.id)
        try:
            yield s
        except asyncio.CancelledError:
            s.status = "cancelled"
            raise
        except Exception as e:
            s.status = "error"
            s.output = s.output or str(e)
            raise
        finally:
            _parent.reset(token)
            end = now_ms()
            with engine().begin() as c:
                c.execute(update(spans).where(spans.c.id == s.id).values(status=s.status, end_ms=end, attrs=s.attrs,
                                                                         output=self._text(s.output)))
            self._done.append({"id": s.id, "parent": parent, "kind": kind, "name": s.name, "status": s.status,
                               "start": start, "end": end, "attrs": dict(s.attrs)})

    async def export(self) -> None:
        """Send finished spans to the operator's collector. Prompts, code and tool output are never included."""
        settings = get_settings()
        batch, self._done = self._done, []
        if not settings.otel_exporter_otlp_endpoint or not batch:
            return

        def attr(k, v):
            kind = "boolValue" if isinstance(v, bool) else "intValue" if isinstance(v, int) else "doubleValue" if isinstance(v, float) else "stringValue"
            return {"key": k, "value": {kind: str(v) if kind in ("intValue", "stringValue") else v}}

        payload = {"resourceSpans": [{
            "resource": {"attributes": [attr("service.name", "ai-sdlc-agent")]},
            "scopeSpans": [{"scope": {"name": "ai-sdlc-agent.harness"}, "spans": [{
                "traceId": self.run_id, "spanId": s["id"], **({"parentSpanId": s["parent"]} if s["parent"] else {}),
                "name": f"{s['kind']} {s['name']}" if s["kind"] != "run" else "agent run", "kind": 3 if s["kind"] == "llm" else 1,
                "startTimeUnixNano": str(s["start"] * 1_000_000), "endTimeUnixNano": str(s["end"] * 1_000_000),
                "attributes": [attr(k, v) for k, v in s["attrs"].items() if isinstance(v, (str, int, float, bool)) and k != "command"],
                "status": {"code": 1 if s["status"] == "ok" else 2}} for s in batch]}]}]}
        headers = dict(h.split("=", 1) for h in settings.otel_exporter_otlp_headers.split(",") if "=" in h)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces", json=payload, headers=headers)
                r.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning(f"Trace export failed: {e}")
