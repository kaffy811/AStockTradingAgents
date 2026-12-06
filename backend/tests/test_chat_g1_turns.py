"""Private PostgreSQL/API contracts; provider/auth are controlled substitutes."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


@pytest.mark.parametrize("protocol", ["messages", "messages/stream"])
@pytest.mark.parametrize(("question", "state"), [
    ("割肉还是补仓", "safety_reframed"),
    ("我的委托是什么意思", "answered"),
    ("这个呢", "needs_clarification"),
])
async def test_business_state_matches_json_sse_turn_and_history(turn_env, monkeypatch, protocol, question, state):
    from app.agents import chat_orchestrator as orch
    from app.routers import chat
    from app.llm import factory
    sessions, _, owner, _, sid = turn_env
    monkeypatch.setattr(chat, "process_message", orch.process_message)
    forbidden = Mock(side_effect=AssertionError("no model calls"))
    monkeypatch.setattr(factory, "get_llm_client", forbidden)
    tools = AsyncMock(side_effect=AssertionError("no market tool for support"))
    monkeypatch.setattr(orch._registry, "call", tools)
    route = f"/api/v1/chat/sessions/{sid}"
    body = {"content": question, "client_turn_id": str(uuid4())}
    async with turn_app(sessions, owner) as api:
        first = await api.post(f"{route}/{protocol}", json=body)
        assert first.status_code == 200
        saved = (await api.post(f"{route}/messages", json=body)).json()
        turn = (await api.get(f"{route}/turns/{body['client_turn_id']}")).json()
        history = (await api.get(route)).json()["messages"][-1]
        assert turn["result"] == saved
        assert history["metadata"] == saved["metadata"]
        assert saved["metadata"]["task_completion"] == state
        assert saved["metadata"]["execution_state"] == "finished"
        assert saved["metadata"]["fulfillment"] == ("fulfilled" if state == "answered" else "unavailable")
        if protocol.endswith("stream"):
            assert state in first.text
    tools.assert_not_awaited(); forbidden.assert_not_called()


async def test_unique_subject_survives_support_followup_and_explicit_new_subject_wins(turn_env, monkeypatch):
    from app.agents import chat_orchestrator as orch
    from app.agents.chat_tools.tool_result import ToolResult
    from app.routers import chat
    from app.llm import factory
    sessions, _, owner, _, sid = turn_env
    monkeypatch.setattr(chat, "process_message", orch.process_message)
    monkeypatch.setattr(factory, "get_llm_client", Mock(side_effect=AssertionError("no model")))

    async def resolve(db, query, **kwargs):
        if query == "它现在多少钱":
            return {"entities": [], "ambiguity": False}
        symbol = "000333" if "000333" in query else "600519"
        return {"entities": [SimpleNamespace(market="CN", symbol=symbol, ts_code=symbol + ".SH" if symbol == "600519" else symbol + ".SZ", short_name="fixture")], "ambiguity": False}

    async def quote(tool_name, db, **kwargs):
        return ToolResult(ok=True, tool_name=tool_name, summary="isolated quote", data={
            "market": "CN", "symbol": kwargs["symbol"], "ts_code": kwargs["ts_code"],
            "price": "123.45", "currency": "CNY", "provider": "fixture_quote", "change_pct": "+1.00%",
            "as_of": datetime.now(timezone.utc).isoformat(), "cached": False, "stale": False,
        })

    monkeypatch.setattr(orch.security_entity_resolver, "resolve", AsyncMock(side_effect=resolve))
    tools = AsyncMock(side_effect=quote)
    monkeypatch.setattr(orch._registry, "call", tools)
    route = f"/api/v1/chat/sessions/{sid}/messages"
    async with turn_app(sessions, owner) as api:
        for question, symbol in [("600519当前行情", "600519"), ("它现在多少钱", "600519"),
                                 ("先说集中度", None), ("继续", None), ("它现在多少钱", "600519"), ("000333当前行情", "000333"), ("它现在多少钱", "000333")]:
            response = await api.post(route, json={"content": question, "client_turn_id": str(uuid4())})
            assert response.status_code == 200
            result = response.json()
            if symbol:
                assert result["metadata"]["task_completion"] == "answered", (question, result["metadata"], result["answer"])
                assert tools.await_args.kwargs["symbol"] == symbol
            elif question == "继续":
                assert result["metadata"]["task_completion"] == "needs_clarification"
            else:
                assert "同一时点" in result["answer"]
                assert result["metadata"]["task_completion"] == "safety_reframed"
    assert tools.await_count == 5
