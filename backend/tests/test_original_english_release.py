from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
import httpx
from sqlalchemy import func, select

from app.dependencies import get_current_user
from app.models.english_translation import EnglishTranslation
from app.routers import localization, stocks
from app.services import english_localization_service as localization_service
from app.services.english_translation_service import translation_key
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


async def test_original_mode_blocks_384_items_and_isolates_legacy_translation(isolated_pg, monkeypatch):
    sessions, _ = isolated_pg
    uid = uuid4()
    source = "净利润同比下降 20%"
    wrong_translation = "Net profit increased by 20% year over year."
    async with sessions.begin() as db:
        conn = await db.connection()
        await conn.run_sync(EnglishTranslation.__table__.create)
        db.add(EnglishTranslation(cache_key=translation_key(source, str(uid)), target_language="en-US",
                                  version="en-v2", translated_text=wrong_translation))

    factory = Mock(side_effect=AssertionError("translation model must not be created"))
    monkeypatch.setattr("app.llm.factory.get_llm_client", factory)
    monkeypatch.setattr(localization_service, "get_llm_client", factory, raising=False)
    monkeypatch.setattr(localization_service, "AsyncSessionLocal", sessions, raising=False)
    article = {"title": source, "summary": "未通过审计", "source": "来源", "type": "news", "symbols": ["600519"]}
    monkeypatch.setattr(stocks.news_data_service, "get_stock_news", lambda *_: {
        "market": "CN", "symbol": "600519", "items": [article], "count": 1, "data_quality": {},
    })
    app = FastAPI()
    app.include_router(localization.router)
    app.include_router(stocks.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        for batch in range(12):
            items = [source] + [f"待翻译 {batch}-{i}" for i in range(31)]
            response = await api.post("/localization/english", json={"texts": items, "retry": True})
            assert response.status_code == 200
            assert response.json() == {
                "translations": [None] * 32,
                "results": [{"status": "failed", "text": None, "error_code": "TRANSLATION_DISABLED",
                             "retryable": False}] * 32,
            }
            assert wrong_translation not in response.text
        news = await api.get("/stocks/CN/600519/news?language=en-US")
        assert news.status_code == 200 and news.json()["items"][0]["title"] == source
    factory.assert_not_called()
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(EnglishTranslation)) == 1
        assert await db.scalar(select(EnglishTranslation.translated_text)) == wrong_translation
