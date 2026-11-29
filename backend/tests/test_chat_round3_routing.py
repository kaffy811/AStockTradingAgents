"""Frozen dispatch samples for the official PDF and compound paths."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.agent_runtime import shadow_correlation
from app.agent_runtime.shadow_diagnostics import pi_shadow_diagnostics_sink
from app.agent_runtime.shadow_runner import pi_compatible_shadow_runner
from app.agents import chat_orchestrator as orchestration
from app.agents.chat_planner.base import ExecutionResult
from app.agents.chat_skills.base import SkillResult
from app.services.conversation_memory_service import MemoryContext, ResolvedEntity
from app.services.official_report_domain_service import official_report_domain_service

PDF = "https://static.cninfo.com.cn/finalpage/fixture.pdf"


@pytest.fixture(autouse=True)
def runtime_modes(monkeypatch):
    monkeypatch.setattr(orchestration.settings, "chat_runtime_mode", "legacy")
    monkeypatch.setattr(orchestration.settings, "agent_executor_mode", "legacy")
    monkeypatch.setattr(orchestration.settings, "pi_agent_shadow_enabled", False)
    monkeypatch.setattr("app.agents.orchestrator.financial_orchestrator.is_orchestrator_enabled", lambda: False)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["early", "resolved"])
@pytest.mark.parametrize("shadow_enabled", [False, True])
async def test_pdf_routes_share_business_result_and_shadow_correlation(monkeypatch, stage, shadow_enabled) -> None:
    hint = {"market": "CN", "symbol": "600519", "ts_code": "600519.SH", "name": "贵州茅台"}
    raw = "贵州茅台 年报PDF" if stage == "early" else "该公司年报PDF"
    effective = "贵州茅台 年报PDF"
    memory = MemoryContext(resolved_query=effective)
    build_memory = AsyncMock(return_value=memory)
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context", build_memory)
    resolver = AsyncMock(return_value={"primary_entity": hint, "resolver_result_count": 1})
    monkeypatch.setattr(orchestration, "_resolve_current_query_entities", resolver)
    monkeypatch.setattr(orchestration, "_recent_unambiguous_report_entity_hint", AsyncMock(return_value={}))
    monkeypatch.setattr(orchestration, "_unambiguous_report_entity_hint", lambda query: hint if query == effective else {})
    report_lookup = AsyncMock(return_value=[{"report_id": 15, "report_year": 2024, "pdf_url": PDF}])
    monkeypatch.setattr(official_report_domain_service, "list_official_annual_reports", report_lookup)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", MagicMock())
    shadow = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(pi_compatible_shadow_runner, "run_official_report_pdf_shadow_with_new_session", shadow)
    if shadow_enabled:
        monkeypatch.setattr(orchestration.settings, "agent_executor_mode", "pi_compatible_shadow")
        monkeypatch.setattr(orchestration.settings, "pi_agent_shadow_enabled", True)
        monkeypatch.setattr(orchestration.settings, "pi_agent_allowed_agents", "official_report_pdf_pi_v1")
    correlation = {"request_trace_id": "fixture-trace", "shadow_run_id": "fixture-run"}
    monkeypatch.setattr(shadow_correlation, "current_correlation", lambda: correlation)
    diagnostics = MagicMock()
    monkeypatch.setattr(pi_shadow_diagnostics_sink, "record", diagnostics)
    notified = asyncio.Event()

    async def callback(result):
        assert result["status"] == "success"
        notified.set()

    progress = AsyncMock()
    result = await orchestration.process_message(
        raw, SimpleNamespace(), uuid4(), event_callback=progress, shadow_result_callback=callback,
    )
    assert result.metadata["status"] == "completed"
    assert result.metadata["context_delta"]["report_id"] == "15"
    assert result.metadata["context_delta"]["period"] == "2024"
    assert result.metadata["skill_data"]["report_context"]["symbol"] == "600519"
    assert PDF in result.answer and "2024" in result.answer
    assert [event["name"] for event in result.tool_events] == ["get_official_reports"]
    report_lookup.assert_awaited_once()
    assert report_lookup.await_args.kwargs["ts_code"] == "600519.SH"
    assert build_memory.await_count == resolver.await_count == (stage == "resolved")
    assert [call.args[1]["intent"] for call in progress.await_args_list
            if call.args[0] == "intent_detected"].count("official_report_pdf_direct") == 1
    decision = next(call.args[1] for call in progress.await_args_list if call.args[0] == "intent_detected")
    assert decision["route"] == "official_report_pdf_direct"
    assert decision["reason_code"] == ("PDF_SUBJECT_RESOLVED" if stage == "resolved" else "PDF_SUBJECT_ALREADY_KNOWN")
    if shadow_enabled:
        await asyncio.wait_for(notified.wait(), 1)
        shadow.assert_awaited_once()
        diagnostics.assert_called_once()
        assert shadow.await_args.kwargs["normalized_query"] == effective
        assert shadow.await_args.kwargs["memory_context"] is (memory if stage == "resolved" else None)
        assert shadow.await_args.kwargs["correlation"] == diagnostics.call_args.kwargs["correlation"] == correlation
    else:
        shadow.assert_not_called()
        diagnostics.assert_not_called()


@pytest.mark.asyncio
async def test_compound_executes_actual_plan(monkeypatch) -> None:
    query = "为什么涨这么多然后重点看风险"
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context",
                        AsyncMock(return_value=MemoryContext(resolved_query=query)))
    monkeypatch.setattr(orchestration, "_resolve_current_query_entities", AsyncMock(return_value={}))
    executor = AsyncMock(return_value=ExecutionResult(ok=True, answer="样本：异动与风险", metadata={"planner_used": True}))
    monkeypatch.setattr(orchestration._executor, "execute", executor)
    progress = AsyncMock()
    result = await orchestration.process_message(query, None, uuid4(), event_callback=progress)
    assert result.answer == "样本：异动与风险"
    executor.assert_awaited_once()
    plan = executor.await_args.args[0]
    assert plan.intent_type == "anomaly_then_risk"
    assert len(plan.steps) == 3
    assert [call.args[1]["steps"] for call in progress.await_args_list if call.args[0] == "planner_started"] == [3]
    phases = [call.args[1]["phase"] for call in progress.await_args_list if call.args[0] == "thinking_event"]
    assert phases == ["problem_analysis", "planning"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "year", "error"), [
    ("贵州茅台官方2023年年报PDF", 2023, None),
    ("贵州茅台2022年年报PDF", 2022, "OFFICIAL_REPORT_NOT_FOUND"),
    ("贵州茅台2023及2024年年报PDF", None, "REPORT_PERIOD_CONFLICT"),
    ("贵州茅台2023 Q2 PDF", None, "REPORT_TYPE_UNSUPPORTED"),
])
async def test_pdf_locator_preserves_explicit_reporting_period(monkeypatch, query, year, error) -> None:
    report_lookup = AsyncMock(return_value=[{
        "report_id": 15, "report_year": 2023, "period_end": "2023-12-31", "pdf_url": PDF,
    }])
    monkeypatch.setattr(official_report_domain_service, "list_official_annual_reports", report_lookup)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", MagicMock())
    result = await orchestration.process_message(query, SimpleNamespace(), uuid4())
    assert result.metadata.get("error_code") == error
    if year is not None:
        report_lookup.assert_awaited_once()
        assert report_lookup.await_args.kwargs["requested_year"] == year
    else:
        report_lookup.assert_not_awaited()
    assert (PDF in result.answer) is (error is None)


@pytest.mark.asyncio
async def test_ambiguous_pdf_request_does_not_lookup_or_launch_shadow(monkeypatch) -> None:
    query = "贵州茅台和五粮液年报PDF"
    monkeypatch.setattr(orchestration.settings, "agent_executor_mode", "pi_compatible_shadow")
    monkeypatch.setattr(orchestration.settings, "pi_agent_shadow_enabled", True)
    monkeypatch.setattr(orchestration.settings, "pi_agent_allowed_agents", "official_report_pdf_pi_v1")
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context",
                        AsyncMock(return_value=MemoryContext(resolved_query=query)))
    monkeypatch.setattr(orchestration, "_resolve_current_query_entities", AsyncMock(return_value={
        "primary_entity": {"market": "CN", "symbol": "600519"}, "resolver_result_count": 2,
    }))
    locator, shadow = AsyncMock(), AsyncMock()
    monkeypatch.setattr(orchestration, "_handle_official_report_pdf_direct", locator)
    monkeypatch.setattr(pi_compatible_shadow_runner, "run_official_report_pdf_shadow_with_new_session", shadow)
    record = MagicMock()
    monkeypatch.setattr(pi_shadow_diagnostics_sink, "record", record)
    result = await orchestration.process_message(query, SimpleNamespace(), uuid4())
    assert result.metadata["error_code"] == "PDF_SUBJECT_AMBIGUOUS"
    assert result.metadata["context_delta"]["subjects"] == []
    locator.assert_not_awaited()
    shadow.assert_not_called()
    record.assert_called_once()
    assert record.call_args.kwargs["result"]["status"] == "skipped"


@pytest.mark.asyncio
async def test_metric_query_keeps_skill_path_in_shadow_mode(monkeypatch) -> None:
    query = "贵州茅台2023年半年报的加权ROE是多少"
    monkeypatch.setattr(orchestration.settings, "agent_executor_mode", "pi_compatible_shadow")
    monkeypatch.setattr(orchestration.settings, "pi_agent_shadow_enabled", True)
    monkeypatch.setattr(orchestration.settings, "pi_agent_allowed_agents", "official_report_pdf_pi_v1")
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context",
                        AsyncMock(return_value=MemoryContext(resolved_query=query)))
    monkeypatch.setattr(orchestration, "_resolve_current_query_entities", AsyncMock(return_value={}))
    skill = AsyncMock(return_value=SkillResult(ok=True, skill_name="report_explanation", answer="报告口径样本"))
    monkeypatch.setattr(orchestration._skill_registry, "run", skill)
    locator, shadow = AsyncMock(), AsyncMock()
    monkeypatch.setattr(orchestration, "_handle_official_report_pdf_direct", locator)
    monkeypatch.setattr(pi_compatible_shadow_runner, "run_official_report_pdf_shadow_with_new_session", shadow)
    record = MagicMock()
    monkeypatch.setattr(pi_shadow_diagnostics_sink, "record", record)
    progress = AsyncMock()
    result = await orchestration.process_message(query, SimpleNamespace(), uuid4(), event_callback=progress)
    assert result.answer == "报告口径样本"
    skill.assert_awaited_once()
    locator.assert_not_awaited()
    shadow.assert_not_called()
    assert record.call_args.kwargs["result"]["reason"] == "intent_not_official_report_pdf"
    assert any(call.args[1].get("reason_code") == "REPORT_METRIC_QUERY" for call in progress.await_args_list)


@pytest.mark.asyncio
async def test_pdf_locator_does_not_replace_explicit_unknown_symbol_with_memory(monkeypatch) -> None:
    query = "999999年报PDF"
    memory = MemoryContext(resolved_query=query, active_entities=[
        ResolvedEntity(type="stock", name="贵州茅台", code="600519", market="CN"),
    ])
    monkeypatch.setattr("app.services.conversation_memory_service.build_memory_context", AsyncMock(return_value=memory))
    monkeypatch.setattr(orchestration, "_resolve_current_query_entities", AsyncMock(return_value={}))
    recent = AsyncMock(return_value={"market": "CN", "symbol": "600519", "name": "贵州茅台"})
    locator = AsyncMock()
    monkeypatch.setattr(orchestration, "_recent_unambiguous_report_entity_hint", recent)
    monkeypatch.setattr(orchestration, "_handle_official_report_pdf_direct", locator)
    result = await orchestration.process_message(query, SimpleNamespace(), uuid4())
    assert result.metadata["error_code"] == "PDF_SUBJECT_UNRESOLVED"
    recent.assert_not_awaited()
    locator.assert_not_awaited()
