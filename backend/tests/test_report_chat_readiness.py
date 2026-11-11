"""Readiness and model selection regressions for the report chat."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents import chat_orchestrator
from app.core.config import settings
from app.core.database import get_db
from app.dependencies import get_current_user
from app.llm import report_fact_selector
from app.models.company_v2_report_rag import ReportRagChunk, ReportRagDocument
from app.models.report_chunk import ReportChunk
from app.models.report_document import ReportDocument
from app.routers.report_chat import report_chat_router
from app.services.report_fact_publication import collect_report_facts, select_report_facts
from app.services.verified_report_revision import VerifiedReportRevision


@pytest.mark.asyncio
async def test_status_tracks_real_report_index_and_ignores_other_securities():
    engine = create_async_engine("sqlite+aiosqlite://")
    session_factory = async_sessionmaker(engine)
    app = FastAPI()
    app.include_router(report_chat_router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())

    async def use_db():
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = use_db
    try:
        async with engine.begin() as conn:
            for model in (ReportDocument, ReportChunk, ReportRagDocument, ReportRagChunk):
                await conn.run_sync(model.__table__.create)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            url = "/api/v1/stock/002428/report-chat/status"
            assert (await client.get(url)).json() == {"status": "empty"}
            async with session_factory.begin() as db:
                db.add(ReportDocument(
                    id=100, ts_code="002428.SZ", report_year=2025, report_type="semi",
                    period_end="2025-06-30", disclosure_date="2025-08-15",
                    title="2025年半年度报告", pdf_url="https://static.cninfo.com.cn/report.pdf",
                ))
            assert (await client.get(url)).json()["status"] == "missing_original"
            async with session_factory.begin() as db:
                report = await db.get(ReportDocument, 100)
                report.local_path = "/tmp/report_pdfs/registered.pdf"
                report.file_sha256 = "a" * 64
                db.add(ReportChunk(
                    report_id=100, ts_code="600519.SH", symbol="600519", chunk_index=0,
                    page_start=5, content="unrelated", content_hash="b" * 64,
                ))
            assert (await client.get(url)).json()["status"] == "not_indexed"
            async with session_factory.begin() as db:
                db.add(ReportChunk(
                    report_id=100, ts_code="002428.SZ", symbol="002428", chunk_index=1,
                    page_start=5, content="locator", content_hash="c" * 64,
                ))
            ready = await client.get(url)
            assert ready.headers["cache-control"] == "no-store"
            assert ready.json() == {"status": "ready", "period_end": "2025-06-30", "report_id": 100}
            assert (await client.get("/api/v1/stock/002428.SH/report-chat/status")).status_code == 422
            assert (await client.get("/api/v1/stock/00700.HK/report-chat/status")).json() == {"status": "unsupported"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "host"), [
    ("openai", "https://api.openai.com/v1"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    ("system", "https://generativelanguage.googleapis.com/v1beta/openai/"),
])
async def test_alternate_provider_has_one_json_call_and_no_tools(monkeypatch, provider, host):
    monkeypatch.setattr(settings, "report_chat_model_provider", provider)
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_model", "isolated-model")
    monkeypatch.setattr(settings, "report_chat_model", "isolated-model" if provider != "system" else None)
    monkeypatch.setattr(settings, f"{'openai' if provider == 'openai' else 'gemini'}_api_key", "isolated-key")
    client = MagicMock()
    client.return_value.__aenter__.return_value.chat.completions.create = completion = AsyncMock(
        return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"fact_ids":[]}'))]),
    )
    monkeypatch.setattr(report_fact_selector, "AsyncOpenAI", client)
    messages = [{"role": "user", "content": "Return JSON"}]
    assert await report_fact_selector.select_report_fact_draft(messages) == '{"fact_ids":[]}'
    assert client.call_args.kwargs["base_url"] == host
    assert client.call_args.kwargs["max_retries"] == 0
    options = {"max_completion_tokens": 512} if provider == "openai" else {"reasoning_effort": "low", "max_completion_tokens": 2048}
    completion.assert_awaited_once_with(model="isolated-model", messages=messages,
                                       response_format={"type": "json_object"}, **options)


@pytest.mark.asyncio
async def test_earnings_surprise_requires_a_pre_disclosure_baseline(monkeypatch):
    tools = AsyncMock()
    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    result = await chat_orchestrator.process_message("最近哪些公司有业绩超预期？", None, uuid4())
    assert result.metadata["reason_code"] == "PRE_DISCLOSURE_CONSENSUS_UNAVAILABLE"
    assert "给我公司名称或代码" in result.answer
    tools.assert_not_awaited()


def test_q3_original_summary_keeps_periods_and_does_not_publish_missing_quarter():
    url = "https://static.cninfo.com.cn/report.pdf"
    context = {
        "report_id": 1, "ts_code": "002428.SZ", "market": "CN", "report_type": "q3",
        "report_year": 2025, "period_end": "2025-09-30", "disclosure_date": "2025-10-21",
        "pdf_url": url,
    }
    text = """（一）主要会计数据和财务指标
               本报告期    本报告期比上年同期增减    年初至报告期末    年初至报告期末比上年同期增减
基本每股收益（元/股）  0.1    10.1%      0.3     30.2%
经营活动产生的现金流量    —    —        100.99  20.2%
净额（元）
母公司现金流量表
经营活动产生的现金流量净额（元）    888.88   5%    999.99    6%
"""
    revision = VerifiedReportRevision(1, "002428.SZ", "a" * 64, url, ((2, text),))
    facts = collect_report_facts(context, revision, datetime(2025, 11, 1, tzinfo=timezone.utc))

    single = select_report_facts("2025年第三季度基本每股收益", context, facts)
    assert [(str(f.value), f.basis, f.evidence[0].column_index) for f in single] == [
        ("0.1", "single_quarter", 1),
    ]
    cumulative = select_report_facts("2025年三季报基本每股收益", context, facts)
    assert [(str(f.value), f.basis, f.evidence[0].column_index) for f in cumulative] == [
        ("0.3", "cumulative", 3),
    ]
    assert not select_report_facts("2025年第三季度经营活动现金流量净额", context, facts)
    assert {str(f.value) for f in facts if f.metric == "operating_cashflow"} == {"100.99"}
