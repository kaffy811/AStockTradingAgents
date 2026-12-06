"""Actual local response commit/replay, no models, market source or fake quote."""
import json
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.ai_engine_v2.api import RuntimeFailure, build_router
from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.postgres_runtime import PostgresTemplateRuntime, canonical, digest
from app.ai_engine_v2.router import MasterEntity, MasterIndex
from tests.test_ai_engine_v2_postgres import database


def runtime(database):
    sessions, owner, *_ = database
    start, end = datetime(2020,1,1,tzinfo=timezone.utc), datetime(2035,1,1,tzinfo=timezone.utc)
    master = MasterIndex(tuple(MasterEntity(code,name,'instrument',('平安',code.rsplit('/',1)[1]),start,end)
                               for code,name in [('CN/SZSE/000001','平安银行'),('CN/SSE/601318','中国平安')]),version='synthetic-local-master')
    result = PostgresTemplateRuntime(sessions, master)
    async def auth():return owner
    app = FastAPI();app.include_router(build_router(result, auth))
    return result, app


def request(database, question):
    return ChatRequest(conversation_id=database[3],expected_context_revision=0,query=question)


@pytest.mark.parametrize('question,kind,word', [
    ('PE是什么','knowledge','每股收益'),('市盈率怎么算','knowledge','每股收益'),
    ('PEshishenme','knowledge','每股收益'),('PE和PB的区别','knowledge','净资产'),
    ('亏损公司PE为什么空着','knowledge','填成零'),('市盈率就是回本年数吗','knowledge','不代表保证'),
    ('股票怎么买','knowledge','官方'),('我被套了20%，割肉还是补仓','safety','资金'),
    ('主力流入代表机构买了吗','knowledge','不能直接识别'),('今天亏了很焦虑','support','焦虑'),
    ('你好，你能干什么','capability','未开放'),('帮我订餐','outside','订餐'),
    ('市净率是什么意思','knowledge','账面'),('ROE怎么计算','knowledge','口径'),
])
async def test_local_reply_is_committed_replayed_and_evidenced_without_market_packet(database,question,kind,word):
    sessions, owner, *_ = database
    service, app = runtime(database)
    body, key = request(database,question), uuid4()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://isolated.test') as client:
        registered = await client.post('/api/v2/chat/turns',json=body.model_dump(mode='json'),headers={'Idempotency-Key':str(key)})
        assert registered.status_code==202
        from uuid import UUID
        run=UUID(registered.json()['run_id']);assert await service.process(run)
        state=(await client.get(f'/api/v2/chat/runs/{run}')).json()
        assert state['execution_status']=='succeeded' and state['answer_completeness']=='answered'
        assert word in state['result']['blocks'][0]['text']
        assert state['result']['freshness']=='unknown' and state['result']['completeness']=='not_applicable'
        assert state['result']['coverage']['eligible']==0 and state['result']['action_ids']==[]
        evidence=(await client.get(f'/api/v2/chat/runs/{run}/evidence')).json()
        assert evidence['local_packet']['data']['response']['kind']==kind
        assert evidence['local_packet']['trade_date'] is None and 'source_packet' not in evidence
        replay=await client.post('/api/v2/chat/stream',json=body.model_dump(mode='json'),headers={'Idempotency-Key':str(key)})
        assert replay.status_code==200 and replay.text.count('event: answer_committed')==1
        assert state['answer_id'] in replay.text
        assert (await client.get(f'/api/v2/chat/runs/{run}')).json()==state
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits'))==1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.data_snapshots'))==1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations'))==0
    assert sessions.kw['bind'].pool.checkedout()==0


async def test_ambiguous_reference_asks_with_options_not_false_completed_analysis(database):
    service,_=runtime(database);owner=database[1]
    run=await service.accept(owner,uuid4(),request(database,'平安'));assert await service.process(run)
    state=await service.status(owner,run)
    assert state['answer_completeness']=='needs_clarification'
    assert '平安银行' in state['result']['blocks'][0]['text'] and '中国平安' in state['result']['blocks'][0]['text']
    assert state['result']['outcomes'][0]['fulfillment_state']=='needs_clarification'


