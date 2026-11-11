"""Gemini text generation via Google's OpenAI-compatible endpoint."""
from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from openai import AsyncOpenAI, OpenAI

from app.core.config import settings
from app.core.request_deadline import remaining_seconds
from app.llm.base import BaseLLMClient
from app.llm.deepseek_client import NormalizedProviderError, ProviderPayloadError, normalize_provider_error

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class GeminiClient(BaseLLMClient):
    def __init__(self) -> None:
        if not settings.gemini_api_key or not settings.gemini_api_key.strip():
            raise ValueError("GEMINI_API_KEY is not set. Add it to the backend runtime configuration.")
        self._key = settings.gemini_api_key.strip()
        self._model = settings.gemini_model
        self._max_tokens = settings.gemini_max_completion_tokens

    def _options(self, model: str | None, temperature: float) -> dict[str, Any]:
        return {
            "model": model or self._model,
            "temperature": temperature,
            "max_completion_tokens": self._max_tokens,
            "reasoning_effort": "low",
        }

    def _connection(self, timeout: float) -> dict[str, Any]:
        return {"api_key": self._key, "base_url": GEMINI_BASE_URL, "timeout": timeout, "max_retries": 0}

    @staticmethod
    def _answer(response: Any) -> str:
        choice = response.choices[0] if response.choices else None
        content = choice.message.content if choice else None
        if not choice or choice.finish_reason not in (None, "stop") or not isinstance(content, str) or not content.strip():
            raise ProviderPayloadError("Gemini response is empty, incomplete, or blocked")
        return content

    def chat(self, messages: list[dict], *, temperature: float = 0.3, model: str | None = None) -> str:
        try:
            with OpenAI(**self._connection(30.0)) as client:
                response = client.chat.completions.create(messages=messages, **self._options(model, temperature))
                return self._answer(response)
        except Exception as exc:
            raise NormalizedProviderError(normalize_provider_error(exc)) from None

    async def achat_flash(self, messages: list[dict], *, temperature: float = 0.3, model: str | None = None) -> str:
        try:
            async with AsyncOpenAI(**self._connection(remaining_seconds(30.0))) as client:
                response = await client.chat.completions.create(messages=messages, **self._options(model, temperature))
                return self._answer(response)
        except Exception as exc:
            raise NormalizedProviderError(normalize_provider_error(exc)) from None

    async def async_stream_chat(
        self, messages: list[dict], *, temperature: float = 0.3, model: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        return self._stream(messages, model=model, temperature=temperature)

    async def _stream(
        self, messages: list[dict], *, temperature: float, model: str | None,
    ) -> AsyncGenerator[dict, None]:
        try:
            async with AsyncOpenAI(**self._connection(remaining_seconds(30.0))) as client:
                stream = await client.chat.completions.create(
                    messages=messages, stream=True, **self._options(model, temperature),
                )
                async with stream:
                    has_text = stopped = False
                    async for chunk in stream:
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        if choice.finish_reason not in (None, "stop"):
                            raise ProviderPayloadError("Gemini stream ended without a complete answer")
                        stopped = stopped or choice.finish_reason == "stop"
                        content = choice.delta.content
                        if isinstance(content, str) and content:
                            has_text = has_text or bool(content.strip())
                            yield {"type": "answer", "content": content}
                    if not has_text or not stopped:
                        raise ProviderPayloadError("Gemini stream ended without a complete answer")
        except Exception as exc:
            error = NormalizedProviderError(normalize_provider_error(exc))
            yield {"type": "error", "content": str(error), "provider_error": error.record.to_dict()}
