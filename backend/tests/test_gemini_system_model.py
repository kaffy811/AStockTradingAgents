"""Hermetic transport and routing regressions for the Gemini system model."""

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from openai import AsyncOpenAI, OpenAI

from app.agent.fundamental_analysis_agent import FundamentalAnalysisAgent
from app.agents.orchestrator.synthesis_agent import make_synthesis_llm_fn
from app.core.config import settings
from app.llm import gemini_client, report_fact_selector
from app.llm.deepseek_client import NormalizedProviderError
from app.llm.factory import get_llm_client
from app.routers import llm as llm_router

MESSAGES = [{"role": "user", "content": "Reply with OK"}]


@pytest.fixture
def gemini_settings(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "ai_provider", "system")
    monkeypatch.setattr(settings, "report_chat_model_provider", "system")
    monkeypatch.setattr(settings, "report_chat_model", None)
    monkeypatch.setattr(settings, "gemini_api_key", "isolated-gemini-key")
    monkeypatch.setattr(settings, "deepseek_api_key", None)
    monkeypatch.setattr(settings, "ai_enabled", True)


def test_system_factory_uses_only_gemini_credentials(gemini_settings, monkeypatch):
    assert settings.ai_api_key == "isolated-gemini-key"
    assert report_fact_selector.report_model_config() == ("gemini", settings.gemini_model)
    assert isinstance(get_llm_client(), gemini_client.GeminiClient)
    monkeypatch.setattr(settings, "gemini_api_key", " ")
    monkeypatch.setattr(settings, "deepseek_api_key", "legacy-key")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        get_llm_client()


def test_sync_transport_rejects_truncated_or_unauthorized_responses(gemini_settings, monkeypatch):
    requests = []
    statuses = iter([(200, "stop"), (200, "length"), (401, "stop")])

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        status, reason = next(statuses)
        if status == 401:
            return httpx.Response(status, json={"error": {"message": "private upstream detail"}})
        return httpx.Response(status, json={"choices": [{"finish_reason": reason, "message": {"content": "OK"}}]})

    def sdk(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond)))

    monkeypatch.setattr(gemini_client, "OpenAI", sdk)
    client = get_llm_client()
    assert client.chat(MESSAGES) == "OK"
    with pytest.raises(NormalizedProviderError, match="PROVIDER_PAYLOAD_INVALID"):
        client.chat(MESSAGES)
    with pytest.raises(NormalizedProviderError, match="PROVIDER_AUTHENTICATION_FAILED") as error:
        client.chat(MESSAGES)
    assert "private upstream detail" not in str(error.value) and error.value.__cause__ is None
    for request in requests:
        assert str(request.url) == gemini_client.GEMINI_BASE_URL + "chat/completions"
        assert request.headers["authorization"] == "Bearer isolated-gemini-key"
        body = json.loads(request.content)
        assert body["model"] == settings.gemini_model and body["messages"] == MESSAGES
        assert "tools" not in body and "extra_body" not in body


@pytest.mark.parametrize("finish", ["stop", "length", None])
async def test_stream_yields_text_and_rejects_incomplete_output(gemini_settings, monkeypatch, finish):
    async def respond(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        chunks = [{"choices": [{"delta": {"content": "OK", "reasoning_content": "private"}, "finish_reason": None}]}]
        if finish is not None:
            chunks.append({"choices": [{"delta": {}, "finish_reason": finish}]})
        events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=events, headers={"content-type": "text/event-stream"})

    def sdk(**kwargs):
        return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))

    monkeypatch.setattr(gemini_client, "AsyncOpenAI", sdk)
    stream = await get_llm_client().async_stream_chat(MESSAGES)
    results = [event async for event in stream]
    assert results[0] == {"type": "answer", "content": "OK"}
    if finish == "stop":
        assert len(results) == 1
    else:
        assert results[1]["type"] == "error" and "PROVIDER_PAYLOAD_INVALID" in results[1]["content"]


async def test_native_async_analysis_and_smoke_select_gemini(gemini_settings, monkeypatch):
    calls = []

    async def respond(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]})

    def sdk(**kwargs):
        return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))

    monkeypatch.setattr(gemini_client, "AsyncOpenAI", sdk)
    with patch("app.agent.schemas.validate_analysis_output", return_value=[]):
        result = await FundamentalAnalysisAgent().analyze({"ts_code": "600519.SH"})
    assert result["raw_disclaimer"]
    assert await make_synthesis_llm_fn()("summarize") == "{}"
    assert (await llm_router._test_model("hello", pro=True)).model == settings.gemini_model
    assert len(calls) == 3 and all(body["model"] == settings.gemini_model for body in calls)
