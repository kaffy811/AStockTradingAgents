"""Actual dispatch + JSON/SSE + immutable market-news replay in isolated PG."""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from tests.test_chat_round2_turns import turn_env, turn_app  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_open_intent import master, market_payload


@pytest.mark.parametrize('protocol', ['messages', 'messages/stream'])
async def test_actual_market_news_dispatch_persists_and_replays_without_new_retrieval(turn_env, monkeypatch, protocol):
    from app.agents import chat_orchestrator as actual
    from app.services.news_data_service import news_data_service
    from app.routers import chat
    sessions,_,owner,outsider,sid=turn_env
    monkeypatch.setattr(chat,'process_message',actual.process_message)
    monkeypatch.setattr(actual,'_write_memory_from_result',AsyncMock())
    provider=Mock(return_value=market_payload(datetime.now(timezone.utc)))
    monkeypatch.setattr(news_data_service,'get_stock_news',provider)
    denied=Mock(side_effect=AssertionError('no model'))
    monkeypatch.setattr('app.llm.factory.get_llm_client',denied)
    route=f'/api/v1/chat/sessions/{sid}';key=str(uuid4())
    async with turn_app(sessions,owner) as api:
        response=await api.post(f'{route}/{protocol}',json={'content':'给我点实时新闻','client_turn_id':key})
        assert response.status_code==200
        saved=(await api.get(f'{route}/turns/{key}')).json()['result']
        assert saved['metadata']['route']=='market_news'
        assert saved['metadata']['task_completion']=='partial'
        assert 'A股市场合成测试报道' in saved['answer']
        history=(await api.get(route)).json()['messages'][-1]
        evidence_url=f"{route}/messages/{history['message_id']}/evidence"
        evidence=(await api.get(evidence_url)).json()
        assert evidence['payload']['version']==7 and evidence['payload']['kind']=='market_news'
        expected=evidence['payload_sha256']
        again=await api.post(f'{route}/messages',json={'content':'给我点实时新闻','client_turn_id':key})
        assert again.status_code==200
        assert (await api.get(evidence_url)).json()['payload_sha256']==expected
        assert (await api.get(route)).json()['messages'][-1]['content']==history['content']
    provider.assert_called_once();denied.assert_not_called()
    async with turn_app(sessions,outsider) as api:
        assert (await api.get(evidence_url)).status_code==404
