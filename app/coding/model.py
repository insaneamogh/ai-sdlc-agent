"""One interface over every provider.

The harness keeps history in a neutral form and each adapter renders it for its API. History is only ever
appended to: current Claude models reject a conversation whose earlier turns were edited.

History entries:
    {"role": "user", "content": str}
    {"role": "assistant", "reply": Reply}
    {"role": "tool", "results": [{"id", "name", "content", "is_error"}]}
"""

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import anthropic
import httpx
import openai

from app.errors import SDLCError
from app.llm.providers import Connection
from app.net import check_url

OnText = Optional[Callable[[str, str], Awaitable[None]]]  # (channel, text); channel is "text" or "reasoning"


class LLMError(Exception):
    """kind: auth, rate_limit, context, bad_request, not_found, network, server, refusal"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class ToolCall:
    id: str
    name: str
    args: Optional[Dict[str, Any]]  # None when the model sent something that is not a JSON object
    raw: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)  # provider fields that must be echoed back


@dataclass
class Usage:
    input: int = 0
    cached: int = 0
    output: int = 0


@dataclass
class Reply:
    text: str = ""
    reasoning: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    stop: str = "end"  # end, tools, length
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    native: Any = None  # provider blocks to replay verbatim
    native_api: str = ""


@dataclass
class ModelInfo:
    id: str
    name: str
    context: Optional[int] = None


# ---- shared helpers --------------------------------------------------------

def parse_args(raw: str) -> Optional[Dict[str, Any]]:
    """Parse tool arguments, repairing only what is unambiguous: code fences, trailing commas, raw newlines."""
    text = (raw or "").strip() or "{}"
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    for candidate in (text, re.sub(r",\s*([}\]])", r"\1", text)):
        try:
            value = json.loads(candidate, strict=False)
        except ValueError:
            continue
        if isinstance(value, str):  # double-encoded
            try:
                value = json.loads(value, strict=False)
            except ValueError:
                return None
        return value if isinstance(value, dict) else None
    return None


def rescue_tool_calls(text: str, names: set) -> tuple:
    """Smaller models often write a tool call as text. Returns (calls, text without them)."""
    calls, cut = [], []
    decoder = json.JSONDecoder(strict=False)
    pos = 0
    while (start := text.find("{", pos)) != -1:
        try:
            obj, length = decoder.raw_decode(text[start:])
        except ValueError:
            pos = start + 1
            continue
        end = pos = start + length
        if isinstance(obj, dict) and isinstance(obj.get("function"), dict):
            obj = obj["function"]
        name = obj.get("name") or obj.get("tool") if isinstance(obj, dict) else None
        args = next((obj[k] for k in ("arguments", "parameters", "args", "input") if k in obj), None) if name else None
        if isinstance(args, str):
            args = parse_args(args)
        if name in names and isinstance(args, dict):
            calls.append(ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=name, args=args, raw=json.dumps(args)))
            cut.append((start, end))
    for start, end in reversed(cut):
        text = text[:start] + text[end:]
    if calls:
        text = re.sub(r"```(?:json|tool_call|tool)?\s*```|</?tool_call>", "", text).strip()
    return calls, text


_CONTEXT = re.compile(r"context.{0,12}(length|window|size)|maximum context|too many (input )?tokens|prompt is too long"
                      r"|input is too long|exceeds? the (available )?context|reduce the length", re.I)
_NO_TOOLS = re.compile(r"(does not|doesn't|not) support.{0,20}(tool|function)|tool.{0,30}(not supported|unsupported)", re.I)
_RESPONSES_ONLY = re.compile(r"v1/responses|not a chat model|only supported in.{0,20}responses", re.I)

TEXT_TOOLS = """

# Calling tools
This model has no built-in tool calling, so write calls as text. To call a tool, end your reply with one or more blocks:

```tool_call
{"name": "read_file", "arguments": {"path": "src/app.py"}}
```

