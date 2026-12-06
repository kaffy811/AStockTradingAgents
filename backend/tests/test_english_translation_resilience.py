import json
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.english_translation_service import EnglishTranslationService, translation_failure, protect_literals

pytestmark = pytest.mark.unit


def preserving_llm():
    def answer(messages, **kwargs):
        return json.dumps([text.replace("营业收入", "Revenue ").replace("净利润", "Profit ").replace("中文", "English")
                           for text in json.loads(messages[1]["content"])])
    return SimpleNamespace(chat=Mock(side_effect=answer))


def test_partial_failure_retains_and_caches_the_successful_item():
    translator = EnglishTranslationService()
    llm = Mock()
    llm.chat.return_value = '["Revenue 12.50", "Profit 9.0"]'
    result = translator.translate_items(["营业收入12.50", "净利润8.0", "营业收入12.50"], llm, protected=False)
    assert [item["status"] for item in result] == ["ready", "failed", "ready"]
    assert result[1]["error_code"] == "TRANSLATION_VALIDATION_FAILED"
    assert result[1]["validation_reason"] == "numeric_facts_changed"
    assert translator.translate(["营业收入12.50"], llm) == ["Revenue 12.50"]
    assert llm.chat.call_count == 1


def test_protected_numbers_dates_tickers_urls_and_placeholders_survive_exactly():
    source = "中文 CN/600519 MA20 -2.40% 2026-10-27 https://example.com/2026?q=12.50 {count}"
    llm = preserving_llm()
    item = EnglishTranslationService().translate_items([source], llm)[0]
    assert item == {"status": "ready", "text": source.replace("中文", "English")}
    sent = json.loads(llm.chat.call_args.args[0][1]["content"])[0]
    for literal in ("600519", "MA20", "2.40%", "2026-10-27", "https://", "{count}"):
        assert literal not in sent
    _, literals = protect_literals("报告日期2026-10-27T12:10:00Z，股票600519.SH，币种CNY，指标DIF")
    for literal in ("2026-10-27T12:10:00Z", "600519.SH", "CNY", "DIF"):
        assert literal in literals.values()


@pytest.mark.parametrize("corruption", ["drop", "duplicate", "invent"])
def test_damaged_protected_tokens_are_rejected(corruption):
    def answer(messages, **kwargs):
        source = json.loads(messages[1]["content"])[0]
        token = re.search(r"__TA_\w+?__", source).group()
        target = source.replace("营业收入", "Revenue ")
        if corruption == "drop":
            target = target.replace(token, "")
        elif corruption == "duplicate":
            target += token
        else:
            target += " 999"
        return json.dumps([target])
    result = EnglishTranslationService().translate_items(["营业收入12.50"], SimpleNamespace(chat=answer))
    assert result[0]["status"] == "failed"


def test_json_fences_are_accepted_without_repairing_financial_facts():
    llm = Mock()
    llm.chat.return_value = '```json\n["English"]\n```'
    assert EnglishTranslationService().translate_items(["中文"], llm)[0]["text"] == "English"


def test_provider_failures_have_stable_safe_categories():
    timeout = SimpleNamespace(category="connection", safe_reason_code="PROVIDER_TIMEOUT", retryable=True, http_status=None)
    error = RuntimeError("secret provider response")
    error.record = timeout
    assert translation_failure(error)["error_code"] == "TRANSLATION_TIMEOUT"
    assert translation_failure(ValueError("DEEPSEEK_API_KEY is not set"))["retryable"] is False


@pytest.mark.parametrize("language", ["zh-CN", "en-US"])
async def test_news_returns_source_without_prewarming(monkeypatch, language):
    import httpx
    from fastapi import FastAPI
    from app.routers import stocks
    from app.dependencies import get_current_user
    article = {"title": " 新闻标题 ", "summary": "新闻摘要12.50", "source": "来源", "type": "news", "symbols": ["600519"]}
    payload = {"market": "CN", "symbol": "600519", "items": [article], "count": 1, "data_quality": {}}
    monkeypatch.setattr(stocks.news_data_service, "get_stock_news", lambda *args: payload)
    create_task = Mock(side_effect=AssertionError("news must not schedule translation"))
    monkeypatch.setattr("app.llm.factory.get_llm_client", create_task)
    app = FastAPI()
    app.include_router(stocks.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="alice")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/stocks/CN/600519/news?language={language}")
    assert response.status_code == 200
    assert response.json()["items"][0]["title"] == article["title"]
    create_task.assert_not_called()
