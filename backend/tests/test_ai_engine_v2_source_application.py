"""Private HTTP/PG source-to-answer chain; provider, grant and auth are synthetic.

These are integration regressions, not any of the 120 real application cases.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from uuid import uuid4

import httpx
import pytest
from fastapi import Header, HTTPException
from pydantic import ValidationError
from sqlalchemy import text

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.claim_guard import TEMPLATES
from app.ai_engine_v2.claims import EvidenceContext
from app.ai_engine_v2.contracts import ChatRequest, StandardDataPacket
from app.ai_engine_v2.postgres_runtime import PostgresTemplateRuntime, canonical
from app.ai_engine_v2.renderer import TrustedFacts, pure_template_fallback
from app.ai_engine_v2.router import MasterEntity, MasterIndex
from app.ai_engine_v2.source_application import build_source_quote_slice
from app.ai_engine_v2.source_packets import QuoteSnapshotRequest, SourceQuotePackets
from tests.test_ai_engine_v2_published_sources import source_database
from tests.test_ai_engine_v2_postgres import database


def composition(source_database):
    sessions, adapter, args, *_ = source_database
    owner = args['owner_id']
    async def authenticate(authorization: str | None = Header(default=None)):
        if authorization != 'Bearer synthetic-owner':
            raise HTTPException(401)
        return owner
    entity = MasterEntity(args['entity_id'], '合成主体', 'instrument', ('600001',),
                          datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2030, 1, 1, tzinfo=timezone.utc))
    return build_source_quote_slice(sessions, MasterIndex((entity,), version='synthetic-master-v1'), adapter, authenticate)


def snapshot_request(source_database):
    _, _, args, *_ = source_database
    return QuoteSnapshotRequest(**{k: args[k] for k in ('publication_id', 'entity_id', 'as_of')})


async def prepared_turn(source_database):
    sessions, _, args, *_ = source_database
    sliced = composition(source_database)
    packet = await sliced.packets.prepare(args['owner_id'], snapshot_request(source_database))
    async with sessions() as db:
        conversation = await db.scalar(text('SELECT id FROM chat_sessions WHERE user_id=:owner'), {'owner': args['owner_id']})
    body = ChatRequest.model_validate_json(canonical({
        'conversation_id': str(conversation), 'expected_context_revision': 0, 'query': '600001当前价是多少',
        'page_context': {'entity_id': args['entity_id'], 'snapshot_id': str(packet.snapshot_id), 'explicitly_attached': True},
    }))
    return sliced, packet, body


async def test_http_source_snapshot_json_sse_and_replay_one_dispatch(source_database):
    sessions, _, args, *_ = source_database
    sliced = composition(source_database)
    async with sessions() as db:
        conversation = await db.scalar(text('SELECT id FROM chat_sessions WHERE user_id=:owner'), {'owner': args['owner_id']})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sliced.app), base_url='https://isolated.test') as client:
        assert (await client.post('/api/v2/source-quotes/snapshots', json=snapshot_request(source_database).model_dump(mode='json'))).status_code == 401
        client.headers['Authorization'] = 'Bearer synthetic-owner'
        response = await client.post('/api/v2/source-quotes/snapshots', json=snapshot_request(source_database).model_dump(mode='json'))
        assert response.status_code == 200, response.text
        packet = response.json()
        assert packet['source_time'] is None and packet['freshness'] == 'unknown'
        assert packet['completeness'] == 'partial' and packet['trade_date']
        assert packet['data']['context']['evidence'][0]['time']['source_published_at'] is None
        body = {'conversation_id': str(conversation), 'expected_context_revision': 0, 'query': '600001当前价是多少',
                'page_context': {'entity_id': args['entity_id'], 'snapshot_id': packet['snapshot_id'], 'explicitly_attached': True}}
        key = str(uuid4())
        accepted = await client.post('/api/v2/chat/turns', json=body, headers={'Idempotency-Key': key})
        assert accepted.status_code == 202
        run = accepted.json()['run_id']
        from uuid import UUID
        assert await sliced.runtime.process(UUID(run))
        assert not await sliced.runtime.process(UUID(run))
        state = (await client.get(f'/api/v2/chat/runs/{run}')).json()
        assert state['execution_status'] == 'succeeded' and state['answer_completeness'] == 'partial'
        assert state['result']['model_state'] == 'disabled'
        assert '11.00元' in state['result']['blocks'][0]['text']
        assert '不能用作当前实时价格' in state['result']['blocks'][0]['text']
        evidence = (await client.get(f'/api/v2/chat/runs/{run}/evidence')).json()
        assert evidence['source_packet']['snapshot_id'] == packet['snapshot_id']
        replay = await client.post('/api/v2/chat/stream', json=body, headers={'Idempotency-Key': key})
        assert replay.status_code == 200 and replay.text.count('event: answer_committed') == 1
        assert state['answer_id'] in replay.text
        resume = await client.get(f'/api/v2/chat/runs/{run}/events', headers={'Last-Event-ID': run + ':2'})
        assert 'event: done' in resume.text and 'event: answer_committed' not in resume.text
        assert (await client.get(f'/api/v2/chat/runs/{run}')).json() == state
    async with sessions() as db:
        for name in ('turn_requests', 'dispatch_outbox', 'answer_commits', 'data_snapshots'):
            assert await db.scalar(text(f'SELECT count(*) FROM ai_v2.{name}')) == 1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
    assert sessions.kw['bind'].pool.checkedout() == 0


async def test_source_read_and_replay_never_hold_snapshot_connection(source_database, monkeypatch):
    sessions, adapter, args, *_ = source_database
    original = adapter.admission.admit
    calls = []
    async def checked(*params):
        assert sessions.kw['bind'].pool.checkedout() == 0
        calls.append(params)
        return await original(*params)
    monkeypatch.setattr(adapter.admission, 'admit', checked)
    sliced, packet, body = await prepared_turn(source_database)
    from app.ai_engine_v2.evidence import SearchScope, _valid_fact
    context = EvidenceContext.model_validate(packet.data['context'])
    scope = SearchScope(args['owner_id'], packet.entity_id, packet.snapshot_id, packet.as_of, frozenset({'quotes'}))
    assert _valid_fact(context.evidence[0], scope, context)
    assert not _valid_fact(context.evidence[0], scope, context.model_copy(update={'missing_reason_codes': []}))
    run = await sliced.runtime.accept(args['owner_id'], uuid4(), body)
    assert await sliced.runtime.process(run)
    await sliced.runtime.status(args['owner_id'], run)
    await sliced.runtime.evidence(args['owner_id'], run)
    assert [event.event async for event in sliced.runtime.events(args['owner_id'], run, 0)] == ['status', 'answer_committed', 'done']
    assert len(calls) == 5


async def test_snapshot_preparation_is_concurrently_idempotent(source_database):
    sessions, adapter, args, *_ = source_database
    packets = SourceQuotePackets(sessions, adapter)
    first, second = await asyncio.gather(*(packets.prepare(args['owner_id'], snapshot_request(source_database)) for _ in range(2)))
    assert first == second
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.data_snapshots')) == 1


async def test_frontend_financial_json_is_rejected_before_source_read(source_database, monkeypatch):
    _, adapter, *_ = source_database
    async def forbidden(**kwargs):
        pytest.fail('untrusted payload must fail before archive read')
    monkeypatch.setattr(adapter, 'read_quote', forbidden)
    sliced = composition(source_database)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sliced.app), base_url='https://isolated.test',
                                headers={'Authorization': 'Bearer synthetic-owner'}) as client:
        for extra in ({'close': '888.88'}, {'approved': True}, {'owner_id': str(uuid4())}):
            response = await client.post('/api/v2/source-quotes/snapshots',
                                         json={**snapshot_request(source_database).model_dump(mode='json'), **extra})
            assert response.status_code == 422
        for cutoff in (123, True, '123', '2026-11-24T01:00:00'):
            response = await client.post('/api/v2/source-quotes/snapshots',
                                         json={**snapshot_request(source_database).model_dump(mode='json'), 'as_of': cutoff})
            assert response.status_code == 422


async def test_copying_another_owners_snapshot_cannot_publish_an_answer(source_database):
    sessions, _, args, *_ = source_database
    sliced, packet, body = await prepared_turn(source_database)
    other, conversation = uuid4(), uuid4()
    async with sessions.begin() as db:
        await db.execute(text('INSERT INTO app_users(id) VALUES(:id)'), {'id': other})
        await db.execute(text("INSERT INTO chat_sessions(id,user_id,status) VALUES(:id,:owner,'active')"), {'id': conversation, 'owner': other})
    copied = body.model_copy(update={'conversation_id': conversation})
    run = await sliced.runtime.accept(other, uuid4(), copied)
    with pytest.raises(RuntimeFailure, match='SOURCE_PACKET_OWNER_MISMATCH'):
        await sliced.runtime.process(run)
    assert (await sliced.runtime.status(other, run))['execution_status'] == 'failed'
    with pytest.raises(RuntimeFailure, match='CHAT_TURN_NOT_AVAILABLE'):
        await sliced.runtime.status(args['owner_id'], run)
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 0


async def test_source_packet_cannot_be_consumed_without_explicit_admission_wiring(source_database):
    _, _, args, *_ = source_database
    sliced, packet, body = await prepared_turn(source_database)
    bare = PostgresTemplateRuntime(sliced.runtime.sessions, sliced.runtime.master)
    run = await bare.accept(args['owner_id'], uuid4(), body)
    with pytest.raises(RuntimeFailure, match='FORMAL_QUOTE_SOURCE_REQUIRED'):
        await bare.process(run)


async def test_replay_refuses_lost_original_instead_of_returning_cached_numbers(source_database):
    sessions, _, args, archive, _, _, bundle, *_ = source_database
    sliced, packet, body = await prepared_turn(source_database)
    run = await sliced.runtime.accept(args['owner_id'], uuid4(), body)
    await sliced.runtime.process(run)
    receipt = archive.read_signed('receipt', bundle['daily'])
    os.unlink('raw-' + receipt['payload_sha256'], dir_fd=archive._fd)
    for operation in (sliced.runtime.status, sliced.runtime.evidence):
        with pytest.raises(RuntimeFailure):
            await operation(args['owner_id'], run)
    with pytest.raises(RuntimeFailure):
        _ = [item async for item in sliced.runtime.events(args['owner_id'], run, 0)]
    assert sessions.kw['bind'].pool.checkedout() == 0


@pytest.mark.parametrize('kind', ['number', 'template', 'owner', 'time'])
async def test_rehashed_packet_edits_do_not_override_archive_source(source_database, kind):
    _, _, args, *_ = source_database
    sliced, packet, _ = await prepared_turn(source_database)
    changed = packet.model_dump(mode='json')
    if kind == 'number':
        changed['data']['context']['evidence'][0]['value'] = '888.88'
    elif kind == 'template':
        changed['data']['templates']['archived_close'] = TEMPLATES['quote']
    elif kind == 'owner':
        changed['data']['source_binding']['owner_scope_hash'] = 'a' * 64
    else:
        changed['freshness'] = 'eod_current'
    altered = StandardDataPacket[dict].model_validate_json(canonical(changed))
    with pytest.raises(RuntimeFailure):
        await sliced.packets.verify(args['owner_id'], altered)


@pytest.mark.parametrize('kind', ['default_basis', 'invented_source_time', 'other_metric', 'missing_limitation', 'live_template'])
async def test_unknown_source_time_is_only_licensed_for_partial_close_template(source_database, kind):
    sliced, packet, _ = await prepared_turn(source_database)
    context = json.loads(canonical(packet.data['context']))
    if kind == 'default_basis':
        context['evidence'][0]['time'].pop('recording_basis')
    elif kind == 'invented_source_time':
        context['evidence'][0]['time']['source_published_at'] = context['as_of']
    elif kind == 'other_metric':
        context['evidence'][0]['metric_id'] = 'profit'
    elif kind == 'missing_limitation':
        context['missing_reason_codes'] = []
    else:
        context['claim_contracts'][0]['allowed_template_ids'] = ['quote']
    if kind in {'default_basis', 'invented_source_time', 'other_metric'}:
        with pytest.raises(ValidationError):
            EvidenceContext.model_validate(context)
    else:
        result = pure_template_fallback(TrustedFacts(EvidenceContext.model_validate(context), TEMPLATES), reason='MODEL_DISABLED')
        assert result.reason_code == 'EVIDENCE_REJECTED'
