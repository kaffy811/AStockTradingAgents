"""Real private DB; synthetic market batches and controlled quote adapters."""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


async def test_market_snapshot_replays_without_provider_and_rejects_other_account(turn_env, monkeypatch):
    from app.agents import chat_orchestrator as orch
    from app.agents.chat_tools.tool_result import ToolResult
    from app.routers import chat
    from app.llm import factory
    from types import SimpleNamespace
    sessions, _, owner, outsider, sid = turn_env
    monkeypatch.setattr(chat, "process_message", orch.process_message)
    model = Mock(side_effect=AssertionError("no model"))
    monkeypatch.setattr(factory, "get_llm_client", model)
    entity = SimpleNamespace(market="CN", symbol="600519", ts_code="600519.SH", short_name="fixture")
    monkeypatch.setattr(orch.security_entity_resolver, "resolve", AsyncMock(return_value={"entities": [entity]}))
    tools = AsyncMock(return_value=ToolResult(ok=True, tool_name="get_quote_tool", summary="fixture quote", data={
        "market": "CN", "symbol": "600519", "ts_code": "600519.SH", "provider": "fixture_quote",
        "price": "123.45", "currency": "CNY", "as_of": datetime.now(timezone.utc).isoformat(),
    }))
    monkeypatch.setattr(orch._registry, "call", tools)
    base = f"/api/v1/chat/sessions/{sid}"
    body = {"content": "600519当前行情", "client_turn_id": str(uuid4())}
    async with turn_app(sessions, owner) as api, turn_app(sessions, outsider) as foreign:
        streamed = await api.post(base + "/messages/stream", json=body)
        assert streamed.status_code == 200
        answer = (await api.post(base + "/messages", json=body)).json()
        assert answer["metadata"]["evidence_available"] is True
        evidence = base + f"/messages/{answer['assistant_message_id']}/evidence"
        snapshot = (await api.get(evidence)).json()
        assert snapshot["payload"]["version"] == 6
        assert snapshot["payload"]["market"][0]["facts"][0]["value"] == "123.45"
        tools.side_effect = AssertionError("replay cannot call provider")
        assert (await api.get(evidence)).json() == snapshot
        assert (await api.get(base)).json()["messages"][-1]["metadata"] == answer["metadata"]
        assert (await api.post(base + "/messages", json=body)).json() == answer
        assert (await foreign.get(evidence)).status_code == 404
    tools.assert_awaited_once(); model.assert_not_called()


async def test_readiness_verifies_existing_batch_but_never_claims_all_market_or_quote_ready(turn_env):
    from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
    from app.services.chat_data_readiness import chat_data_readiness
    from tests.test_industry_market_brief import fixture, NOW
    sessions, _, _, _, _ = turn_env
    batch, quotes = fixture()
    async with sessions.begin() as db:
        connection = await db.connection()
        for table in (SharedDailyBatch.__table__, SharedDailyQuote.__table__):
            await connection.run_sync(lambda conn: table.create(conn, checkfirst=True))
        db.add(SharedDailyBatch(id=batch.id, trade_date=batch.trade_date, state="published",
                               fetched_at=batch.fetched_at, published_at=batch.published_at,
                               coverage=batch.coverage, input_hash=batch.input_hash))
        await db.flush()
        db.add_all(SharedDailyQuote(batch_id=batch.id, ts_code=code, values=values) for code, values in quotes.items())
    async with sessions() as db:
        result = await chat_data_readiness(db, cutoff=NOW)
    assert result["status"] == "partial"
    assert result["is_process_readiness"] is False
    assert result["provider_calls"] == result["model_calls"] == 0
    assert result["capabilities"]["industry_market"]["verified_sample_industries"] == 2
    assert result["capabilities"]["industry_market"]["is_official_industry_index"] is False
    assert result["capabilities"]["quote"]["status"] == "requires_request_validation"
    assert result["capabilities"]["news"]["coverage_complete"] is False


async def test_readiness_db_failure_is_explained_and_does_not_leak_error():
    from app.services.chat_data_readiness import chat_data_readiness
    db = AsyncMock()
    db.scalar.side_effect = OSError("private credentials or database details")
    result = await chat_data_readiness(db)
    assert result["status"] == "unavailable"
    assert result["capabilities"]["industry_market"]["reason_code"] == "DATA_READINESS_QUERY_FAILED"
    assert "private credentials" not in str(result)
    db.rollback.assert_awaited_once()
