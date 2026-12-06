"""Regressions for the extended R6 review at the actual Chat entry points."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.agent import report_chat_copilot_agent as copilot
from app.agent.report_context import resolve_report_selection
from app.agents import chat_orchestrator
from app.agents.chat_tools.stock_tools import GetQuoteTool
from app.agents.financial_agent import FinancialAgent
from app.services import stock_cache_service as cache
from app.services.chat_evidence import build_evidence_payload
from app.services.conversation_memory_service import MemoryContext
from app.services.report_rag_service import ReportRagService
from app.services.research_availability import HISTORICAL_UNAVAILABLE
from tests.test_chat_review_r4 import ReportRows, resolver
from tests.test_chat_review_r5 import _semi, quote_chain, anomaly_tools
from tests.test_phase7e_p1_6_explicit_symbol_routing import _snapshot_for

_CN = {"market": "CN", "symbol": "600519"}
_DATES = ["2023.06.30", "2023-06-30", "2023年6月30日", "2023/06/30"]
_DATED_QUOTE = {"symbol": "600519", "trade_time": "2024-07-01 14:59:00", "price": -10}


@pytest.mark.asyncio
@pytest.mark.parametrize("period_text", _DATES)
@pytest.mark.parametrize("years", [[2024, 2023], [2023, 2024]])
async def test_copilot_uses_full_date_with_year_filters_and_report_id(monkeypatch, period_text, years) -> None:
    correct, wrong = _semi(1, 2023), _semi(2, 2024)
    question = f"报告期 {period_text} ROE是多少？"
    stale = await resolve_report_selection(db=ReportRows(wrong), question="2024年半年报", **_CN)
    monkeypatch.setattr(copilot, "_cache_get_json", AsyncMock(return_value=stale.metadata()))
    monkeypatch.setattr(copilot, "_cache_set_json", AsyncMock())
    rag = AsyncMock(return_value={"chunks": [], "provider": "fixture", "errors": []})
    monkeypatch.setattr(ReportRagService, "query", rag)
    agent = copilot.ReportChatCopilotAgent()

    bad_db = ReportRows(wrong)
    result = await agent.chat(**_CN, question=question, report_id=2, years=years, db=bad_db, use_memory=False)
    assert result["errors"] == ["explicit_report_period_mismatch"]
    assert result["error_code"] == "REPORT_PERIOD_CONFLICT"
    rag.assert_not_awaited()
    assert 2 in bad_db.statements[0].compile().params.values()

    for report_id, rows in ((None, (wrong, correct)), (1, (correct,))):
        db = ReportRows(*rows)
        await agent.chat(**_CN, question=question, report_id=report_id, years=years, db=db, use_memory=False)
        assert rag.await_args.kwargs["report_id"] == 1
        assert rag.await_args.kwargs["years"] == [2023]
        params = db.statements[0].compile().params.values()
        if report_id is None:
            assert "2023-06-30" in params and 2023 in params
        else:
            assert 1 in params


@pytest.mark.asyncio
@pytest.mark.parametrize("question,api_id", [
    ("report_id=1 的半年报 ROE是多少？", 2),
    ("财报ＩＤ：１ 的半年报 ROE是多少？", 2),
    ("report_id=1 和 report_id=2 的半年报 ROE", None),
    ("半年报 ROE " + "请核对。" * 125 + " report_id=1", 2),
    ("报告期 2023.02.30 的半年报 ROE", 2),
    ("报告期 2023.06.300 的半年报 ROE", 2),
    (f"报告期 2023.{'9' * 120}.30 的半年报 ROE", 2),
    ("report_id=2147483648 的半年报 ROE", None),
    ("2024 年半年报，报告期 2023.06.30 的 ROE", 2),
    ("报告期 2023.06.30 或 2023.12.31 的 ROE", 2),
])
async def test_conflicting_report_constraints_block_database_and_rag(monkeypatch, question, api_id) -> None:
    wrong = _semi(2, 2024)
    cached = await resolve_report_selection(db=ReportRows(wrong), question="2024年半年报", **_CN)
    monkeypatch.setattr(copilot, "_cache_get_json", AsyncMock(return_value=cached.metadata()))
    rag = AsyncMock()
    monkeypatch.setattr(ReportRagService, "query", rag)
    db = ReportRows(wrong)
    result = await copilot.ReportChatCopilotAgent().chat(
        **_CN, question=question, report_id=api_id, years=[2024, 2023], db=db, use_memory=False,
    )
    assert result["errors"] == ["explicit_period_conflict"]
    assert result["error_code"] == "REPORT_PERIOD_CONFLICT"
    assert not db.statements
    rag.assert_not_awaited()


@pytest.mark.asyncio
async def test_matching_text_and_api_ids_accept_cache_hit(monkeypatch) -> None:
    selected = await resolve_report_selection(
        db=ReportRows(_semi(1, 2023)), question="report_id=1，报告期 2023.06.30 半年报", **_CN,
    )
    assert selected.ok
    monkeypatch.setattr(copilot, "_cache_get_json", AsyncMock(
        side_effect=lambda key: selected.metadata() if key.startswith("report_chat:selection:") else None,
    ))
    rag = AsyncMock(return_value={"chunks": [], "provider": "fixture", "errors": []})
    monkeypatch.setattr(ReportRagService, "query", rag)
    db = ReportRows()
    await copilot.ReportChatCopilotAgent().chat(
        **_CN, question="report_id=1 的报告期 2023.06.30 ROE", report_id=1,
        years=[2024, 2023], db=db, use_memory=False,
    )
    assert len(db.statements) == 1
    assert db.statements[0].compile().params["id_1"] == 1
    assert rag.await_args.kwargs["report_id"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "600519 昨天收盘是多少？",
    "600519 昨日收盘价",
    "600519 前天收盘",
    "600519 前日收盘价",
    "600519 上周收盘是多少？",
    "600519 上星期五收盘",
    "600519 上个星期成交量",
    "600519 上一个交易日收盘",
    "600519 上周 K 线走势",
    "600519 closing price yesterday",
    "600519 close last week",
    "600519 PE previous trading day",
])
async def test_relative_history_cannot_use_latest_eod_or_default_kline(monkeypatch, query) -> None:
    gateway = AsyncMock(return_value=_snapshot_for("600519"))
    tools = AsyncMock()
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    monkeypatch.setattr(chat_orchestrator._registry, "call", tools)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
    assert not result.cards
    gateway.assert_not_awaited()
    tools.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("followup,rejected", [("那 PE 呢？", True), ("那 600519 最新收盘价呢？", False)])
async def test_relative_date_followup_and_explicit_return_to_current(monkeypatch, resolver, followup, rejected) -> None:
    memory = MemoryContext(
        resolved_query=followup,
        recent_messages=[
            {"role": "user", "snippet": "600519 上周收盘"},
            {"role": "user", "snippet": followup},
        ],
    )
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context", AsyncMock(return_value=memory))
    gateway = AsyncMock(return_value=_snapshot_for("600519"))
    monkeypatch.setattr(chat_orchestrator.tushare_eod_gateway, "get_company_snapshot", gateway)
    result = await chat_orchestrator.process_message(followup, None, uuid4(), session_id=uuid4())
    if rejected:
        assert result.metadata["error_code"] == HISTORICAL_UNAVAILABLE
        gateway.assert_not_awaited()
    else:
        assert result.metadata["route"] == "stock_eod_research"
        gateway.assert_awaited_once()


@pytest.mark.asyncio
async def test_direct_agent_rejects_prior_week_without_tools(monkeypatch) -> None:
    registry = SimpleNamespace(call=AsyncMock())
    model = Mock()
    monkeypatch.setattr("app.llm.factory.get_llm_client", model)
    result = await FinancialAgent().run("600519 上周K线走势", None, registry)
    assert "未验证该历史时点" in result.answer_text
    registry.call.assert_not_awaited()
    model.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [False, True])
async def test_quote_without_publishable_values_skips_provider_and_cache(monkeypatch, quote_chain, cached) -> None:
    service, writes = quote_chain
    monkeypatch.setattr(service._eastmoney, "get_quote", Mock(return_value=_DATED_QUOTE))
    if cached:
        cache.set_quote_cache("CN", "600519", _DATED_QUOTE, "eastmoney", [])
        writes.reset_mock()
        assert service.get_quote("CN", "600519").data["price"] == 120.25
        assert writes.call_args.args[1]["provider"] == "sina"
        writes.reset_mock()
    result = await GetQuoteTool().run(None, **_CN)
    assert result.ok and result.data["provider"] == "sina"
    assert result.cards[0]["data"]["price"] == "120.25"
    assert service._sina.get_quote.call_count == 1 + int(cached)
    assert all(call.args == ("CN", "600519") for call in service._sina.get_quote.call_args_list)
    writes.assert_called_once()
    assert writes.call_args.args[1]["provider"] == "sina"


@pytest.mark.asyncio
@pytest.mark.parametrize("price,change,card_price,card_change", [
    (-10, 0, "—", "+0.00%"),
    ("1.2e2", None, "120", "—"),
    (120.25, "-1.235％", "120.25", "-1.24%"),
])
async def test_partial_and_normalized_quotes_agree_with_evidence(
    monkeypatch, anomaly_tools, quote_chain, price, change, card_price, card_change,
) -> None:
    service, _ = quote_chain
    monkeypatch.setattr(service._eastmoney, "get_quote", Mock(return_value={
        **_DATED_QUOTE, "price": price, "change_pct": change,
    }))
    result = await chat_orchestrator.process_message("600519为什么涨", None, uuid4())
    service._sina.get_quote.assert_not_called()
    card = result.cards[0]["data"]
    assert card["price"] == card_price and card["changePct"] == card_change
    facts = build_evidence_payload(result.metadata)["facts"]
    quote_facts = {fact["metric"]: Decimal(fact["value"]) for fact in facts if fact["provider"] == "eastmoney"}
    expected = {}
    if card_price != "—":
        expected["price"] = Decimal(card_price)
    if card_change != "—":
        expected["change_pct"] = Decimal(card_change[:-1])
    assert quote_facts == expected


@pytest.mark.asyncio
async def test_no_publishable_source_values_are_cached_or_used_in_anomaly(
    monkeypatch, anomaly_tools, quote_chain,
) -> None:
    service, writes = quote_chain
    monkeypatch.setattr(service._eastmoney, "get_quote", Mock(return_value=_DATED_QUOTE))
    service._sina.get_quote.return_value = {**_DATED_QUOTE, "price": float("inf"), "change_pct": True}
    service._tencent_quote.get_quote.side_effect = None
    service._tencent_quote.get_quote.return_value = {**_DATED_QUOTE, "price": "1e-100000", "change_pct": "2%%"}
    cache.set_quote_cache("CN", "600519", _DATED_QUOTE, "eastmoney", [])
    cache._store["quote:CN:600519"] = (cache._store["quote:CN:600519"][0], 0)
    writes.reset_mock()
    result = await chat_orchestrator.process_message("600519为什么涨", None, uuid4())
    assert "报价数据或观察时间暂不可用" in result.answer
    assert "-10" not in result.answer
    assert all("price" not in card["data"] for card in result.cards)
    facts = build_evidence_payload(result.metadata)["facts"]
    assert [fact["metric"] for fact in facts] == ["period_change_pct"]
    writes.assert_not_called()
    service._tencent_quote.get_quote.assert_called_once()
