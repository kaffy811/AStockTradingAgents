"""R4 regressions at the report-selection, tool, and public Chat boundaries."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from app.agent.report_chat_copilot_agent import ReportChatCopilotAgent
from app.agent.report_context import resolve_report_selection
from app.agents import chat_orchestrator
from app.agents.chat_tools.stock_tools import GetKlineSummaryTool, GetQuoteTool
from app.agents.chat_tools.tool_result import ToolResult
from app.agents.grounded_financial_answer import collect_financial_facts
from app.agents.schemas import ToolCallRecord
from app.services.chat_evidence import build_evidence_payload
from app.services.rate_limit_service import RateLimitResult
from app.services.research_availability import HISTORICAL_UNAVAILABLE
from app.services.security_entity_resolver import SecurityEntityResolver
from app.services.stock_data_service import QuoteResult, stock_data_service

_CN = {"market": "CN", "symbol": "600519"}


def _doc(report_id: int, report_type: str, end: str):
    from app.models.report_document import ReportDocument

    title = "贵州茅台2024年年度报告" if report_type == "annual" else "贵州茅台2024年半年度报告"
    return ReportDocument(
        id=report_id, ts_code="600519.SH", report_type=report_type,
        report_year=2024, period_end=end, title=title, disclosure_date="2025-03-01",
    )


class ReportRows:
    def __init__(self, *rows) -> None:
        self.rows = rows
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        scalars = SimpleNamespace(all=lambda: list(self.rows), first=lambda: next(iter(self.rows), None))
        return SimpleNamespace(scalars=lambda: scalars)


@pytest.mark.asyncio
@pytest.mark.parametrize("period_text", ["2024年半年报", "2024年半年度报告", "2024Q2", "Q2 2024"])
async def test_report_copilot_queries_half_year_document(monkeypatch, period_text: str) -> None:
    from app.services.report_rag_service import ReportRagService

    annual = _doc(1, "annual", "2024-12-31")
    semi = _doc(2, "semi_annual", "2024-06-30")
    db = ReportRows(annual, semi)
    # Simulate a mismatched cached selection and a DB boundary returning both rows.
    old = await resolve_report_selection(db=ReportRows(annual), question="2024年年报", **_CN)

    async def cache(key: str):
        return old.metadata() if key.startswith("report_chat:selection:") else None

    monkeypatch.setattr("app.agent.report_chat_copilot_agent._cache_get_json", cache)
    monkeypatch.setattr("app.agent.report_chat_copilot_agent._cache_set_json", AsyncMock())
    rag = AsyncMock(return_value={"chunks": [], "provider": "fixture", "errors": []})
    monkeypatch.setattr(ReportRagService, "query", rag)
    await ReportChatCopilotAgent().chat(**_CN, question=f"{period_text} ROE是多少？", db=db, use_memory=False)
    assert rag.await_args.kwargs["report_id"] == 2
    params = db.statements[0].compile().params
    assert "2024-06-30" in params.values()
    assert ["semi", "semi_annual"] in params.values()


@pytest.mark.asyncio
async def test_missing_requested_report_does_not_use_annual_or_explicit_wrong_id(monkeypatch) -> None:
    from app.services.report_rag_service import ReportRagService

    annual = _doc(1, "annual", "2024-12-31")
    rag = AsyncMock()
    monkeypatch.setattr(ReportRagService, "query", rag)
    for question in ("2024Q2 ROE", "report_id=1 的 2024 年半年报 ROE"):
        result = await ReportChatCopilotAgent().chat(
            **_CN, question=question, db=ReportRows(annual), use_memory=False, force_refresh=True,
        )
        assert not result["source_chunks"]
        assert result["rag_status"] == "unavailable"
    rag.assert_not_awaited()


@pytest.fixture
def resolver(monkeypatch) -> SecurityEntityResolver:
    instance = SecurityEntityResolver(sample_rows=[
        {"market": "CN", "symbol": "600519", "exchange": "SSE", "short_name": "贵州茅台"},
        {"market": "CN", "symbol": "000001", "exchange": "SZSE", "short_name": "平安银行"},
        {"market": "CN", "symbol": "300750", "exchange": "SZSE", "short_name": "宁德时代"},
    ])
    monkeypatch.setattr(chat_orchestrator, "security_entity_resolver", instance)
    return instance


@pytest.mark.asyncio
async def test_main_chat_q2_metric_routes_to_report_generation(monkeypatch, resolver) -> None:
    generator = AsyncMock(return_value=(
        RateLimitResult(True, 10, 100, 9, 99, None), {"answer": "已识别报告期", "rag_status": "ready"},
    ))
    monkeypatch.setattr("app.services.report_generation_budget.generate_report_answer", generator)
    gateway = AsyncMock()
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    result = await chat_orchestrator.process_message("600519 2024Q2 ROE是多少？", None, uuid4())
    assert result.metadata["skill_name"] == "report_explanation_skill"
    generator.assert_awaited_once()
    gateway.assert_not_awaited()


def _bars(end=120) -> list[dict]:
    return [
        {"date": date, "close": close, "provider": "eastmoney_kline", "adjustment_requested": "qfq"}
        for date, close in zip(("2024-06-27", "2024-06-28", "2024-07-01"), (100, 110, end))
    ]


def _facts(tool: str, data: dict):
    return collect_financial_facts([
        ToolCallRecord(tool_name=tool, arguments=_CN, status="success", raw_result={"data": data}),
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("end", [None, -10, 0, True, float("nan"), float("inf")])
async def test_kline_with_invalid_last_close_cannot_publish_old_endpoint(monkeypatch, end) -> None:
    monkeypatch.setattr(stock_data_service, "get_kline_for_agent", lambda *a, **k: _bars(end))
    result = await GetKlineSummaryTool().run(None, **_CN)
    assert not result.ok
    assert result.error == "MARKET_DATA_ENDPOINT_UNAVAILABLE"
    assert not result.data


@pytest.mark.asyncio
async def test_valid_kline_evidence_keeps_both_prices_and_dates(monkeypatch) -> None:
    monkeypatch.setattr(stock_data_service, "get_kline_for_agent", lambda *a, **k: _bars())
    result = await GetKlineSummaryTool().run(None, **_CN)
    assert result.ok
    facts = _facts("get_kline_summary_tool", result.data)
    assert len(facts) == 1 and facts[0].value == 20
    payload = build_evidence_payload({"skill_data": {"verified_facts": [facts[0].model_dump(mode="json")]}})
    evidence = payload["facts"][0]
    assert evidence["interval_start"].startswith("2024-06-27")
    assert evidence["period"].startswith("2024-07-01")
    assert evidence["start_close"] == "100" and evidence["end_close"] == "120"
    for changed in (
        {**result.data, "period_change_pct": -110},
        {**result.data, "as_of": "2024-07-02"},
        {**result.data, "close_interval": {**result.data["close_interval"], "end_close": "-10"}},
        {**result.data, "close_interval": None},
    ):
        assert not _facts("get_kline_summary_tool", changed)


@pytest.mark.asyncio
async def test_kline_rejects_duplicate_observations(monkeypatch) -> None:
    bars = _bars()
    bars[-1]["date"] = bars[-2]["date"]
    monkeypatch.setattr(stock_data_service, "get_kline_for_agent", lambda *a, **k: bars)
    assert (await GetKlineSummaryTool().run(None, **_CN)).error == "MARKET_DATA_SERIES_ORDER_INVALID"


@pytest.mark.asyncio
async def test_report_http_blocks_conflicting_bare_codes_but_not_amounts_or_report_ids(monkeypatch, resolver) -> None:
    from app.core.database import get_db
    from app.dependencies import get_current_user
    from app.routers.report_chat import report_chat_router

    monkeypatch.setattr("app.services.security_entity_resolver.security_entity_resolver", resolver)
    trace = SimpleNamespace(**{method: AsyncMock() for method in ("initialize", "start", "finish", "finalize")})
    monkeypatch.setattr("app.services.report_analysis_trace_service.ReportAnalysisTraceRecorder", lambda **_: trace)
    generate = AsyncMock(return_value=(
        RateLimitResult(True, 10, 100, 9, 99, None), {"answer": "报告证据", "rag_status": "ready"},
    ))
    monkeypatch.setattr("app.services.report_generation_budget.generate_report_answer", generate)
    app = FastAPI()
    app.include_router(report_chat_router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[get_db] = lambda: None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for question in (
            "300750 的 2024 年报 ROE", "３００７５０，2024 年报", "000001与300750年报", "300750股票的年报",
            "贵州茅台三季报 EPS", "贵州茅台酒股份有限公司三季报 EPS", "000001.SZ 贵州茅台三季报 EPS",
            "本公司和贵州茅台三季报 EPS", "平安银行和贵州茅台三季报 EPS",
        ):
            response = await client.post("/api/v1/stock/000001.SZ/report-chat", json={"question": question})
            assert response.status_code == 422
            assert response.json()["error_code"] == "REPORT_SECURITY_CONFLICT"
        generate.assert_not_awaited()
        response = await client.post("/api/v1/stock/000001.SZ/report-chat", json={
            "question": "000001 的 report_id=300750 报告中是否披露了 123456 元？",
        })
        assert response.status_code == 200
        response = await client.post("/api/v1/stock/000001.SZ/report-chat", json={"question": "本公司三季报 EPS"})
        assert response.status_code == 200
    assert generate.await_count == 2


@pytest.mark.asyncio
async def test_report_name_mentions_preserve_same_name_and_separate_mentions():
    resolver = SecurityEntityResolver(sample_rows=[
        {"symbol": "600001", "short_name": "华安", "full_name": "华安科技股份有限公司"},
        {"symbol": "600002", "short_name": "华安"},
    ])
    assert await resolver.resolve_cn_name_mentions(None, "本公司三季报 EPS") == set()
    assert await resolver.resolve_cn_name_mentions(None, "华安三季报 EPS") == {"600001.SH", "600002.SH"}
    assert await resolver.resolve_cn_name_mentions(None, "华安科技股份有限公司三季报 EPS") == {"600001.SH"}
    assert await resolver.resolve_cn_name_mentions(None, "华安科技和华安三季报 EPS") == {"600001.SH", "600002.SH"}


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "2024 600519 PE是多少？", "600519 PE in 2024", "600519 2024 PB", "600519 ROE in 2024",
    "2024 年 6 月 30 日 600519 PE", "600519 2024Q2 PB",
])
async def test_bare_year_valuation_never_calls_latest_gateway(monkeypatch, resolver, question) -> None:
    gateway = AsyncMock()
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    result = await chat_orchestrator.process_message(question, None, uuid4())
    assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
    gateway.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [True, False])
async def test_undated_quotes_preserve_cache_status_but_cannot_publish_numbers(monkeypatch, stale: bool) -> None:
    from app.data.providers.eastmoney_provider import EastmoneyDirectProvider

    monkeypatch.setattr(
        "app.data.providers.eastmoney_provider._fetch_json",
        lambda *a, **k: {"rc": 0, "data": {"f57": "600519", "f43": 12345, "f170": 118}},
    )
    data = EastmoneyDirectProvider().get_quote("CN", "600519")
    monkeypatch.setattr(
        stock_data_service, "get_quote",
        lambda *_, **_kwargs: QuoteResult(data, "eastmoney", cached=stale, stale=stale),
    )
    raw = stock_data_service.get_quote_optional("CN", "600519")
    assert raw["cached"] is stale and raw["stale"] is stale
    result = await GetQuoteTool().run(None, **_CN)
    assert result.error == "MARKET_DATA_OBSERVATION_UNAVAILABLE"
    assert not result.cards and "123.45" not in result.summary
    assert not _facts("get_quote_tool", raw)


@pytest.mark.asyncio
@pytest.mark.parametrize("observed", [None, "2024-07-01T07:00:00Z"])
async def test_stale_quote_in_real_anomaly_route_has_safe_label_or_no_price(monkeypatch, resolver, observed) -> None:

    quote = {"symbol": "600519", "price": 123.45, "currency": "CNY", "as_of": observed}
    monkeypatch.setattr(stock_data_service, "get_quote", lambda *_, **_kwargs: QuoteResult(quote, "sina", cached=True, stale=True))
    async def tools(tool_name: str, db, **kwargs):
        if tool_name == "get_quote_tool":
            return await GetQuoteTool().run(db, **kwargs)
        return ToolResult(ok=False, tool_name=tool_name, summary="fixture")

    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    result = await chat_orchestrator.process_message("600519为什么涨", None, uuid4())
    assert result.metadata["skill_name"] == "stock_anomaly_skill"
    assert "当前价" not in result.answer
    if observed:
        assert "过期缓存报价" in result.answer and "123.45 CNY" in result.answer
        assert result.cards[0]["data"]["quoteStatus"] == "stale"
    else:
        assert "123.45" not in str(result.cards) and "123.45" not in result.answer
