"""Model access.

One client for any OpenAI-compatible endpoint. It adapts when a server rejects an
optional parameter, turns malformed JSON or schema violations into a follow-up
message the model can act on, and records every call (tokens and latency).
"""

import json
import re
import time
from typing import Callable, Dict, List, Optional, Type, TypeVar

import openai
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.errors import SDLCError, UpstreamError
from app.utils.logger import logger

T = TypeVar("T", bound=BaseModel)
MAX_ATTEMPTS = 3


class ContextTooLongError(UpstreamError):
    """The prompt does not fit the model's context window."""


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


class LLMClient:
    def __init__(
        self,
        settings: Settings,
        model: Optional[str] = None,
        on_call: Optional[Callable[[dict], None]] = None,
    ):
        self.model = model or settings.openai_model
        self.max_output_tokens = settings.llm_max_output_tokens
        self.on_call = on_call or (lambda call: None)
        self._options: Dict[str, object] = {
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": self.max_output_tokens,
        }
        self._client = openai.AsyncOpenAI(
            api_key=settings.openai_api_key or "not-needed",
            base_url=settings.openai_base_url or None,
            timeout=settings.llm_timeout_seconds,
            max_retries=2,
        )

    async def close(self) -> None:
        await self._client.close()

    async def ask(
        self,
        agent: str,
        system: str,
        user: str,
        schema: Type[T],
        check: Optional[Callable[[T], None]] = None,
    ) -> T:
        """Ask for `schema`. `check` may raise ValueError to reject a valid-looking reply."""
        system = f"{system}\n\nReply with one JSON object matching this JSON Schema:\n" + json.dumps(
            schema.model_json_schema()
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        problem = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            text, truncated = await self._complete(agent, attempt, messages)
            try:
                if truncated:
                    raise ValueError(
                        f"reply was cut off at {self.max_output_tokens} output tokens; answer more briefly"
                    )
                result = schema.model_validate(extract_json(text))
                if check:
                    check(result)
                return result
            except (ValidationError, ValueError) as exc:
                problem = str(exc)
                logger.warning(f"{agent}: reply {attempt}/{MAX_ATTEMPTS} rejected: {problem[:300]}")
                messages = messages[:2] + [
                    {"role": "assistant", "content": text or "(empty)"},
                    {
                        "role": "user",
                        "content": f"That reply was rejected:\n{problem[:4000]}\n\n"
                        "Send the complete corrected JSON object and nothing else.",
                    },
                ]
        raise SDLCError(f"{agent}: no usable reply after {MAX_ATTEMPTS} attempts. Last problem: {problem[:1000]}")

    async def _complete(self, agent: str, attempt: int, messages: List[dict]):
        started = time.monotonic()
        try:
            response = await self._create(messages)
        except openai.AuthenticationError as exc:
            raise UpstreamError("The model provider rejected the API key. Check OPENAI_API_KEY.") from exc
        except openai.NotFoundError as exc:
            raise UpstreamError(f"The model provider does not know model '{self.model}'.") from exc
        except openai.APIError as exc:
            raise UpstreamError(f"Model request failed: {exc}") from exc
        if not response.choices:
            raise UpstreamError("The model provider returned no choices.")
        choice, usage = response.choices[0], response.usage
        self.on_call(
            {
                "agent": agent,
                "attempt": attempt,
                "model": response.model or self.model,
                "input_tokens": usage.prompt_tokens if usage else None,
                "output_tokens": usage.completion_tokens if usage else None,
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )
        if choice.message.refusal:
            raise UpstreamError(f"The model declined the request: {choice.message.refusal}")
        return choice.message.content or "", choice.finish_reason == "length"

    async def _create(self, messages: List[dict]):
        """Send the request, dropping optional parameters this model or server rejects."""
        while True:
            try:
                return await self._client.chat.completions.create(
                    model=self.model, messages=messages, **self._options
                )
            except (openai.BadRequestError, openai.UnprocessableEntityError) as exc:
                message = str(exc)
                if "context_length" in message or "context length" in message or "context window" in message:
                    raise ContextTooLongError("The prompt does not fit this model's context window.") from exc
                rejected = next((name for name in self._options if name in message), None)
                if rejected is None:
                    raise
                value = self._options.pop(rejected)
                if rejected == "max_completion_tokens":
                    self._options["max_tokens"] = value  # the older name
                logger.info(f"{self.model} rejected '{rejected}', retrying without it")
