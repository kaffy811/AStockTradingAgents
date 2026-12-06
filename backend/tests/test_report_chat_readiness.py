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
from app.services.report_fact_publication import (
    collect_report_facts, conflicting_fact_periods, publish_report_answer, select_report_facts, select_undisclosed_cashflow_cell,
)
from app.services.report_period import parse_report_period
from app.services.research_availability import requests_historical_decision
from app.services.verified_report_revision import VerifiedReportRevision


@pytest.mark.asyncio
async def test_status_tracks_real_report_index_and_ignores_other_securities(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_PDF_DIR", str(tmp_path))
    original = tmp_path / "registered.pdf"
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
                report.local_path = str(original)
                report.file_sha256 = "a" * 64
                db.add(ReportChunk(
                    report_id=100, ts_code="600519.SH", symbol="600519", chunk_index=0,
                    page_start=5, content="unrelated", content_hash="b" * 64,
                ))
            original.write_bytes(b"%PDF-test header for readiness")
            assert (await client.get(url)).json()["status"] == "not_indexed"
            async with session_factory.begin() as db:
                db.add(ReportChunk(
                    report_id=100, ts_code="002428.SZ", symbol="002428", chunk_index=1,
                    page_start=5, content="locator", content_hash="c" * 64,
                ))
            ready = await client.get(url)
            assert ready.headers["cache-control"] == "no-store"
            assert ready.json() == {"status": "ready", "period_end": "2025-06-30", "report_id": 100}
            moved = original.rename(tmp_path / "moved.pdf")
            assert (await client.get(url)).json()["status"] == "missing_original"
            original.symlink_to(moved)
            assert (await client.get(url)).json()["status"] == "missing_original"
            original.unlink()
            moved.rename(original)
            assert (await client.get(url)).json() == ready.json()
            async with session_factory.begin() as db:
                db.add_all([
                    ReportDocument(id=101, ts_code="002428.SZ", report_year=2025, report_type="q3",
                                   period_end="2025-09-30", disclosure_date="2025-10-21",
                                   title="2025年第三季度报告", pdf_url="https://static.cninfo.com.cn/next.pdf"),
                    ReportDocument(id=102, ts_code="600519.SH", report_year=2025, report_type="q3",
                                   period_end="2025-09-30", disclosure_date="2025-10-21",
                                   title="2025年第三季度报告", pdf_url="https://static.cninfo.com.cn/other.pdf"),
                    ReportDocument(id=103, ts_code="002428.SZ", report_year=2099, report_type="q3",
                                   period_end="2099-09-30", disclosure_date="2099-10-21",
                                   title="2099年第三季度报告", pdf_url="https://static.cninfo.com.cn/future.pdf"),
                ])
            filings = (await client.get(url, params={"include_reports": True})).json()
            assert filings["report_id"] == 101 and filings["status"] == "missing_original"
            assert [item["report_id"] for item in filings["reports"]] == [101, 100]
            assert (await client.get(url, params={"report_id": 100})).json() == ready.json()
            assert (await client.get(url, params={"report_id": 102})).json() == {"status": "empty"}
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
    undisclosed = []
    facts = collect_report_facts(context, revision, datetime(2025, 11, 1, tzinfo=timezone.utc), undisclosed=undisclosed)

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
    cell = select_undisclosed_cashflow_cell("2025年第三季度单季经营活动现金流量净额", undisclosed, facts)
    assert cell is not None and (cell.pdf_url, cell.page_start, cell.column_index) == (url, 2, 1)
    assert not select_undisclosed_cashflow_cell("2025年三季报累计经营活动现金流量净额", undisclosed, facts)
    answer = publish_report_answer([], undisclosed_cell=cell)
    assert answer["report_facts"] == answer["claim_ids"] == []
    assert answer["source_chunks"][0]["cell_status"] == "not_disclosed"
    assert "未披露此口径" in answer["answer"] and "100.99" not in answer["answer"]
    for period in ("前三季度", "2025年前三季度", "2025年1–9月", "2025年1至9 月", "前九个月", "年初至报告期末"):
        for label, value in (("基本每股收益", "0.3"), ("经营活动现金流量净额", "100.99")):
            question = f"{period}{label}是多少？"
            assert not requests_historical_decision(question)
            assert parse_report_period(question).report_type in {"q3", None}
            fact, = select_report_facts(question, context, facts)
            assert (str(fact.value), fact.basis, fact.evidence[0].column_index) == (value, "cumulative", 3)
            assert not select_undisclosed_cashflow_cell(question, undisclosed, facts)
    for period in ("三季报单季和累计", "第三季度和前三季度", "三季报7至9月累计"):
        question = f"2025年{period}经营活动现金流量净额是多少？"
        assert conflicting_fact_periods(question)
        assert not select_report_facts(question, context, facts)
        assert not select_undisclosed_cashflow_cell(question, undisclosed, facts)


def test_cashflow_table_uses_adjacent_page_header_and_converts_reported_units():
    url = "https://static.cninfo.com.cn/report.pdf"
    context = {
        "report_id": 1, "ts_code": "002428.SZ", "market": "CN", "report_type": "semi",
        "report_year": 2025, "period_end": "2025-06-30", "disclosure_date": "2025-08-20", "pdf_url": url,
    }
    header = "合并现金流量表\n单位:万元 币种:人民币\n项目  2025年1-6月  2024年1-6月"
    cashflow = "经营活动产生的现金流量净额   3.25   2.10"
    cutoff = datetime(2025, 9, 1, tzinfo=timezone.utc)
    revision = VerifiedReportRevision(1, "002428.SZ", "a" * 64, url, ((2, header), (3, cashflow)))

    fact, = collect_report_facts(context, revision, cutoff)
    assert (fact.value, fact.unit, fact.basis) == (32500, "CNY", "cumulative")
    assert (fact.evidence[0].raw_unit, fact.evidence[0].page_start, fact.evidence[0].column_index) == ("万元", 3, 1)

    disconnected = VerifiedReportRevision(1, "002428.SZ", "a" * 64, url, ((2, header), (4, cashflow)))
    assert not collect_report_facts(context, disconnected, cutoff)