Results arrive in the next message. Never write a result yourself. Tools:
"""


def _message(e: Exception) -> str:
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        inner = body.get("error", body)
        if isinstance(inner, dict) and inner.get("message"):
            return str(inner["message"])[:600]
    return str(getattr(e, "message", None) or e)[:600]


def _translate(e: Exception, sdk) -> LLMError:
    msg = _message(e)
    if isinstance(e, sdk.AuthenticationError):
        return LLMError("auth", "The provider rejected this API key.")
    if isinstance(e, sdk.PermissionDeniedError):
        return LLMError("auth", f"This key is not allowed to do that: {msg}")
    if isinstance(e, sdk.RateLimitError):
        return LLMError("rate_limit", f"Rate limit or quota reached: {msg}")
    if isinstance(e, sdk.NotFoundError):
        return LLMError("not_found", f"Model or endpoint not found: {msg}")
    if isinstance(e, sdk.APITimeoutError):
        return LLMError("network", "The provider took too long to answer.")
    if isinstance(e, sdk.APIConnectionError):
        return LLMError("network", "Could not reach the provider. Check the URL and that the server is running.")
    if isinstance(e, sdk.APIStatusError):
        if e.status_code in (400, 413, 422) and _CONTEXT.search(msg):
            return LLMError("context", msg)
        return LLMError("server" if e.status_code >= 500 else "bad_request", msg)
    return LLMError("server", msg)


# ---- client ----------------------------------------------------------------

@dataclass(frozen=True)
class Dialect:
    """What the engine must know about a provider beyond its address."""
    id: str
    api: str  # openai, anthropic or ollama
    default_context: int = 128_000
    echo_reasoning: bool = False  # wants its reasoning_content sent back with tool calls


def dialect(connection: Connection) -> Dialect:
    if connection.kind == "anthropic":
        return Dialect("anthropic", "anthropic", 200_000)
    if connection.provider == "custom" or connection.provider == "server" and connection.base_url:
        # Through its OpenAI-style address, Ollama cuts long prompts to 4,096 tokens without saying so. Its own API does not.
        if urlsplit(connection.base_url).port == 11434:
            return Dialect("ollama", "ollama", 16_384)
        return Dialect("custom", "openai", 32_768)
    if connection.provider == "server":
        return Dialect("openai", "openai")
    return Dialect(connection.provider, "openai", 1_000_000 if connection.provider == "gemini" else 128_000, connection.provider == "deepseek")


class LLMClient:
    """Calls one model with one user's key."""

    def __init__(self, connection: Connection, context: Optional[int] = None):
        self.validate: Optional[Callable[[], None]] = None
        self.connection = connection
        self.provider = dialect(connection)
        api_key, model, url = connection.api_key, connection.model, connection.base_url
        self.model = model
        self.context = context or self.provider.default_context
        # Redirects stay off so a custom endpoint cannot bounce us to an address that was not checked.
        if self.provider.api == "anthropic":
            self._sdk = anthropic
            self._client = anthropic.AsyncAnthropic(
                api_key=api_key, base_url=url, max_retries=3,
                http_client=anthropic.DefaultAsyncHttpxClient(follow_redirects=False))
        else:
            self._sdk = openai
            self._client = openai.AsyncOpenAI(
                api_key=api_key or "not-needed", base_url=url, max_retries=3, timeout=300,
                http_client=openai.DefaultAsyncHttpxClient(follow_redirects=False))
        self._drop: set = set()     # optional parameters this model refused
        self.text_tools = False     # model has no native tool calling
        self._responses = False     # OpenAI model that only exists on the Responses API

    async def close(self) -> None:
        await self._client.close()

    async def learn_context(self) -> None:
        """Ask the provider how long this model's context is, where it says so. Guessing low wastes room, guessing high fails."""
        try:
            known = await asyncio.wait_for(self.list_models(), 8)
        except (LLMError, asyncio.TimeoutError, ValueError, TypeError):
            return
        size = next((m.context for m in known if m.id == self.model and m.context), None)
        if size and self.provider.api != "ollama":  # there it is what the model could do, not what the machine loads
            self.context = size

    async def list_models(self) -> List[ModelInfo]:
        if self.validate:
            self.validate()
        skip = re.compile(r"embed|whisper|tts|dall-e|moderation|rerank|transcri|image|audio|realtime|speech|veo|imagen|sora", re.I)
        out = []
        try:
            async for m in self._client.models.list():
                mid = m.id.removeprefix("models/")
                if skip.search(mid):
                    continue
                extra = m.model_dump()
                ctx = next((extra[k] for k in ("max_input_tokens", "context_length", "context_window", "max_model_len",
                                               "max_context_length") if isinstance(extra.get(k), int)), None)
                out.append(ModelInfo(id=mid, name=extra.get("display_name") or extra.get("name") or mid, context=ctx))
        except (openai.APIError, anthropic.APIError) as e:
            raise _translate(e, self._sdk) from e
        return out

    async def complete(self, system: str, history: List[dict], tools: Optional[List[dict]] = None, on_text: OnText = None) -> Reply:
        """One model turn. Adjusts to what the model supports, then retries transient stream failures."""
        if self.connection.provider == "custom":  # checked at every use: names can change where they point
            try:
                await check_url(self.connection.base_url, self.connection.allow_private)
            except SDLCError as e:
                raise LLMError("bad_request", str(e)) from e
        tools = tools or []
        attempts = 0
        while True:
            if self.validate:
                self.validate()
            try:
                if self.provider.api == "anthropic":
                    reply = await self._anthropic(system, history, tools, on_text)
                elif self.provider.api == "ollama":
                    reply = await self._ollama(system, history, tools, on_text)
                elif self._responses:
                    reply = await self._openai_responses(system, history, tools, on_text)
                else:
                    reply = await self._openai_chat(system, history, tools, on_text)
                break
            except (openai.APIError, anthropic.APIError) as e:
                if self._adapt(e, bool(tools)):
                    continue
                err = _translate(e, self._sdk)
                attempts += 1
                if err.kind not in ("network", "server") or attempts > 2:
                    raise err from e
                await asyncio.sleep(2 ** attempts)
            except LLMError as e:  # raised directly by the adapters that have no SDK behind them
                attempts += 1
                if e.kind not in ("network", "server") or attempts > 2:
                    raise
                await asyncio.sleep(2 ** attempts)
            except ValueError as e:  # the Anthropic SDK could not parse a streamed tool input at all
                attempts += 1
                if attempts > 2:
                    raise LLMError("server", f"The model kept sending unreadable tool input: {e}") from e
        # Small models write calls as text, sometimes next to a real one. The text comes first in the reply, so it runs first.
        mixed = reply.tool_calls and self.provider.id not in ("anthropic", "openai", "gemini")
        if tools and (mixed or not reply.tool_calls) and reply.stop != "length":
            found, text = rescue_tool_calls(reply.text, {t["name"] for t in tools})
            found = [c for c in found if (c.name, c.args) not in [(n.name, n.args) for n in reply.tool_calls]]
            if found:
                reply.tool_calls, reply.text = found + reply.tool_calls, text
                reply.stop, reply.native = "tools", None
        return reply

    def _adapt(self, e: Exception, has_tools: bool) -> bool:
        """True when the request failed over something optional and can be retried without it."""
        if not isinstance(e, (openai.APIStatusError, anthropic.APIStatusError)) or e.status_code not in (400, 404, 422):
            return False
        msg = _message(e)
        if self.provider.id == "openai" and not self._responses and _RESPONSES_ONLY.search(msg):
            self._responses = True
            return True
        if has_tools and self._sdk is openai and not self.text_tools and _NO_TOOLS.search(msg):
            self.text_tools = True
            return True
        for param, pattern in (("thinking", r"thinking|adaptive"), ("stream_options", r"stream_options"),
                               ("eager_input_streaming", r"eager_input_streaming"), ("cache_control", r"cache_control"),
                               ("include", r"encrypted")):
            if param not in self._drop and re.search(pattern, msg, re.I):
                self._drop.add(param)
                return True
        return False

    # -- Anthropic ----------------------------------------------------------

    async def _anthropic(self, system, history, tools, on_text) -> Reply:
        messages = []
        for m in history:
            if m["role"] == "user":
                messages.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                r: Reply = m["reply"]
                if r.native_api == "anthropic" and r.native:
                    content = r.native
                else:
                    content = [{"type": "text", "text": r.text}] if r.text else []
                    content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.args or {}} for c in r.tool_calls]
                messages.append({"role": "assistant", "content": content or [{"type": "text", "text": "(no reply)"}]})
            else:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": x["id"], "content": x["content"] or "(empty)", "is_error": x["is_error"]}
                    for x in m["results"]]})
        kwargs: Dict[str, Any] = {"model": self.model, "max_tokens": 64_000, "system": system, "messages": messages}
        if "cache_control" not in self._drop:
            kwargs["cache_control"] = {"type": "ephemeral"}
        if "thinking" not in self._drop:
            kwargs["thinking"] = {"type": "adaptive", "display": "summarized"}
        if tools:
            eager = {} if "eager_input_streaming" in self._drop else {"eager_input_streaming": True}
            kwargs["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"], **eager}
                               for t in tools]
        try:
            async with self._client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "content_block_delta" and on_text:
                        if event.delta.type == "text_delta":
                            await on_text("text", event.delta.text)
                        elif event.delta.type == "thinking_delta":
                            await on_text("reasoning", event.delta.thinking)
                msg = await stream.get_final_message()
        except anthropic.BadRequestError as e:
            # Older models cap output below 64k and say so.
            cap = re.search(r"max_tokens: \d+ > (\d+)", _message(e))
            if not cap:
                raise
            kwargs["max_tokens"] = int(cap.group(1))
            async with self._client.messages.stream(**kwargs) as stream:
                msg = await stream.get_final_message()
        if msg.stop_reason == "refusal":
            raise LLMError("refusal", "The model declined this request. Rephrase it or choose another model.")
        u = msg.usage
        cached = u.cache_read_input_tokens or 0
        reply = Reply(
            text="".join(b.text for b in msg.content if b.type == "text"),
            reasoning="\n".join(b.thinking for b in msg.content if b.type == "thinking" and b.thinking),
            stop={"tool_use": "tools", "max_tokens": "length"}.get(msg.stop_reason, "end"),
            usage=Usage(u.input_tokens + cached + (u.cache_creation_input_tokens or 0), cached, u.output_tokens),
            model=msg.model, native=msg.content, native_api="anthropic")
        for b in msg.content:
            if b.type == "tool_use":
                args = b.input if isinstance(b.input, dict) else None
                reply.tool_calls.append(ToolCall(b.id, b.name, args, json.dumps(b.input)))
        return reply

    # -- OpenAI-compatible chat completions ---------------------------------

    def _chat_messages(self, system, history, tools) -> List[dict]:
        if self.text_tools and tools:
            system += TEXT_TOOLS + "\n".join(
                f"- {t['name']}: {t['description']}\n  arguments: {json.dumps(t['parameters']['properties'])}"
                f" required: {t['parameters'].get('required', [])}" for t in tools)
        out: List[dict] = [{"role": "system", "content": system}]
        for m in history:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                r: Reply = m["reply"]
                if self.text_tools:
                    calls = "".join(f"\n```tool_call\n{json.dumps({'name': c.name, 'arguments': c.args or {}})}\n```" for c in r.tool_calls)
                    out.append({"role": "assistant", "content": (r.text + calls) or "(no reply)"})
                    continue
                msg: dict = {"role": "assistant", "content": r.text or (None if r.tool_calls else "(no reply)")}
                if r.tool_calls:
                    msg["tool_calls"] = [{
                        "id": c.id, "type": "function", **c.extra,
                        "function": {"name": c.name, "arguments": json.dumps(c.args or {})}} for c in r.tool_calls]
                if self.provider.echo_reasoning and r.tool_calls and r.reasoning:
                    msg["reasoning_content"] = r.reasoning
                out.append(msg)
            elif self.text_tools:
                out.append({"role": "user", "content": "\n\n".join(
                    f"Result of {x['name']}{' (error)' if x['is_error'] else ''}:\n{x['content']}" for x in m["results"])})
            else:
                out += [{"role": "tool", "tool_call_id": x["id"], "content": x["content"] or "(empty)"} for x in m["results"]]
        return out

    async def _openai_chat(self, system, history, tools, on_text) -> Reply:
        kwargs: Dict[str, Any] = {"model": self.model, "messages": self._chat_messages(system, history, tools), "stream": True}
        if "stream_options" not in self._drop:
            kwargs["stream_options"] = {"include_usage": True}
        if tools and not self.text_tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]
        reply, parts, finish = Reply(model=self.model), {}, None
        stream = await self._client.chat.completions.create(**kwargs)
        async with stream:
            async for chunk in stream:
                if chunk.usage:
                    details = chunk.usage.prompt_tokens_details
                    reply.usage = Usage(chunk.usage.prompt_tokens or 0, (details.cached_tokens or 0) if details else 0,
                                        chunk.usage.completion_tokens or 0)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish = choice.finish_reason or finish
                delta = choice.delta
                if delta is None:
                    continue
                if delta.content:
                    reply.text += delta.content
                    if on_text:
                        await on_text("text", delta.content)
                extra = delta.model_extra or {}
                thought = extra.get("reasoning_content") or extra.get("reasoning")
                if isinstance(thought, str) and thought:
                    reply.reasoning += thought
                    if on_text:
                        await on_text("reasoning", thought)
                for tc in delta.tool_calls or []:
                    # Some servers restart the index at 0 for every call and only the id differs.
                    key = tc.index if tc.index is not None else len(parts)
                    if tc.id and key in parts and parts[key]["id"] not in ("", tc.id):
                        key = max(parts) + 1
                    elif not tc.id and key in parts and max(parts) > key and tc.index == 0:
                        key = max(parts)
                    p = parts.setdefault(key, {"id": "", "name": "", "args": "", "extra": {}})
                    p["id"] = tc.id or p["id"]
                    if tc.function:
                        p["name"] = p["name"] or (tc.function.name or "")
                        p["args"] += tc.function.arguments or ""
                    p["extra"].update(tc.model_extra or {})  # Gemini thought signatures live here
        for p in parts.values():
            if p["name"]:
                reply.tool_calls.append(ToolCall(p["id"] or f"call_{uuid.uuid4().hex[:12]}", p["name"], parse_args(p["args"]), p["args"], p["extra"]))
        if finish == "content_filter" and not reply.text and not reply.tool_calls:
            raise LLMError("refusal", "The provider's content filter blocked this reply.")
        reply.stop = "length" if finish == "length" else "tools" if reply.tool_calls else "end"
        inline = re.match(r"\s*<think>([\s\S]*?)</think>\s*", reply.text)
        if inline:
            reply.reasoning, reply.text = reply.reasoning or inline.group(1).strip(), reply.text[inline.end():]
        return reply

    # -- Ollama --------------------------------------------------------------

    async def _ollama(self, system, history, tools, on_text) -> Reply:
        """Ollama's own API. Its OpenAI-style one cannot set the context window: it loads the model with a small
        default and silently drops whatever does not fit."""
        messages = self._chat_messages(system, history, tools)
        names = {x["id"]: x["name"] for m in history if m["role"] == "tool" for x in m["results"]}
        for m in messages:
            m["content"] = m.get("content") or ""
            for c in m.get("tool_calls", []):
                c["function"] = {"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"])}
            if m["role"] == "tool":
                m["tool_name"] = names[m.pop("tool_call_id")]
        body: Dict[str, Any] = {"model": self.model, "messages": messages, "stream": True, "keep_alive": "15m",
                                "options": {"num_ctx": self.context}}
        if tools and not self.text_tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        root = str(self._client.base_url).rstrip("/").removesuffix("/v1")
        reply = Reply(model=self.model)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10), follow_redirects=False) as http, \
                    http.stream("POST", f"{root}/api/chat", json=body) as r:
                if r.status_code != 200:
                    raw = (await r.aread()).decode("utf-8", "replace")
                    try:
                        msg = str(json.loads(raw).get("error", raw))[:600]
                    except ValueError:
                        msg = raw[:600]
                    if tools and not self.text_tools and _NO_TOOLS.search(msg):
                        self.text_tools = True
                        return await self._ollama(system, history, tools, on_text)
                    raise LLMError("not_found" if r.status_code == 404 else "server" if r.status_code >= 500 else "bad_request", msg)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if part.get("error"):
                        raise LLMError("server", str(part["error"])[:600])
                    m = part.get("message") or {}
                    for channel, text in (("text", m.get("content")), ("reasoning", m.get("thinking"))):
                        if text:
                            if channel == "text":
                                reply.text += text
                            else:
                                reply.reasoning += text
                            if on_text:
                                await on_text(channel, text)
                    for c in m.get("tool_calls") or []:
                        args = c["function"].get("arguments")
                        args = parse_args(args) if isinstance(args, str) else args
                        reply.tool_calls.append(ToolCall(f"call_{uuid.uuid4().hex[:12]}", c["function"]["name"], args, json.dumps(args)))
                    if part.get("done"):
                        reply.usage = Usage(part.get("prompt_eval_count") or 0, 0, part.get("eval_count") or 0)
                        reply.stop = "length" if part.get("done_reason") == "length" else "end"
        except httpx.HTTPError as e:
            raise LLMError("network", "Could not reach Ollama. Check that it is running.") from e
        if reply.stop != "length" and reply.tool_calls:
            reply.stop = "tools"
        return reply

    # -- OpenAI Responses (models that are not on chat completions) ----------

    async def _openai_responses(self, system, history, tools, on_text) -> Reply:
        items: List[Any] = []
        for m in history:
            if m["role"] == "user":
                items.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                r: Reply = m["reply"]
                if r.native_api == "responses" and r.native:
                    items += r.native
                else:
                    if r.text:
                        items.append({"role": "assistant", "content": r.text})
                    items += [{"type": "function_call", "call_id": c.id, "name": c.name, "arguments": json.dumps(c.args or {})}
                              for c in r.tool_calls]
            else:
                items += [{"type": "function_call_output", "call_id": x["id"], "output": x["content"]} for x in m["results"]]
        kwargs: Dict[str, Any] = {"model": self.model, "instructions": system, "input": items, "store": False, "stream": True}
        if "include" not in self._drop:
            kwargs["include"] = ["reasoning.encrypted_content"]
        if tools:
            kwargs["tools"] = [{"type": "function", "strict": False, **t} for t in tools]
        final = None
        async with await self._client.responses.create(**kwargs) as stream:
            async for event in stream:
                if event.type == "response.output_text.delta" and on_text:
                    await on_text("text", event.delta)
                elif event.type in ("response.completed", "response.incomplete"):
                    final = event.response
                elif event.type == "response.failed":
                    raise LLMError("server", event.response.error.message if event.response.error else "The provider failed")
        if final is None:
            raise LLMError("network", "The provider closed the stream early")
        native = [o.model_dump(exclude_none=True) for o in final.output]
        native = [o for o in native if o["type"] != "reasoning" or o.get("encrypted_content")]
        reply = Reply(text=final.output_text, model=final.model, native=native, native_api="responses")
        if final.usage:
            reply.usage = Usage(final.usage.input_tokens, final.usage.input_tokens_details.cached_tokens, final.usage.output_tokens)
        for o in final.output:
            if o.type == "function_call":
                reply.tool_calls.append(ToolCall(o.call_id, o.name, parse_args(o.arguments), o.arguments))
        cut = final.incomplete_details and final.incomplete_details.reason == "max_output_tokens"
        reply.stop = "length" if cut else "tools" if reply.tool_calls else "end"
        return reply
