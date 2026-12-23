"""The agent loop: ask a model, run the tools it calls, and accept only a valid final answer.

Malformed answers go back to the model with the reason. Every model call and tool call is
recorded with what went in, what came out, tokens and time.
"""

import asyncio
import json
import re
import time
from typing import Callable, List, Optional, Type, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.errors import SDLCError
from app.llm.backends import Conversation, Reply, ToolCall, ToolResult, make_backend
from app.llm.providers import Connection
from app.llm.redact import redact, refuse_marker
from app.net import check_url
from app.utils.logger import logger

T = TypeVar("T", bound=BaseModel)
MAX_ATTEMPTS = 3


def extract_json(text: str) -> dict:
    """Read the first JSON object in a reply, ignoring prose and code fences around it."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    decoder = json.JSONDecoder(strict=False)
    error: Optional[Exception] = None
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
            return value
        except json.JSONDecodeError as exc:
            # The outermost object is the interesting one; report its error.
            error = error or exc
            if text[: match.start()].strip() in ("", "```", "```json"):
                break
    raise ValueError(f"reply is not a valid JSON object: {error or 'no object found'}")


def describe_calls(reply: Reply) -> str:
    calls = "\n".join(f"→ {c.name}({json.dumps(c.arguments, ensure_ascii=False)})" for c in reply.calls)
    return "\n\n".join(part for part in (reply.text, calls) if part)


class LLMClient:
    def __init__(self, connection: Connection, settings: Settings, on_span: Optional[Callable[[dict], None]] = None):
        self.connection, self.settings = connection, settings
        self.on_span = on_span or (lambda span: None)
        self.tokens = 0
        self.backend = make_backend(connection, settings.llm_timeout_seconds, settings.llm_max_output_tokens)

    async def close(self) -> None:
        await self.backend.close()

    async def ask(
        self,
        agent: str,
        system: str,
        user: str,
        schema: Type[T],
        check: Optional[Callable[[T], None]] = None,
        tools=None,
    ) -> T:
        """Work until the model answers with a valid `schema`. `check` may raise ValueError to reject one.

        `tools` is an app.agents.tools.Toolbox, or None for a single question.
        """
        system = f"{system}\n\nYour final reply is one JSON object matching this JSON Schema:\n" + json.dumps(
            schema.model_json_schema()
        )
        user = redact(user)
        conversation = Conversation(system, tools.definitions() if tools else [], json_only=True)
        self.backend.add_user(conversation, user)
        sent, turn, rejected, problem = user, 0, 0, ""
        while rejected < MAX_ATTEMPTS:
            turn += 1
            reply = await self._send(agent, turn, conversation, system if turn == 1 else "", sent)
            if reply.calls:
                results = await self._run_tools(reply, tools, turn)
                self.backend.add_results(conversation, results)
                sent = "\n\n".join(f"[{r.call.name}]\n{r.content}" for r in results)
                if turn > self.settings.max_agent_turns + MAX_ATTEMPTS:
                    raise SDLCError(f"{agent}: stopped after {turn} turns without a final answer.")
                continue
            try:
                if reply.truncated:
                    raise ValueError("reply was cut off at the output limit; answer more briefly")
                answer = extract_json(reply.text)
                refuse_marker(answer)
                result = schema.model_validate(answer)
                if check:
                    check(result)
                return result
            except (ValidationError, ValueError) as exc:
                rejected += 1
                problem = str(exc)
                logger.warning(f"{agent}: reply {rejected}/{MAX_ATTEMPTS} rejected: {problem[:300]}")
                fix = "Fix this, then send the complete JSON object and nothing else."
                sent = redact(f"That reply was rejected:\n{problem[:4000]}\n\n{fix}")
                self.backend.add_user(conversation, sent)
        raise SDLCError(f"{agent}: no usable reply after {MAX_ATTEMPTS} attempts. Last problem: {problem[:1000]}")

    async def _run_tools(self, reply: Reply, tools, turn: int) -> List[ToolResult]:
        """Every call gets an answer, in order: a missing one would make the conversation invalid."""
        results = []
        left = self.settings.max_agent_turns - turn
        for call in reply.calls:
            if reply.truncated:
                results.append(
                    ToolResult(call, "Not run: your reply was cut off at the output limit. Make smaller calls.", True)
                )
            elif left < 0:
                results.append(ToolResult(call, "Not run: no turns are left. Send the final JSON object now.", True))
            else:
                results.append(await self._run_tool(call, tools))
        if 0 <= left <= 3:
            results[
                -1
            ].content += f"\n\n[{left} more turns with tools. Finish the work, then send the final JSON object.]"
        return results

    async def _run_tool(self, call: ToolCall, tools) -> ToolResult:
        started = time.monotonic()
        try:
            if tools is None:
                raise ValueError("there are no tools here; send the JSON object")
            if call.arguments is None:
                raise ValueError("the arguments are not a valid JSON object")
            refuse_marker(call.arguments)
            # In a thread: tools read files and start processes.
            result = ToolResult(call, await asyncio.to_thread(tools.run, call.name, call.arguments))
        except (ValidationError, ValueError) as exc:
            result = ToolResult(call, f"Error: {exc}"[:4000], True)
        except Exception as exc:
            logger.exception(f"Tool {call.name} failed")
            result = ToolResult(call, f"Error: the tool failed ({type(exc).__name__}). Try another way.", True)
        result.content = redact(result.content)
        self.on_span(
            {
                "kind": "tool",
                "name": call.name,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "failed": result.failed,
                "detail": next((v[:120] for v in (call.arguments or {}).values() if isinstance(v, str)), ""),
                "input": json.dumps(call.arguments, indent=2, ensure_ascii=False),
                "output": result.content,
            }
        )
        return result

    async def _send(self, agent: str, turn: int, conversation: Conversation, system: str, sent: str) -> Reply:
        if self.tokens > self.settings.max_run_tokens:
            raise SDLCError(
                f"This run used {self.tokens:,} tokens, more than its limit of {self.settings.max_run_tokens:,}. "
                "Raise MAX_RUN_TOKENS or make the ticket smaller."
            )
        if self.connection.provider == "custom":  # checked at every use: names can change where they point
            await check_url(self.connection.base_url, self.connection.allow_private)
        started = time.monotonic()
        span = {"kind": "model", "name": agent, "attempt": turn, "model": self.connection.model}
        prompt = f"{system}\n\n{'─' * 40}\n\n{sent}" if system else sent
        try:
            reply = await self.backend.send(conversation)
        except SDLCError as exc:
            latency = round((time.monotonic() - started) * 1000)
            self.on_span({**span, "latency_ms": latency, "failed": True, "input": prompt, "output": str(exc)})
            raise
        self.tokens += (reply.input_tokens or 0) + (reply.output_tokens or 0)
        self.on_span(
            {
                **span,
                "model": reply.model,
                "input_tokens": reply.input_tokens,
                "cached_tokens": reply.cached_tokens,
                "output_tokens": reply.output_tokens,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "failed": False,
                "input": prompt,
                "output": describe_calls(reply),
            }
        )
        return reply
