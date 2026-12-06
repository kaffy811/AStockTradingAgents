"""Real private PostgreSQL replay with fictional rule documents and test auth."""
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_broker_policy_retrieval import doc


@pytest.mark.parametrize('protocol',['messages','messages/stream'])
async def test_policy_commits_versioned_snapshot_and_replays_across_protocols(turn_env, tmp_path, monkeypatch, protocol):
    from app.services import broker_policy_service as service
    from app.agents import chat_orchestrator as chat
    from app.llm import factory
    sessions, _, owner, outsider, sid = turn_env
    file=tmp_path/'fictional-policy.json'
    file.write_text(json.dumps({'allowed_hosts':{'fixture-broker':['rules.example.test']},
        'institution_aliases':{'测试券商':'fixture-broker'}, 'documents':[doc().model_dump(mode='json')]}))
    monkeypatch.setattr(service.settings,'broker_policy_corpus_path',str(file))
    monkeypatch.setattr(service.settings,'broker_policy_tenant_id','test')
    forbidden=AsyncMock(side_effect=AssertionError('policy must not use stock tools or skills'))
    monkeypatch.setattr(chat._registry,'call',forbidden)
    monkeypatch.setattr(chat._skill_registry,'run',forbidden)
    model=Mock(side_effect=AssertionError('extractive rule answer has no model call'))
    monkeypatch.setattr(factory,'get_llm_client',model)
    lookup=Mock(wraps=service.answer_broker_policy)
    monkeypatch.setattr(service,'answer_broker_policy',lookup)
    route=f'/api/v1/chat/sessions/{sid}'
    key=str(uuid4())
    body={'content':'测试券商A股现金账户出金手续费多少钱','client_turn_id':key}
    async with turn_app(sessions,owner) as api, turn_app(sessions,outsider) as foreign:
        first=await api.post(f'{route}/{protocol}',json=body)
        assert first.status_code==200
        saved=(await api.post(f'{route}/messages',json=body)).json()
        assert saved['metadata']['response_kind']=='policy'
        assert saved['metadata']['as_of'] and saved['metadata']['coverage']=='broker_policy'
        assert '测试费表A' in saved['answer']
        history=(await api.get(route)).json()['messages'][-1]
        assert history['metadata']==saved['metadata']
        url=f"{route}/messages/{saved['assistant_message_id']}/evidence"
        snapshot=(await api.get(url)).json()['payload']
        assert snapshot['version']==4 and snapshot['kind']=='broker_policy'
        assert snapshot['records'][0]['revision']==1
        assert snapshot['records'][0]['institution']=='fixture-broker'
        assert (await foreign.get(url)).status_code==404
        # Changing today's corpus cannot change an already committed snapshot.
        file.write_text('{corrupted after turn}')
        assert (await api.get(url)).json()['payload']==snapshot
        assert (await api.post(f'{route}/messages',json=body)).json()==saved
    assert lookup.call_count==1
    forbidden.assert_not_awaited();model.assert_not_called()
