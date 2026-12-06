"""Presentation-only removal must preserve server-owned queryable JSONB state."""
from uuid import UUID,uuid4
import pytest
from sqlalchemy import select
from app.agents.chat_orchestrator import OrchestratorResult
from app.agents.chat_task_contract import TaskOutcome,apply_task_outcomes
from app.models.chat import ChatMessage
from tests.test_chat_round2_turns import turn_app,turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401

@pytest.mark.parametrize('protocol',['messages','messages/stream'])
@pytest.mark.parametrize('state',['answered','partial','unavailable'])
async def test_hidden_status_remains_in_jsonb_and_history(turn_env,monkeypatch,protocol,state):
    from app.routers import chat
    sessions,_,owner,outsider,sid=turn_env
    metadata=apply_task_outcomes({
        'response_kind':'industry_market','reason_code':'INDUSTRY_MARKET_LATEST_ONLY',
        'as_of':'2026-11-17T08:10:00+00:00','coverage':'industry_market_samples',
    },[TaskOutcome(task_id='industry_market',kind='industry_market',state=state)])
    async def answer(**kwargs):
        return OrchestratorResult(answer='固定正文，不调用模型或供应商。',metadata=metadata)
    monkeypatch.setattr(chat,'process_message',answer)
    route=f'/api/v1/chat/sessions/{sid}';key=str(uuid4())
    async with turn_app(sessions,owner) as api:
        response=await api.post(f'{route}/{protocol}',json={'content':'固定测试问题','client_turn_id':key})
        assert response.status_code==200
        replay=(await api.get(f'{route}/turns/{key}')).json()['result']
        history=(await api.get(route)).json()['messages'][-1]
        assert replay['metadata']['task_completion']==state
        assert history['metadata']['task_completion']==state
        assert (await api.post(f'{route}/messages',json={'content':'固定测试问题','client_turn_id':key})).json()['metadata']==replay['metadata']
    async with sessions() as db:
        saved=await db.scalar(select(ChatMessage).where(ChatMessage.session_id==sid,ChatMessage.role=='assistant'))
        assert saved is not None
        for name in ('fulfillment','task_completion','execution_state','task_outcomes','response_kind','reason_code','as_of','coverage'):
            assert saved.msg_metadata[name]==metadata[name]
    async with turn_app(sessions,outsider) as api:
        assert (await api.get(route)).status_code==404
