"""Select facts for report answers using a single bounded model request."""
from dataclasses import dataclass
import re

from openai import APITimeoutError, AsyncOpenAI

from app.core.config import settings
from app.core.request_deadline import remaining_seconds
from app.llm.deepseek_client import NormalizedProviderError, ProviderPayloadError, normalize_provider_error
from app.llm.factory import get_llm_client
from app.llm.gemini_client import GEMINI_BASE_URL


@dataclass
class ReportModelCall:
    provider: str | None = None
    model: str | None = None
    upstream_model: str | None = None
    attempts: int = 0
    successes: int = 0


def report_model_config() -> tuple[str, str | None]:
    provider = settings.report_chat_model_provider
    if provider == "system":
        provider = settings.llm_provider.lower()
    default_model = {"gemini": settings.gemini_model, "deepseek": settings.deepseek_model}.get(provider)
    return provider, settings.report_chat_model or default_model


async def select_report_fact_draft(messages: list[dict], *, call: ReportModelCall | None = None) -> str:
    provider, model = report_model_config()
    if provider == "deepseek":
        return await get_llm_client(provider).achat_flash(messages, temperature=0.3, model=model)
    if provider not in {"gemini", "openai"}:
        raise RuntimeError("Unsupported report model provider")

    key = settings.llm_api_key_for(provider)
    if not key or not key.strip() or not model:
        raise RuntimeError("Report model credentials or model name are missing")
    base_url = GEMINI_BASE_URL if provider == "gemini" else "https://api.openai.com/v1"
    options = {"reasoning_effort": "low", "max_completion_tokens": 2048} if provider == "gemini" else {"max_completion_tokens": 512}
    try:
        async with AsyncOpenAI(api_key=key.strip(), base_url=base_url, timeout=remaining_seconds(15.0), max_retries=0) as client:
            if call is not None:
                call.provider, call.model = provider, model
                call.attempts += 1
            response = await client.chat.completions.create(
                model=model, messages=messages, response_format={"type": "json_object"}, **options,
            )
        choice = response.choices[0] if response.choices else None
        content = choice.message.content if choice is not None else None
        if (choice is None or getattr(choice, "finish_reason", None) not in (None, "stop")
                or not isinstance(content, str) or not content.strip()):
            raise ProviderPayloadError("Report fact selection returned no complete answer")
        if call is not None:
            upstream_model = getattr(response, "model", None)
            if isinstance(upstream_model, str) and re.fullmatch(r"(?:models/)?[a-zA-Z0-9._-]{1,100}", upstream_model):
                call.upstream_model = upstream_model.removeprefix("models/")
            call.successes += 1
        return content
    except APITimeoutError:
        raise TimeoutError("Report fact selection timed out") from None
    except Exception as exc:
        raise NormalizedProviderError(normalize_provider_error(exc)) from None
