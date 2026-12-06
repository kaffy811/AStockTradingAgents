"""R5 regressions through the report Copilot, Chat routing, quote chain and replay."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from tests.stream_turn_harness import stream_chat_message
from app.services import chat_turn_service
from app.services import chat_service
from app.agent import report_chat_copilot_agent as copilot
from app.agent.report_context import resolve_report_selection
from app.agents import chat_orchestrator
from app.agents.chat_tools.stock_tools import GetKlineSummaryTool, GetQuoteTool
from app.agents.chat_tools.tool_result import ToolResult
from app.agents.financial_agent import FinancialAgent
from app.models.chat import ChatEvidenceSnapshot
from app.models.report_document import ReportDocument
from app.services import stock_cache_service as cache
from app.services.chat_evidence import build_evidence_payload, replay_evidence
from app.services.conversation_memory_service import MemoryContext
from app.services.report_rag_service import ReportRagService
from app.services.research_availability import HISTORICAL_UNAVAILABLE
from app.services.stock_data_service import StockDataService
from tests.test_c16_financial_agent_phase1 import _MockLLM
from tests.test_chat_review_r4 import ReportRows, resolver
from tests.test_phase7e_p1_6_explicit_symbol_routing import _snapshot_for

_CN = {"market": "CN", "symbol": "600519"}
_OBSERVED = "2024-07-01 14:59:00"
_REPORT_QUERY = "2023 年半年报 ROE是多少？"


def _semi(report_id: int, year: int) -> ReportDocument:
    return ReportDocument(
        id=report_id, ts_code="600519.SH", report_year=year, report_type="semi",
        period_end=f"{year}-06-30", title=f"贵州茅台{year}年半年度报告",
        disclosure_date=f"{year}-08-01",
    )


@pytest.mark.asyncio
async def test_copilot_uses_explicit_year_for_sql_rag_and_permutation_cache_hit(monkeypatch) -> None:
    correct, wrong = _semi(1, 2023), _semi(2, 2024)
    stale = await resolve_report_selection(db=ReportRows(wrong), question="2024年半年报", **_CN)
    selected_cache: dict = {}
    read_keys: list[str] = []

    async def cache_get(key: str) -> dict | None:
        if not key.startswith("report_chat:selection:"):
            return None
        read_keys.append(key)
        return selected_cache.get(key, stale.metadata())

    async def cache_set(key: str, value: dict, ttl: int) -> None:
        if key.startswith("report_chat:selection:"):
            selected_cache[key] = value

    monkeypatch.setattr(copilot, "_cache_get_json", cache_get)
    monkeypatch.setattr(copilot, "_cache_set_json", cache_set)
    rag = AsyncMock(return_value={"chunks": [], "provider": "fixture", "errors": []})
    monkeypatch.setattr(ReportRagService, "query", rag)
    agent = copilot.ReportChatCopilotAgent()
    for years in ([2024, 2023], [2023, 2024]):
        db = ReportRows(wrong, correct)
        await agent.chat(**_CN, question=_REPORT_QUERY, years=years, db=db, use_memory=False)
        assert rag.await_args.kwargs["report_id"] == 1
        if years[0] == 2024:
            assert len(db.statements) == 2
            params = db.statements[0].compile().params
            assert 2023 in params.values() and "2023-06-30" in params.values()
            assert 2024 not in params.values()
        else:
            assert len(db.statements) == 1
        assert db.statements[-1].compile().params["id_1"] == 1
        assert db.statements[-1].get_execution_options()["populate_existing"] is True
    assert rag.await_count == 2
    assert len(read_keys) == 2 and read_keys[0] == read_keys[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("question,years,report_id,db_reads", [
    (_REPORT_QUERY, [2024], None, 0),
    ("半年报 ROE", [2024, 2023], None, 0),
    ("2023 年半年报与 2024 年半年报 ROE", [2024, 2023], None, 0),
    (_REPORT_QUERY, [2024, 2023], 2, 1),
    ("report_id=2 的半年报 ROE", [2023, 2022], None, 1),
])
async def test_copilot_conflicting_report_period_never_calls_rag(
    monkeypatch, question, years, report_id, db_reads,
) -> None:
    correct, wrong = _semi(1, 2023), _semi(2, 2024)
    cached = await resolve_report_selection(db=ReportRows(correct), question=_REPORT_QUERY, **_CN)
    monkeypatch.setattr(copilot, "_cache_get_json", AsyncMock(return_value=cached.metadata()))
    rag = AsyncMock()
    monkeypatch.setattr(ReportRagService, "query", rag)
    db = ReportRows(wrong, correct)
    result = await copilot.ReportChatCopilotAgent().chat(
        **_CN, question=question, years=years, report_id=report_id, db=db, use_memory=False,
    )
    assert result["rag_status"] == "unavailable"
    assert len(db.statements) == db_reads
    rag.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_report_id_can_select_one_of_allowed_years(monkeypatch) -> None:
    rag = AsyncMock(return_value={"chunks": [], "provider": "fixture", "errors": []})
    monkeypatch.setattr(ReportRagService, "query", rag)
    monkeypatch.setattr(copilot, "_cache_set_json", AsyncMock())
    await copilot.ReportChatCopilotAgent().chat(
        **_CN, question="report_id=1 的半年报 ROE", years=[2024, 2023],
        db=ReportRows(_semi(1, 2023)), use_memory=False, force_refresh=True,
    )
    assert rag.await_args.kwargs["report_id"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "2024年6月30日 600519 收盘是多少？",
    "600519 2024 年 6 月 30 日收盘价",
    "600519 2024 年 K 线走势",
    "600519 2024 K线走势",
    "600519 PE in 2024",
    "600519 closing price on 2024-06-30",
    "600519 20240630盘后行情",
    "600519 2024年半年报期间的K线走势",
])
async def test_historical_market_questions_make_no_latest_calls(monkeypatch, query) -> None:
    gateway, tools = AsyncMock(), AsyncMock()
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
    assert not result.cards
    gateway.assert_not_awaited()
    tools.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("anchor,previous_followup,followup,blocked", [
    ("600519 2024 年 6 月 30 日收盘", "", "那收盘呢？", True),
    ("600519 2024年K线走势", "", "那 K 线呢？", True),
    ("600519 2024年收盘", "那收盘呢？", "那 PE 呢？", True),
    ("600519 2024年收盘", "", "那 600519 最新收盘价呢？", False),
    ("600519 2024年收盘", "", "那一只股票 600519 最新收盘价呢？", False),
    ("600519 2024年半年报 ROE", "", "那 600519 收盘价呢？", False),
])
async def test_historical_followup_checks_prior_user_turn_before_latest_route(
    monkeypatch, resolver, anchor, previous_followup, followup, blocked,
) -> None:
    messages = [anchor, previous_followup, followup]
    memory = MemoryContext(
        resolved_query=followup,
        recent_messages=[{"role": "user", "snippet": q} for q in messages if q],
    )
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context", AsyncMock(return_value=memory))
    gateway = AsyncMock(return_value=_snapshot_for("600519"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    tools = AsyncMock()
    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    result = await chat_orchestrator.process_message(followup, None, uuid4(), session_id=uuid4())
    if blocked:
        assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
        gateway.assert_not_awaited()
    else:
        assert result.metadata["route"] == "stock_eod_research"
        gateway.assert_awaited_once()
    tools.assert_not_awaited()


@pytest.mark.asyncio
async def test_direct_financial_agent_rejects_historical_default_kline(monkeypatch) -> None:
    registry = SimpleNamespace(call=AsyncMock())
    llm = Mock()
    monkeypatch.setattr("app.llm.factory.get_llm_client", llm)
    result = await FinancialAgent().run("600519 2024年K线走势", None, registry)
    assert "未验证该历史时点" in result.answer_text
    assert not result.verified_facts
    registry.call.assert_not_awaited()
    llm.assert_not_called()


@pytest.fixture
def quote_chain(monkeypatch) -> tuple[StockDataService, Mock]:
    monkeypatch.setattr(cache, "_store", {})
    monkeypatch.setattr(cache, "_stale_store", {})
    monkeypatch.setattr(cache.cache_service, "sync_get_json", Mock(return_value=None))
    write = Mock()
    monkeypatch.setattr(cache.cache_service, "sync_set_json", write)
    service = StockDataService()
    monkeypatch.setattr("app.agents.chat_tools.stock_tools.stock_data_service", service)
    monkeypatch.setattr("app.data.providers.eastmoney_provider._fetch_json", Mock(return_value={
        "rc": 0, "data": {"f57": "600519", "f43": 12345, "f60": 12200, "f170": 118},
    }))
    monkeypatch.setattr(service._sina, "get_quote", Mock(return_value={
        "symbol": "600519", "price": 120.25, "trade_time": _OBSERVED, "change_pct": 1.25,
    }))
    monkeypatch.setattr(service._tencent_quote, "get_quote", Mock(side_effect=AssertionError("unexpected Tencent")))
    return service, write


@pytest.mark.asyncio
@pytest.mark.parametrize("preexisting", [False, True])
async def test_chat_quote_revalidates_provider_on_each_observation_cutoff(
    monkeypatch, quote_chain, preexisting,
) -> None:
    service, write = quote_chain
    if preexisting:
        cache.set_quote_cache("CN", "600519", {"symbol": "600519", "price": 123.45}, "eastmoney", [])
        monkeypatch.setattr(cache.cache_service, "sync_get_json", Mock(return_value={
            "data": {"symbol": "600519", "price": 123.45}, "provider": "eastmoney",
        }))
        write.reset_mock()
        assert service.get_quote("CN", "600519").data["price"] == 120.25
        assert write.call_args.args[1]["provider"] == "sina"
        write.reset_mock()

    result = await GetQuoteTool().run(None, **_CN)
    assert result.ok and result.data["provider"] == "sina"
    assert result.data["as_of"] == "2024-07-01T06:59:00+00:00"
    assert result.cards[0]["data"]["price"] == "120.25"
    # get_quote_optional(observation_cutoff=...) requests refresh even when
    # a prior cache entry exists; each Chat query obtains a new snapshot.
    assert result.cards[0]["data"]["quoteStatus"] == "snapshot"
    write.assert_called_once()
    assert write.call_args.args[1]["provider"] == "sina"

    refreshed = await GetQuoteTool().run(None, **_CN)
    assert refreshed.ok and refreshed.cards[0]["data"]["quoteStatus"] == "snapshot"
    assert service._sina.get_quote.call_count == 2 + int(preexisting)
    assert all(call.args == ("CN", "600519") for call in service._sina.get_quote.call_args_list)
    service._tencent_quote.get_quote.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("valid_stale", [False, True])
async def test_chat_quote_stale_recheck_or_no_values(monkeypatch, quote_chain, valid_stale) -> None:
    service, write = quote_chain
    cached = {"symbol": "600519", "price": 120.25, "trade_time": _OBSERVED if valid_stale else None}
    cache.set_quote_cache("CN", "600519", cached, "sina", [])
    key = "quote:CN:600519"
    cache._store[key] = (cache._store[key][0], 0)
    write.reset_mock()
    monkeypatch.setattr(cache.cache_service, "sync_get_json", Mock(return_value={
        "data": {"symbol": "600519", "price": 99}, "provider": "eastmoney",
    }))
    service._sina.get_quote.return_value = {**cached, "symbol": "300750"}
    service._tencent_quote.get_quote.side_effect = None
    service._tencent_quote.get_quote.return_value = {**cached, "currency": "USD", "trade_time": _OBSERVED}
    proxy = Mock(return_value={"symbol": "600519", "price": 77, "as_of": _OBSERVED})
    monkeypatch.setattr(service, "_kline_proxy_quote", proxy)
    result = await GetQuoteTool().run(None, **_CN)
    assert result.ok is valid_stale
    if valid_stale:
        assert result.data["stale"] is True and result.data["cached"] is True
        assert result.cards[0]["data"]["quoteStatus"] == "stale"
    else:
        assert not result.data and not result.cards
        assert "120.25" not in result.summary
    write.assert_not_called()
    proxy.assert_not_called()


@pytest.fixture
def anomaly_tools(monkeypatch, resolver, quote_chain) -> Mock:
    bars = Mock(return_value=[
        {"date": "2024-06-27", "close": 100, "provider": "eastmoney_kline"},
        {"date": "2024-06-28", "close": 110, "provider": "eastmoney_kline"},
    ])
    service, _ = quote_chain
    monkeypatch.setattr(service, "get_kline_for_agent", bars)
    monkeypatch.setattr("app.llm.factory.get_llm_client",
                        lambda: _MockLLM(chunks=[{"type": "answer", "content": '{"claims":[]}'}]))

    async def call(tool_name: str, db, **kwargs) -> ToolResult:
        if tool_name == "get_quote_tool":
            return await GetQuoteTool().run(db, **kwargs)
        if tool_name == "get_kline_summary_tool":
            return await GetKlineSummaryTool().run(db, **kwargs)
        return ToolResult(ok=False, tool_name=tool_name, summary="fixture")

    monkeypatch.setattr(chat_orchestrator._registry, "call", call)
    return bars


@pytest.mark.asyncio
async def test_anomaly_and_general_chat_publish_same_recomputable_interval(anomaly_tools) -> None:
    for query in ("600519为什么涨", "600519 K线走势", "600519 近20日 K线走势"):
        result = await chat_orchestrator.process_message(query, None, uuid4())
        assert "10.00%" in result.answer
        payload = build_evidence_payload(result.metadata)
        interval = next(f for f in payload["facts"] if f["metric"] == "period_change_pct")
        change = (Decimal(interval["end_close"]) / Decimal(interval["start_close"]) - 1) * 100
        assert change == Decimal(interval["value"]) == 10
        assert interval["interval_start"].startswith("2024-06-27")
        assert interval["period"].startswith("2024-06-28")
        assert interval["provider"] == "eastmoney_kline" and interval["ts_code"] == "600519.SH"
        if query.endswith("为什么涨"):
            price = next(f for f in payload["facts"] if f["metric"] == "price")
            assert price["value"] == result.cards[0]["data"]["price"] == "120.25"
            assert price["period"] == result.cards[0]["data"]["asOf"]
            assert price["provider"] == "sina" and "120.25 CNY" in result.answer
    assert anomaly_tools.call_count == 3


@pytest.mark.asyncio
async def test_anomaly_with_no_eligible_quote_or_kline_publishes_no_market_values(
    anomaly_tools, quote_chain,
) -> None:
    service, _ = quote_chain
    service._sina.get_quote.return_value = {"symbol": "600519", "price": 120.25}
    anomaly_tools.return_value[-1]["close"] = -10
    result = await chat_orchestrator.process_message("600519为什么涨", None, uuid4())
    assert not build_evidence_payload(result.metadata)
    assert "120.25" not in result.answer and "120.25" not in str(result.cards)
    assert "-110" not in result.answer and "price" not in result.cards[0]["data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("commit_fails", [False, True])
async def test_anomaly_stream_persists_before_publishing_and_replays_evidence(
    monkeypatch, anomaly_tools, commit_fails,
) -> None:
    sid, uid = uuid4(), uuid4()
    rows: list = []
    db = AsyncMock()
    db.add = rows.append

    async def flush() -> None:
        rows[0].id = rows[0].id or uuid4()

    db.flush.side_effect = flush
    db.commit.side_effect = [None, RuntimeError("fixture commit failure") if commit_fails else None]
    monkeypatch.setattr(chat_service, "save_user_message", AsyncMock(return_value=SimpleNamespace(id=uuid4())))
    monkeypatch.setattr(chat_service, "maybe_update_session_title", AsyncMock(return_value=None))
    monkeypatch.setattr(chat_service, "update_session_last_message", AsyncMock())
    monkeypatch.setattr(chat_turn_service, "_write_memory_from_result", AsyncMock())
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context",
                        AsyncMock(return_value=MemoryContext(resolved_query="600519为什么涨")))
    wire = "".join([
        chunk async for chunk in stream_chat_message(sid, uid, "600519为什么涨", "zh-CN", db=db)
    ])

    msg, snapshot = rows
    assert isinstance(snapshot, ChatEvidenceSnapshot) and snapshot.message_id == msg.id
    assert msg.msg_metadata["evidence_available"]
    assert "10.00%" in msg.content and "120.25" in msg.content
    if commit_fails:
        assert "CHAT_TURN_EXECUTION_FAILED" in wire
        assert "10.00%" not in wire and "120.25" not in wire and "cards_delta" not in wire
        db.rollback.assert_awaited()
        return

    assert "10.00%" in wire and "120.25" in wire and "cards_delta" in wire
    snapshot.created_at = datetime.now(timezone.utc)

    async def execute(stmt):
        params = list(stmt.compile(dialect=postgresql.dialect()).params.values())
        assert msg.id in params and sid in params
        return SimpleNamespace(one_or_none=lambda: (msg, snapshot) if params.count(uid) == 2 else None)

    db.execute.side_effect = execute
    replay = await replay_evidence(db, sid, msg.id, uid)
    assert replay["payload"] == snapshot.payload
    assert await replay_evidence(db, sid, msg.id, uuid4()) is None
