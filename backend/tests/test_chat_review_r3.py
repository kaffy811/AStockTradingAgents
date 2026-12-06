"""Replay the R3 failures through the public Chat entry points with local fixtures."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from tests.stream_turn_harness import stream_chat_message
from app.agents import chat_memory, chat_orchestrator
from app.agents.chat_tools.stock_tools import GetKlineSummaryTool, GetQuoteTool
from app.agents.chat_tools.tool_result import ToolResult
from app.agents.grounded_financial_answer import collect_financial_facts
from app.agents.schemas import ToolCallRecord
from app.services.chat_evidence import build_evidence_payload
from app.services.research_availability import HISTORICAL_UNAVAILABLE, requests_historical_decision
from app.services.security_entity_resolver import SecurityEntityResolver
from app.services.stock_data_service import stock_data_service
from tests.test_chat_review_r2 import MemoryDatabase, _stream_fixtures

FIXTURES = Path(__file__).parent / "fixtures"
PAST = "2024-06-30"


@pytest.fixture
def resolver(monkeypatch) -> SecurityEntityResolver:
    instance = SecurityEntityResolver(sample_rows=[
        {"market": "CN", "symbol": "000001", "short_name": "平安银行", "exchange": "SZSE"},
        {"market": "CN", "symbol": "600519", "short_name": "贵州茅台", "exchange": "SSE"},
        {"market": "CN", "symbol": "300750", "short_name": "宁德时代", "exchange": "SZSE"},
    ])
    monkeypatch.setattr(chat_orchestrator, "security_entity_resolver", instance)
    return instance


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["000001.SH K线走势", "平安银行 000001.SH K线走势", "０００００１．ＳＨ 年报PDF"])
async def test_wrong_exchange_never_reaches_tools_or_report_lookup(monkeypatch, resolver, query) -> None:
    tools = AsyncMock(side_effect=AssertionError("data tool must not execute"))
    pdf = AsyncMock(side_effect=AssertionError("report lookup must not execute"))
    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    monkeypatch.setattr(chat_orchestrator, "_handle_official_report_pdf_direct", pdf)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["error_code"] == "SECURITY_EXCHANGE_UNCONFIRMED"
    assert result.metadata["context_delta"]["requires_clarification"]
    assert not result.metadata["context_delta"]["subjects"]
    tools.assert_not_awaited()
    pdf.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirmed_exchange_is_forwarded_to_financial_tool_and_fact(monkeypatch, resolver) -> None:
    tool = AsyncMock(return_value=ToolResult(
        ok=True, tool_name="get_kline_summary_tool", summary="fixture",
        data={"symbol": "000001", "market": "CN", "provider": "eastmoney_kline",
              "period_change_pct": 2, "as_of": PAST, "adjustment_requested": "qfq",
              "close_interval": {"start_at": "2024-06-28", "end_at": PAST,
                                 "start_close": "100", "end_close": "102"}},
    ))
    monkeypatch.setattr(chat_orchestrator._registry, "call", tool)
    from tests.test_c16_financial_agent_phase1 import _MockLLM
    monkeypatch.setattr("app.llm.factory.get_llm_client", lambda: _MockLLM())
    result = await chat_orchestrator.process_message("000001.SZ K线走势", None, uuid4())
    assert tool.await_args.args[0] == "get_kline_summary_tool"
    assert tool.await_args.kwargs["ts_code"] == "000001.SZ"
    evidence = build_evidence_payload(result.metadata)
    assert evidence["facts"][0]["ts_code"] == "000001.SZ"
    assert evidence["facts"][0]["provider"] == "eastmoney_kline"
    assert evidence["facts"][0]["adjustment_requested"] == "qfq"


@pytest.mark.asyncio
async def test_report_http_preserves_confirmed_suffix_and_stops_invalid_inputs(monkeypatch, resolver) -> None:
    from app.core.database import get_db
    from app.dependencies import get_current_user
    from app.routers.report_chat import report_chat_router
    from app.services import security_entity_resolver as resolver_module
    from app.services.rate_limit_service import RateLimitResult

    monkeypatch.setattr(resolver_module, "security_entity_resolver", resolver)
    trace = SimpleNamespace(**{method: AsyncMock() for method in ("initialize", "start", "finish", "finalize")})
    monkeypatch.setattr("app.services.report_analysis_trace_service.ReportAnalysisTraceRecorder", MagicMock(return_value=trace))
    generate = AsyncMock(return_value=(
        RateLimitResult(True, 10, 100, 9, 99, None),
        {"answer": "报告证据", "rag_status": "ready"},
    ))
    monkeypatch.setattr("app.services.report_generation_budget.generate_report_answer", generate)
    app = FastAPI()
    app.include_router(report_chat_router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[get_db] = lambda: None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for code in ("000001.SH", "000002.SZ"):
            response = await client.post(f"/api/v1/stock/{code}/report-chat", json={"question": "报告的盈利能力"})
            assert response.status_code == 422
            assert response.json()["error_code"] == "SECURITY_CODE_UNCONFIRMED"
        conflict = await client.post(
            "/api/v1/stock/000001.SZ/report-chat", json={"question": "000001.SH 的报告"},
        )
        assert conflict.status_code == 422
        generate.assert_not_awaited()
        response = await client.post("/api/v1/stock/000001.SZ/report-chat", json={"question": "报告的盈利能力"})
    assert response.status_code == 200
    assert generate.await_args.kwargs["ts_code"] == "000001.SZ"


def _quote(**changes) -> dict:
    return {
        "symbol": "600519", "market": "CN", "currency": "CNY", "price": 9876.54,
        "change_pct": -1.5, "as_of": PAST, "provider": "synthetic", **changes,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("changes,error", [
    ({"symbol": "300750", "currency": "USD"}, "MARKET_DATA_SECURITY_MISMATCH"),
    ({"currency": "USD"}, "MARKET_DATA_CURRENCY_MISMATCH"),
    ({"symbol": None}, "MARKET_DATA_IDENTITY_UNAVAILABLE"),
    ({"as_of": "2099-01-01"}, "MARKET_DATA_TIME_UNAVAILABLE"),
    ({"available_at": "2099-01-01"}, "MARKET_DATA_TIME_UNAVAILABLE"),
])
async def test_invalid_quote_cannot_create_card_or_fact(monkeypatch, changes, error) -> None:
    raw = _quote(**changes)
    monkeypatch.setattr(stock_data_service, "get_quote_optional", lambda *_, **_kwargs: raw)
    result = await GetQuoteTool().run(None, market="CN", symbol="600519")
    assert not result.ok
    assert result.error == error
    assert not result.cards and not result.data
    assert "9876.54" not in result.summary
    legacy = ToolCallRecord(
        tool_name="get_quote_tool", arguments={"market": "CN", "symbol": "600519"},
        status="success", raw_result={"data": {"symbol": "600519", "market": "CN", "price": 9876.54, "raw": raw}},
    )
    assert not collect_financial_facts([legacy])


@pytest.mark.asyncio
async def test_quote_evidence_keeps_observed_identity_currency_and_provider(monkeypatch) -> None:
    monkeypatch.setattr(stock_data_service, "get_quote_optional", lambda *_, **_kwargs: _quote(available_at="2024-07-01T03:00:00+00:00"))
    quote = await GetQuoteTool().run(None, market="CN", symbol="600519", ts_code="600519.SH")
    assert quote.ok
    assert quote.cards[0]["data"]["currency"] == "CNY"
    facts = collect_financial_facts([ToolCallRecord(
        tool_name="get_quote_tool", arguments={"market": "CN", "symbol": "600519", "ts_code": "600519.SH"},
        status="success", raw_result={"data": quote.data},
    )])
    snapshot = build_evidence_payload({"skill_data": {"verified_facts": [f.model_dump(mode="json") for f in facts]}})
    price = next(f for f in snapshot["facts"] if f["metric"] == "price")
    assert price["source_symbol"] == "600519"
    assert price["ts_code"] == "600519.SH"
    assert price["provider"] == "synthetic" and price["unit"] == "CNY"
    assert price["period"] == "2024-06-30T15:59:59.999999+00:00"
    assert price["available_at"] == "2024-07-01T03:00:00+00:00"


@pytest.mark.asyncio
async def test_kline_rejects_future_bar_before_calculating_interval_return(monkeypatch) -> None:
    monkeypatch.setattr(stock_data_service, "get_kline_for_agent", lambda *_, **kw: [
        {"provider": "eastmoney_kline", "date": PAST, "close": 2},
        {"provider": "eastmoney_kline", "date": "2099-01-01", "close": 9876.54},
    ])
    result = await GetKlineSummaryTool().run(None, market="CN", symbol="600519")
    assert not result.ok and result.error == "MARKET_DATA_TIME_UNAVAILABLE"


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "2024年6月30日 600519 PE是多少？", "2024-06-30 600519 P/B",
    "20240630 600519 ROE", "截至 2024 年底 600519 PE TTM", "2024/6/30 600519 PB是多少？",
])
async def test_historical_valuation_never_calls_latest_gateway(monkeypatch, resolver, query) -> None:
    gateway = AsyncMock(side_effect=AssertionError("latest data cannot answer historical valuation"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
    gateway.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_financial_report_period_does_not_enter_eod(monkeypatch, resolver) -> None:
    gateway = AsyncMock(side_effect=AssertionError("report period is not an EOD observation date"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    from app.services.rate_limit_service import RateLimitResult

    generate = AsyncMock(return_value=(
        RateLimitResult(True, 10, 100, 9, 99, None),
        {"answer": "报告证据", "rag_status": "ready"},
    ))
    monkeypatch.setattr("app.services.report_generation_budget.generate_report_answer", generate)
    query = "600519 2024年年报 ROE是多少？"
    assert not requests_historical_decision(query)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    gateway.assert_not_awaited()
    generate.assert_awaited_once()
    assert result.metadata["skill_name"] == "report_explanation_skill"



@pytest.mark.asyncio
async def test_two_eod_subjects_preserve_mentions_and_block_followup_pronoun(monkeypatch, resolver) -> None:
    gateway = AsyncMock(side_effect=AssertionError("multi-subject EOD cannot pick one"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    db, user, session = MemoryDatabase(), uuid4(), uuid4()
    await chat_memory.apply_memory_updates(db, session, user, symbols=[{
        "market": "CN", "symbol": "000001", "name": "平安银行",
    }])
    first = await chat_orchestrator.process_message("600519和300750行情", db, user, session_id=session)
    delta = first.metadata["context_delta"]
    assert first.metadata["status"] == "clarification_required"
    assert {subject["ts_code"] for subject in delta["mentioned_subjects"]} == {"600519.SH", "300750.SZ"}
    assert not delta["subjects"] and not delta["publishable"]
    follow = await chat_orchestrator.process_message("它为什么涨", db, user, session_id=session)
    assert follow.metadata["status"] == "clarification_required"
    memory = db.session.session_metadata[chat_memory.MEMORY_KEY]
    assert memory["recent_symbols"][0]["symbol"] == "000001"
    gateway.assert_not_awaited()


@pytest.mark.asyncio
async def test_eod_does_not_drop_a_second_unconfirmed_code(monkeypatch, resolver) -> None:
    gateway = AsyncMock(side_effect=AssertionError("one requested identifier is unconfirmed"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    result = await chat_orchestrator.process_message("600519和123456行情", None, uuid4())
    assert result.metadata["status"] == "clarification_required"
    assert "123456" in result.answer
    gateway.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("commit_failure", [False, True])
async def test_actual_sse_does_not_emit_unchecked_quote_in_any_event(monkeypatch, resolver, commit_failure) -> None:
    _stream_fixtures(monkeypatch)
    # Use the real process_message -> FinancialAgent path and inject an unsafe
    # tool response to verify the second boundary independently of the adapter.
    quote = AsyncMock(return_value=ToolResult(
        ok=True, tool_name="get_quote_tool", summary="未审核 9876.54 元 2099-01-01",
        data=_quote(as_of="2099-01-01"),
    ))
    monkeypatch.setattr(chat_orchestrator._registry, "call", quote)
    model = MagicMock(side_effect=AssertionError("empty fact catalog"))
    monkeypatch.setattr("app.llm.factory.get_llm_client", model)
    db = MemoryDatabase()
    db.commit = AsyncMock()
    if commit_failure:
        db.commit.side_effect = [None, RuntimeError("fixture commit failure"), None]
    wire = "".join([
        chunk async for chunk in stream_chat_message(uuid4(), uuid4(), "600519报价", "zh-CN", db=db)
    ])
    events = [json.loads(line[5:]) for line in wire.splitlines() if line.startswith("data:")]
    assert "9876.54" not in wire and "2099-01-01" not in wire
    assert not any(event["event_type"] == "cards_delta" for event in events)
    step = next(e for e in events if e["event_type"] == "tool_call_result")
    step["payload"].pop("duration_ms")
    fixture = json.loads((FIXTURES / "chat_r3_tool_progress.json").read_text())
    assert {key: step[key] for key in ("event_type", "payload")} == fixture
    assert ("CHAT_TURN_EXECUTION_FAILED" in wire) is commit_failure
    quote.assert_awaited_once()
    model.assert_not_called()

@pytest.mark.asyncio
async def test_confirmed_report_exchange_reaches_report_selection(monkeypatch) -> None:
    from app.agent.report_chat_copilot_agent import ReportChatCopilotAgent

    selection = AsyncMock(return_value=None)
    monkeypatch.setattr("app.agent.report_chat_copilot_agent.resolve_report_selection", selection)
    monkeypatch.setattr("app.agent.report_chat_copilot_agent._cache_get_json", AsyncMock(return_value=None))
    await ReportChatCopilotAgent().chat(
        market="CN", symbol="000001", ts_code="000001.SZ", question="报告盈利能力", db=None,
        force_refresh=True, use_memory=False,
    )
    selection.assert_awaited_once()
    assert selection.await_args.kwargs["ts_code"] == "000001.SZ"


@pytest.mark.asyncio
async def test_valid_bse_code_is_not_rerouted_to_an_unsupported_quote_feed(monkeypatch) -> None:
    feed = MagicMock(side_effect=AssertionError("unqualified fallback must not execute"))
    monkeypatch.setattr(stock_data_service, "get_quote_optional", feed)
    monkeypatch.setattr(stock_data_service, "get_kline_for_agent", feed)
    for tool in (GetQuoteTool(), GetKlineSummaryTool()):
        result = await tool.run(None, market="CN", symbol="920002", ts_code="920002.BJ")
        assert not result.ok and result.error == "MARKET_DATA_EXCHANGE_UNSUPPORTED"
    feed.assert_not_called()
