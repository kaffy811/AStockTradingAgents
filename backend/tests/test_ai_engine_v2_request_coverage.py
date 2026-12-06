"""Whole-question completion regressions, outside the unchanged 120 cases."""
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.claims import RoutePlan
from app.ai_engine_v2.local_responses import response
from app.ai_engine_v2.response_catalog import assess_request
from app.ai_engine_v2.router import ConversationState, l1_route
from tests.test_ai_engine_v2_postgres import database
from tests.test_ai_engine_v2_local_responses import request, runtime


@pytest.mark.parametrize('question,scopes,concepts', [
    ('PE是什么，平安银行今天行情怎么样？', ['knowledge', 'quotes'], ['pe']),
    ('PB是什么，顺便查一下平安银行的公告', ['knowledge', 'official_events'], ['pb']),
    ('ROE是什么意思，再给我20天涨幅排行', ['knowledge', 'stock_ranking'], ['roe']),
    ('PE和PB分别是什么？', ['knowledge'], ['pe', 'pb']),
    ('请解释PE是什么并介绍平安银行经营情况', ['knowledge'], ['pe']),
    ('请问PE是什么以及ROE怎么计算', ['knowledge'], ['pe', 'roe']),
    ('PB是什么\n顺便看看行业资金表现', ['knowledge'], ['pb']),
    ('ROE怎么计算；帮我比较两家公司', ['knowledge'], ['roe']),
    ('PE是什么意思。然后帮我画图', ['knowledge'], ['pe']),
    ('PE和PB的区别以及做风险预算', ['knowledge', 'plan_simulation'], ['pe', 'pb']),
])
async def test_whole_request_pending_is_consistent_in_plan_db_json_sse_and_replay(database, question, scopes, concepts):
    service, app = runtime(database)
    owner, key = database[1], uuid4()
    body = request(database, question)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://isolated.test') as client:
        accepted = await client.post('/api/v2/chat/turns', json=body.model_dump(mode='json'), headers={'Idempotency-Key': str(key)})
        assert accepted.status_code == 202
        run = UUID(accepted.json()['run_id'])
        assert await service.process(run)
        state = (await client.get(f'/api/v2/chat/runs/{run}')).json()
        assert state['execution_status'] == 'succeeded'
        assert state['answer_completeness'] == 'needs_clarification'
        assert all(o['fulfillment_state'] == 'needs_clarification' for o in state['result']['outcomes'])
        assert '尚未完成整问' in state['result']['blocks'][0]['text']
        evidence = (await client.get(f'/api/v2/chat/runs/{run}/evidence')).json()
        item = evidence['local_packet']['data']['response']
        assessment = item['request_coverage']
        assert assessment['pending_scopes'] == scopes
        assert assessment['requested_concepts'] == concepts
        assert assessment['delivered_scopes'] == [] and not assessment['accepted_entire_request']
        assert evidence['context']['plan']['tasks'] == []  # Entire request declined; nothing silently executed.
        assert 'request_coverage_unverified' in evidence['context']['plan']['reason_codes']
        assert all('unhandled_' + s in state['result']['outcomes'][0]['reason_codes'] for s in scopes)
        streamed = await client.post('/api/v2/chat/stream', json=body.model_dump(mode='json'), headers={'Idempotency-Key': str(key)})
        assert streamed.status_code == 200 and streamed.text.count('event: answer_committed') == 1
        assert 'needs_clarification' in streamed.text
        assert (await client.get(f'/api/v2/chat/runs/{run}')).json() == state
        foreign = database[2]
        with pytest.raises(RuntimeFailure, match='CHAT_TURN_NOT_AVAILABLE'):
            await service.evidence(foreign, run)
    async with database[0]() as db:
        saved = (await db.execute(text('SELECT * FROM ai_v2.turn_requests WHERE run_id=:id'), {'id': run})).mappings().one()
        assert saved['answer_completeness'] == 'needs_clarification'
        assert saved['request_body']['query'] == question
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 1
    assert database[0].kw['bind'].pool.checkedout() == 0


@pytest.mark.parametrize('query', [
    'PE是什么', '请问PB是什么意思？', 'ROE怎么计算', 'PE和PB的区别',
    '你好，你能干什么', '今天亏了很焦虑', '我被套了20%，割肉还是补仓',
])
def test_single_supported_request_is_admitted_whole(query):
    assessment = assess_request(query)
    assert assessment.preset is not None and not assessment.requires_clarification
    assert assessment.pending_scopes == ()


async def test_old_fragment_only_plan_cannot_publish_answered_for_a_compound_request(database):
    service, _ = runtime(database)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    old_plan = l1_route('PE是什么', service.master, ConversationState(), now=now)
    assert isinstance(old_plan, RoutePlan) and old_plan.tasks[0].intent == 'KNOWLEDGE'
    with pytest.raises(RuntimeFailure, match='LOCAL_RESPONSE_BINDING_FAILURE'):
        response('PE是什么，再看平安银行今天行情', old_plan, service.master, now, False)


@pytest.mark.parametrize('changed', ['pending_scopes', 'plan_reason'])
async def test_rehashed_pending_coverage_cannot_be_removed_on_replay(database, changed):
    import json
    from app.ai_engine_v2.postgres_runtime import canonical, digest
    service, _ = runtime(database)
    run = await service.accept(database[1], uuid4(), request(database, 'PE是什么，平安银行今天行情怎么样'))
    assert await service.process(run)
    async with database[0].begin() as db:
        if changed == 'pending_scopes':
            await db.execute(text('ALTER TABLE ai_v2.answer_commits DISABLE TRIGGER answer_no_rewrite'))
            saved = (await db.execute(text('SELECT * FROM ai_v2.answer_commits WHERE run_id=:id'), {'id': run})).mappings().one()
            archive = json.loads(canonical(saved['evidence_payload']))
            archive['local_packet']['data']['response']['request_coverage']['pending_scopes'] = []
            await db.execute(text('UPDATE ai_v2.answer_commits SET evidence_payload=CAST(:p AS jsonb),evidence_sha256=:h WHERE run_id=:id'),
                             {'p': canonical(archive), 'h': digest(archive), 'id': run})
        else:
            row = (await db.execute(text('SELECT route_plan FROM ai_v2.turn_requests WHERE run_id=:id'), {'id': run})).mappings().one()
            plan = row['route_plan'];plan['reason_codes'] = ['semantic_classification_required']
            await db.execute(text('UPDATE ai_v2.turn_requests SET route_plan=CAST(:p AS jsonb) WHERE run_id=:id'),
                             {'p': canonical(plan), 'id': run})
    for operation in (service.status, service.evidence):
        with pytest.raises(RuntimeFailure, match='LOCAL_RESPONSE_BINDING_FAILURE'):
            await operation(database[1], run)
    with pytest.raises(RuntimeFailure):
        _ = [event async for event in service.events(database[1], run, 0)]