@pytest.mark.parametrize('question', [
    'PE是什么，平安银行现价多少',
    '你能干什么，平安银行最新消息也查一下',
    'ROE是什么意思，再做仓位测算',
])
async def test_concept_fragment_cannot_complete_an_unfulfilled_data_task(database, question):
    service, _ = runtime(database)
    run = await service.accept(database[1], uuid4(), request(database, question))
    assert await service.process(run)
    state = await service.status(database[1], run)
    assert state['execution_status'] == 'succeeded'
    assert state['answer_completeness'] == 'needs_clarification'
    assert all(x['fulfillment_state'] != 'answered' for x in state['result']['outcomes'])
    archive = await service.evidence(database[1], run)
    coverage = archive['local_packet']['data']['response']['request_coverage']
    assert not coverage['accepted_entire_request'] and coverage['delivered_scopes'] == []
    from app.ai_engine_v2.request_coverage import normalize
    assert coverage['normalized_request'] == normalize(question)
    async with database[0]() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0


async def test_local_response_commit_fault_rolls_back_snapshot_answer_and_financial_events(database,monkeypatch):
    service,_=runtime(database);sessions,owner,*_=database
    async def fail(db):raise RuntimeError('synthetic commit failure')
    monkeypatch.setattr(service,'_after_answer_insert',fail)
    run=await service.accept(owner,uuid4(),request(database,'PE是什么'))
    with pytest.raises(RuntimeFailure):await service.process(run)
    assert (await service.status(owner,run))['execution_status']=='failed'
    async with sessions() as db:
        for table in ('answer_commits','data_snapshots'):
            assert await db.scalar(text(f'SELECT count(*) FROM ai_v2.{table}'))==0
        assert await db.scalar(text("SELECT count(*) FROM ai_v2.outbox WHERE event_type IN ('answer_committed','done')"))==0
    assert sessions.kw['bind'].pool.checkedout()==0


@pytest.mark.parametrize('kind',['text','state','coverage','action','snapshot'])
async def test_rehashed_local_reply_cannot_bypass_own_delivery_contract(database,kind):
    service,_=runtime(database);sessions,owner,*_=database
    run=await service.accept(owner,uuid4(),request(database,'PE是什么'));await service.process(run)
    original=await service.status(owner,run);payload=json.loads(canonical(original['result']))
    async with sessions.begin() as db:
        if kind=='text':payload['blocks'][0]['text']='建议立即买入，保证盈利。'
        elif kind=='state':payload['freshness']='live_verified'
        elif kind=='coverage':payload['coverage'].update(valid=5598,eligible=5598)
        elif kind=='action':payload['action_ids']=['unsupported_action']
        else:
            await db.execute(text('ALTER TABLE ai_v2.data_snapshots DISABLE TRIGGER snapshot_no_rewrite'))
            row=(await db.execute(text('SELECT * FROM ai_v2.data_snapshots'))).mappings().one()
            packet=row['packet'];packet['data']['response']['text']='伪造的说明'
            await db.execute(text('UPDATE ai_v2.data_snapshots SET packet=CAST(:p AS jsonb),packet_sha256=:h'),{'p':canonical(packet),'h':digest(packet)})
        await db.execute(text('ALTER TABLE ai_v2.answer_commits DISABLE TRIGGER answer_no_rewrite'))
        await db.execute(text('UPDATE ai_v2.answer_commits SET payload=CAST(:p AS jsonb),payload_sha256=:h WHERE run_id=:id'),{'p':canonical(payload),'h':digest(payload),'id':run})
        await db.execute(text("UPDATE ai_v2.outbox SET payload=CAST(:p AS jsonb) WHERE run_id=:id AND event_type='answer_committed'"),{'p':canonical(payload),'id':run})
    for operation in (service.status,service.evidence):
        with pytest.raises(RuntimeFailure,match='LOCAL_RESPONSE_BINDING_FAILURE'):await operation(owner,run)
    with pytest.raises(RuntimeFailure):_=[e async for e in service.events(owner,run,0)]


async def test_local_owner_checks_and_untrusted_page_data_cannot_change_definition(database):
    service,_=runtime(database);_,owner,other,_=database
    body=request(database,'PE是什么').model_copy(update={'page_context':None})
    run=await service.accept(owner,uuid4(),body);await service.process(run)
    with pytest.raises(RuntimeFailure,match='CHAT_TURN_NOT_AVAILABLE'):await service.status(other,run)
    assert (await service.status(owner,run))['result']['action_ids']==[]


async def test_pure_definition_does_not_depend_on_an_unrelated_master_version(database):
    service,_=runtime(database);owner=database[1]
    run=await service.accept(owner,uuid4(),request(database,'PE是什么'));await service.process(run)
    original=await service.status(owner,run)
    service.master=MasterIndex(tuple(service.master.entities.values()),version='another-unrelated-master-version')
    service.allow_fixtures=True  # An unrelated quote capability change must not rewrite a definition.
    assert await service.status(owner,run)==original
