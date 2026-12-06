"""R38 defense-in-depth: trusted-write corruption, not an HTTP write exploit.

Only disposable private PG disables the immutable trigger to inject restored
records. Production constraints remain untouched. Source/auth are synthetic.
"""
from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.delivery_contract import DELIVERY_ERROR
from app.ai_engine_v2.postgres_runtime import canonical, digest
from tests.test_ai_engine_v2_postgres import database
from tests.test_ai_engine_v2_published_sources import source_database
from tests.test_ai_engine_v2_source_application import prepared_turn


def corrupt_delivery(payload: dict, kind: str) -> None:
    if kind == 'freshness':
        payload.update(freshness='live_verified', session_state='continuous')
    elif kind == 'completeness':
        payload['completeness'] = 'complete'
    elif kind == 'coverage':
        payload['coverage'].update(eligible=5598, valid=5598, industry_target=9, industry_valid=9)
    elif kind == 'action':
        payload['action_ids'] = ['unsupported_action']
    elif kind == 'task_id':
        payload['outcomes'][0]['task_id'] = 'task_unrelated'
    elif kind == 'fulfillment':
        payload['outcomes'][0]['fulfillment_state'] = 'answered'
    elif kind == 'renderer':
        payload['renderer_version'] = 'unreviewed_renderer'
    elif kind == 'template':
        payload['template_version'] = 'reviewed_quote_v1'
    elif kind == 'reason':
        payload['outcomes'][0]['reason_codes'] = ['unsupported_reason']
    elif kind == 'model':
        payload['model_state'] = 'enabled'
    elif kind == 'session':
        payload['session_state'] = 'continuous'
    else:
        raise AssertionError('unknown test mutation')


@pytest.mark.parametrize('kind', [
    'freshness', 'completeness', 'coverage', 'action', 'task_id', 'fulfillment',
    'renderer', 'template', 'reason', 'model', 'session',
])
async def test_rehashed_delivery_must_match_packet_across_every_read(source_database, kind):
    sessions, _, args, *_ = source_database
    sliced, packet, body = await prepared_turn(source_database)
    owner, key = args['owner_id'], uuid4()
    run = await sliced.runtime.accept(owner, key, body)
    assert await sliced.runtime.process(run)
    original = await sliced.runtime.status(owner, run)
    assert original['answer_completeness'] == 'partial'
    payload = json.loads(canonical(original['result']))
    corrupt_delivery(payload, kind)
    async with sessions.begin() as db:
        await db.execute(text('ALTER TABLE ai_v2.answer_commits DISABLE TRIGGER answer_no_rewrite'))
        await db.execute(text('''UPDATE ai_v2.answer_commits SET payload=CAST(:p AS jsonb),
            payload_sha256=:hash WHERE run_id=:run'''), {'p': canonical(payload), 'hash': digest(payload), 'run': run})
        await db.execute(text('ALTER TABLE ai_v2.answer_commits ENABLE TRIGGER answer_no_rewrite'))
        await db.execute(text("UPDATE ai_v2.outbox SET payload=CAST(:p AS jsonb) WHERE run_id=:run AND event_type='answer_committed'"),
                         {'p': canonical(payload), 'run': run})
        # Two saved fields agreeing must not override the source packet.
        if kind == 'fulfillment':
            await db.execute(text("UPDATE ai_v2.turn_requests SET answer_completeness='answered' WHERE run_id=:run"), {'run': run})
        elif kind == 'model':
            await db.execute(text("UPDATE ai_v2.turn_requests SET model_status='enabled' WHERE run_id=:run"), {'run': run})
    for operation in (sliced.runtime.status, sliced.runtime.evidence):
        with pytest.raises(RuntimeFailure) as rejected:
            await operation(owner, run)
        assert rejected.value.status == 503 and rejected.value.code == DELIVERY_ERROR
    events = sliced.runtime.events(owner, run, 0)
    with pytest.raises(RuntimeFailure) as rejected:
        await anext(events)  # Reject before even the status event, not after a financial event.
    assert rejected.value.code == DELIVERY_ERROR
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sliced.app), base_url='https://isolated.test',
                                headers={'Authorization': 'Bearer synthetic-owner'}) as client:
        for suffix in ('', '/evidence', '/events'):
            response = await client.get(f'/api/v2/chat/runs/{run}{suffix}')
            assert response.status_code == 503
            assert response.json()['detail']['error_code'] == DELIVERY_ERROR
            assert 'event: answer_committed' not in response.text and 'event: done' not in response.text
        replay = await client.post('/api/v2/chat/stream', json=body.model_dump(mode='json'),
                                   headers={'Idempotency-Key': str(key)})
        assert replay.status_code == 503 and replay.json()['detail']['error_code'] == DELIVERY_ERROR
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.turn_requests')) == 1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
    assert sessions.kw['bind'].pool.checkedout() == 0


@pytest.mark.parametrize('kind', ['freshness', 'coverage', 'action', 'task_id'])
async def test_same_contract_rejects_bad_delivery_before_answer_commit(source_database, monkeypatch, kind):
    sessions, _, args, *_ = source_database
    sliced, _, body = await prepared_turn(source_database)
    from app.ai_engine_v2 import postgres_runtime as runtime_module
    envelope_type = runtime_module.AnswerEnvelope
    def faulty_envelope(**kwargs):
        value = envelope_type(**kwargs).model_dump(mode='json')
        corrupt_delivery(value, kind)
        return envelope_type.model_validate(value)
    monkeypatch.setattr(runtime_module, 'AnswerEnvelope', faulty_envelope)
    run = await sliced.runtime.accept(args['owner_id'], uuid4(), body)
    with pytest.raises(RuntimeFailure) as rejected:
        await sliced.runtime.process(run)
    assert rejected.value.code == DELIVERY_ERROR
    state = await sliced.runtime.status(args['owner_id'], run)
    assert state['execution_status'] == 'failed' and state['result'] is None
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 0
        assert await db.scalar(text("SELECT count(*) FROM ai_v2.outbox WHERE event_type IN ('answer_committed','done')")) == 0
    assert sessions.kw['bind'].pool.checkedout() == 0
