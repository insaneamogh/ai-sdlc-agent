"""One conversation, two wire formats: OpenAI chat completions and Anthropic messages.

A conversation is append-only. Providers cache the unchanged prefix, and Claude rejects
its own earlier reasoning when anything before it was edited.
"""

import json
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import anthropic
import openai

from app.errors import UpstreamError
from app.llm.providers import Connection
from app.utils.logger import logger

EMPTY = "(empty reply)"


class ContextTooLongError(UpstreamError):
    """The prompt does not fit the model's context window."""


class ToolsUnsupportedError(UpstreamError):
    """This model or server cannot call tools."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Optional[dict]  # None when the model wrote invalid JSON


@dataclass
class ToolResult:
    call: ToolCall
    content: str
    failed: bool = False


@dataclass
class Reply:
    text: str
    calls: List[ToolCall]
    truncated: bool
    model: str
    input_tokens: Optional[int] = None  # all input, including what came from the cache
    cached_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


@dataclass
class Conversation:
    system: str
    tools: List[dict]  # name, description, parameters
    json_only: bool
    messages: List[dict] = field(default_factory=list)


class Backend:
    """Shared request handling. Options a model or server rejects are dropped for good."""

    sdk: Any

    def __init__(self, connection: Connection, options: Dict[str, Any]):
        self.connection = connection
        self.options = options

    async def close(self) -> None:
        await self.client.close()

    async def models(self) -> List[str]:
        """Ids of the models this key can use. Empty when the server has no such list."""
        with self._readable_errors():
            try:
                return await self._models()
            except self.sdk.NotFoundError:
                return []

    async def probe(self) -> None:
        """Prove that the key and model work, with the smallest useful request."""
        conversation = Conversation("Answer with one word.", [], json_only=False)
        self.add_user(conversation, "Say OK.")
        await self.send(conversation)

    async def send(self, conversation: Conversation) -> Reply:
        sdk = self.sdk
        with self._readable_errors():
            while True:
                try:
                    return await self._send(conversation)
                except (sdk.BadRequestError, sdk.UnprocessableEntityError, sdk.NotFoundError) as exc:
                    self._adapt(exc, conversation)

    @contextmanager
    def _readable_errors(self):
        sdk = self.sdk
        try:
            yield
        except (sdk.AuthenticationError, sdk.PermissionDeniedError) as exc:
            raise UpstreamError("The model provider rejected the API key. Check it in Settings.") from exc
        except sdk.NotFoundError as exc:
            raise UpstreamError(f"The model provider does not know model '{self.connection.model}'.") from exc
        except sdk.RateLimitError as exc:
            raise UpstreamError(f"The model provider's rate limit or quota is used up: {self._message(exc)}") from exc
        except sdk.APITimeoutError as exc:
            raise UpstreamError("The model did not answer in time.") from exc
        except sdk.APIConnectionError as exc:
            raise UpstreamError(f"Could not reach the model provider: {exc}") from exc
        except sdk.APIError as exc:
            raise UpstreamError(f"Model request failed: {self._message(exc)}") from exc

    @staticmethod
    def _message(exc) -> str:
        return str(getattr(exc, "message", exc))[:500]

    def _adapt(self, exc: Exception, conversation: Conversation) -> None:
        """Make the next attempt acceptable, or raise."""
        message = str(exc).lower()
        if any(
            text in message for text in ("context_length", "context length", "context window", "prompt is too long")
        ):
            raise ContextTooLongError("The prompt does not fit this model's context window.") from exc
        rejected = next(
            (name for name in self.options if any(m in message for m in self.markers.get(name, (name,)))), None
        )
        if rejected:
            value = self.options.pop(rejected)
            if rejected == "max_completion_tokens":
                self.options["max_tokens"] = value  # the older name
            logger.info(f"{self.connection.model} rejected '{rejected}', retrying without it")
            return
        if conversation.tools and len(conversation.messages) == 1 and "tool" in message:
            raise ToolsUnsupportedError(f"{self.connection.model} cannot use tools.") from exc
        raise exc


# Models that OpenAI-compatible lists include but that cannot hold a conversation.
_NOT_CHAT = re.compile(
    r"embed|whisper|tts|dall-e|image|audio|realtime|moderation|transcribe|rerank|guard|sora|veo|imagen", re.I
)


class OpenAIBackend(Backend):
    sdk = openai
    markers: Dict[str, tuple] = {}

    def __init__(self, connection: Connection, timeout: float, max_output_tokens: int):
        super().__init__(
            connection,
            {"temperature": 0, "response_format": {"type": "json_object"}, "max_completion_tokens": max_output_tokens},
        )
        self.client = openai.AsyncOpenAI(
            api_key=connection.api_key or "not-needed",
            base_url=connection.base_url or None,
            timeout=timeout,
            max_retries=4,
            # A redirect could lead somewhere the address check has not seen.
            http_client=openai.DefaultAsyncHttpxClient(follow_redirects=False),
        )

    async def _models(self) -> List[str]:
        # Not models.list(): some servers answer with a bare array.
        found = await self.client.get("/models", cast_to=object)
        items = found.get("data") or [] if isinstance(found, dict) else found
        items = sorted(items, key=lambda m: -(m.get("created") or 0))
        return [m["id"].removeprefix("models/") for m in items if not _NOT_CHAT.search(m["id"])]

    def add_user(self, conversation: Conversation, text: str) -> None:
        conversation.messages.append({"role": "user", "content": text})

    def add_results(self, conversation: Conversation, results: List[ToolResult]) -> None:
        for result in results:
            conversation.messages.append({"role": "tool", "tool_call_id": result.call.id, "content": result.content})

    async def _send(self, conversation: Conversation) -> Reply:
        options = dict(self.options)
        if conversation.tools:
            options["tools"] = [{"type": "function", "function": tool} for tool in conversation.tools]
            options.pop("response_format", None)  # several servers refuse the two together
        elif not conversation.json_only:
            options.pop("response_format", None)
        response = await self.client.chat.completions.create(
            model=self.connection.model,
            messages=[{"role": "system", "content": conversation.system}, *conversation.messages],
            **options,
        )
        if not response.choices:
            raise UpstreamError("The model provider returned no choices.")
        choice, usage = response.choices[0], response.usage
        message = choice.message
        if message.refusal:
            raise UpstreamError(f"The model declined the request: {message.refusal}")
        calls = []
        for call in message.tool_calls or []:
            if call.type != "function":
                continue
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = None
            calls.append(ToolCall(call.id, call.function.name, arguments if isinstance(arguments, dict) else None))
        # Extra fields matter: some providers sign their reasoning and want it back.
        kept = message.model_dump(exclude_none=True, exclude={"audio", "annotations", "refusal"})
        if not kept.get("content") and not kept.get("tool_calls"):
            kept["content"] = EMPTY
        conversation.messages.append(kept)
        details = usage and usage.prompt_tokens_details
        return Reply(
            text=message.content or "",
            calls=calls,
            truncated=choice.finish_reason == "length",
            model=response.model or self.connection.model,
            input_tokens=usage.prompt_tokens if usage else None,
            cached_tokens=details.cached_tokens if details else None,
            output_tokens=usage.completion_tokens if usage else None,
        )


class AnthropicBackend(Backend):
    sdk = anthropic
    # What an error says when it is about the option.
    markers = {
        "output_config": ("output_config", "effort"),
        "cache_control": ("cache_control",),
        "thinking": ("thinking",),
    }

    def __init__(self, connection: Connection, timeout: float, max_output_tokens: int):
        super().__init__(
            connection,
            {
                "thinking": {"type": "adaptive"},
                "output_config": {"effort": "medium"},
                "cache_control": {"type": "ephemeral"},
            },
        )
        self.max_output_tokens = max(max_output_tokens, 32_000)  # reasoning counts as output
        self.client = anthropic.AsyncAnthropic(
            api_key=connection.api_key,
            auth_token=None,
            base_url=connection.base_url,
            timeout=timeout,
            max_retries=4,
            http_client=anthropic.DefaultAsyncHttpxClient(follow_redirects=False),
        )

    async def _models(self) -> List[str]:
        return [model.id async for model in self.client.models.list()]

    def add_user(self, conversation: Conversation, text: str) -> None:
        conversation.messages.append({"role": "user", "content": text})

    def add_results(self, conversation: Conversation, results: List[ToolResult]) -> None:
        blocks = [
            {"type": "tool_result", "tool_use_id": r.call.id, "content": r.content, "is_error": r.failed}
            for r in results
        ]
        conversation.messages.append({"role": "user", "content": blocks})

    async def _send(self, conversation: Conversation) -> Reply:
        options = dict(self.options)
        if conversation.tools:
            options["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in conversation.tools
            ]
        async with self.client.messages.stream(
            model=self.connection.model,
            max_tokens=self.max_output_tokens,
            system=conversation.system,
            messages=conversation.messages,
            **options,
        ) as stream:
            message = await stream.get_final_message()
        if message.stop_reason == "refusal":
            raise UpstreamError("The model declined the request for safety reasons.")
        if message.stop_reason == "model_context_window_exceeded":
            raise ContextTooLongError("The conversation does not fit this model's context window.")
        content = message.content or [{"type": "text", "text": EMPTY}]
        conversation.messages.append({"role": "assistant", "content": content})
        usage = message.usage
        cached = usage.cache_read_input_tokens or 0
        return Reply(
            text="".join(b.text for b in message.content if b.type == "text"),
            calls=[
                ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None)
                for b in message.content
                if b.type == "tool_use"
            ],
            truncated=message.stop_reason == "max_tokens",
            model=message.model,
            input_tokens=usage.input_tokens + cached + (usage.cache_creation_input_tokens or 0),
            cached_tokens=cached,
            output_tokens=usage.output_tokens,
        )


def make_backend(connection: Connection, timeout: float, max_output_tokens: int) -> Backend:
    kind = AnthropicBackend if connection.kind == "anthropic" else OpenAIBackend
    return kind(connection, timeout, max_output_tokens)
