"""Gemini text generation via Google's OpenAI-compatible endpoint."""
from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime, timezone
import hashlib
import logging
import re
from typing import Any

from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.request_deadline import remaining_seconds
from app.llm.base import BaseLLMClient
from app.llm.deepseek_client import NormalizedProviderError, ProviderPayloadError, normalize_provider_error

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
ANALYSIS_ADAPTER_VERSION = "gemini-json-schema-envelope-v3-wire-projection"
log = logging.getLogger(__name__)


def analysis_wire_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Keep validation bounds local instead of expanding Gemini decoding grammar.

    The original Pydantic models still validate the returned envelope/claims in
    the analysis engine. Never weaken local evidence, ID, length or numeric
    publication checks to compensate for an upstream schema dialect.
    https://aistudio.google.com/docs/structured-output#simplifying-complex-schemas
    """
    def project(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: ({name: project(schema) for name, schema in item.items()}
                      if key in {"properties", "$defs", "definitions"} else project(item))
                for key, item in value.items()
                if key not in {"pattern", "minLength", "maxLength", "default",
                               "minItems", "maxItems", "minimum", "maximum",
                               "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                               "minProperties", "maxProperties", "uniqueItems"}
            }
        if isinstance(value, list):
            return [project(item) for item in value]
        return value

    return project(model.model_json_schema())


def _schema_rejection(body: Any) -> str:
    """Allowlisted diagnostics only; never retain provider text or reflected input."""
    detail = body.get("error", body) if isinstance(body, dict) else {}
    message = detail.get("message", "") if isinstance(detail, dict) else ""
    if not isinstance(message, str):
        return "invalid_request_unknown"
    text = message[:8192].lower()
    rejected = any(word in text for word in ("unsupported", "not supported", "not allowed", "unknown name", "invalid"))
    if rejected and "pattern" in text:
        return "provider_reported_pattern_rejection"
    if "schema" in text and any(word in text for word in ("complex", "constraint", "state")):
        return "provider_reported_schema_complexity"
    if rejected and any(word in text for word in ("$ref", "$defs")):
        return "provider_reported_schema_reference_rejection"
    if rejected and "reasoning" in text:
        return "provider_reported_reasoning_argument_rejection"
    if rejected and "response_format" in text:
        return "provider_reported_response_format_rejection"
    return "invalid_request_unknown"


def _billing_reason(body: Any) -> str:
    """Allowlisted provider-reported label only; never retain the raw message."""
    detail = body.get('error', body) if isinstance(body, dict) else {}
    message = detail.get('message', '') if isinstance(detail, dict) else ''
    if not isinstance(message, str):
        return 'unknown'
    message = message.lower()
    if 'prepay' in message and any(word in message for word in ('deplet', 'exhaust', 'insufficient', 'balance')):
        return 'provider_reported_prepay_unavailable'
    if 'billing' in message and any(word in message for word in ('disabled', 'suspend', 'not enabled')):
        return 'provider_reported_billing_disabled'
    if any(word in message for word in ('past due', 'overdue', 'missed payment')):
        return 'provider_reported_payment_issue'
    return 'unknown'


def _safe_metadata(response: Any, key: str) -> dict[str, Any]:
    """Only allowlisted transport facts; no URL path, body, credentials or account."""
    host = getattr(getattr(response, "url", None), "host", None)
    headers = getattr(response, "headers", {}) or {}
    request_id = headers.get("x-request-id") or headers.get("x-goog-request-id")
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id) or key in request_id:
        request_id = None
    return {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "request_host": host if isinstance(host,str) and re.fullmatch(r"[a-z0-9.-]{1,253}",host) else None,
            "configured_host": "generativelanguage.googleapis.com",
            "provider_request_id": request_id,
            "credential_fingerprint": hashlib.sha256(key.encode()).hexdigest()[:16]}


class GeminiClient(BaseLLMClient):
    def __init__(self, *, api_key: str | None = None) -> None:
        selected = api_key if api_key is not None else settings.gemini_api_key
        if not selected or not selected.strip():
            raise ValueError("GEMINI_API_KEY is not set. Add it to the backend runtime configuration.")
        self._key = selected.strip()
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

    async def analysis_json(self, messages: list[dict], *, model: str, max_tokens: int = 4000,
                            response_model: type[BaseModel] | None = None) -> dict[str, Any]:
        """One bounded call. The analysis service must commit its quota reservation first.

        SDK retries stay disabled; usage and upstream identity are retained for
        the durable analysis ledger. Never log prompt, key or provider body.
        """
        import json
        if not 256 <= max_tokens <= 8192:
            raise ValueError("ANALYSIS_OUTPUT_LIMIT_INVALID")
        try:
            async with AsyncOpenAI(**self._connection(90.0)) as client:
                options = {**self._options(model, 0.2), "max_completion_tokens": max_tokens}
                if response_model is not None:
                    # Preserve a complete response and confirmed usage before
                    # domain validation. One malformed claim is rejected by the
                    # engine without losing other claims or refunding the call.
                    raw = await client.chat.completions.with_raw_response.create(
                        messages=messages, response_format={"type": "json_schema", "json_schema": {
                            "name": response_model.__name__, "strict": True,
                            "schema": analysis_wire_schema(response_model)}}, **options)
                else:
                    raw = await client.chat.completions.with_raw_response.create(
                        messages=messages, response_format={"type": "json_object"}, **options)
                response = raw.parse()
                payload = json.loads(self._answer(response))
                if not isinstance(payload, dict):
                    raise ProviderPayloadError("Analysis response must be a JSON object")
                usage = response.usage
                # Optional SDK fields are observations, not additional charges.
                # total_tokens alone settles the existing quota reservation.
                prompt_details = getattr(usage, 'prompt_tokens_details', None)
                completion_details = getattr(usage, 'completion_tokens_details', None)
                breakdown = {key: value for key, value in {
                    'input_tokens': getattr(usage, 'prompt_tokens', None),
                    'output_tokens': getattr(usage, 'completion_tokens', None),
                    'cached_input_tokens': getattr(prompt_details, 'cached_tokens', None),
                    'reasoning_tokens': getattr(completion_details, 'reasoning_tokens', None),
                }.items() if type(value) is int and value >= 0}
                return {"payload": payload, "usage_tokens": usage.total_tokens if usage else None,
                        "usage_breakdown": breakdown,
                        "upstream_model": response.model, "response_id": response.id,
                        "transport": _safe_metadata(raw.http_response,self._key)}
        except Exception as exc:
            log.warning("Gemini analysis JSON failure type=%s", type(exc).__name__)
            if isinstance(exc, ValidationError):
                log.warning("Gemini analysis schema fields=%s", [(e["loc"], e["type"]) for e in exc.errors(include_input=False)[:8]])
            if getattr(exc, "status_code", None) == 400:
                # Only fixed diagnostic labels, never provider text or prompt.
                diagnostic = str(exc).lower()
                log.warning("Gemini analysis request rejected schema_complex=%s context_limit=%s",
                            "schema" in diagnostic and any(w in diagnostic for w in ("complex", "constraint", "state")),
                            any(w in diagnostic for w in ("context", "token limit", "too long")))
            error = NormalizedProviderError(normalize_provider_error(exc))
            error.safe_metadata = _safe_metadata(getattr(exc,"response",None),self._key)
            body = getattr(exc,"body",None)
            if getattr(exc, "status_code", None) == 400:
                error.safe_metadata["schema_diagnostic"] = _schema_rejection(body)
            status = body.get("status") if isinstance(body,dict) else None
            if isinstance(body,dict) and isinstance(body.get("error"),dict):
                status = body["error"].get("status")
            if status in {"INVALID_ARGUMENT","RESOURCE_EXHAUSTED","PERMISSION_DENIED","UNAUTHENTICATED",
                          "FAILED_PRECONDITION","UNAVAILABLE","INTERNAL","DEADLINE_EXCEEDED","NOT_FOUND",
                          "CANCELLED","UNKNOWN","OUT_OF_RANGE","ABORTED","ALREADY_EXISTS","DATA_LOSS","PAYMENT_REQUIRED"}:
                error.safe_metadata["provider_status"] = status
            if getattr(exc, 'status_code', None) == 402:
                error.safe_metadata['billing_reason'] = _billing_reason(body)
            raise error from None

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
