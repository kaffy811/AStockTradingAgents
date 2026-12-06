"""Isolated PostgreSQL admission checks; never accepts a TCP/production URL."""
import asyncio
from pathlib import Path
import json
import os
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.turn_store import PostgresAdmissionStore


@pytest_asyncio.fixture
async def database():
    socket = os.environ.get('TRADING_V2_PG_SOCKET', '')
    ci = os.environ.get('TRADING_V2_CI_DATABASE') == 'v2_test' and os.environ.get('CI') == 'true'
    if not socket and not ci:
        pytest.skip('explicit isolated PostgreSQL socket required')
    if not ci and not socket.startswith('/private/tmp/panxiao-ai-v2-pg.'):
        pytest.fail('refusing an unrecognized database target')
    connect_args = dict(user='v2_test',database='v2_test',host='127.0.0.1' if ci else socket,port=55431 if ci else 54731)
    if ci: connect_args['password']='synthetic-ci-only'
    connection=await asyncpg.connect(**connect_args)
    try:
        await connection.execute('CREATE TABLE public.app_users(id uuid PRIMARY KEY); CREATE TABLE public.chat_sessions(id uuid PRIMARY KEY,user_id uuid REFERENCES public.app_users(id),status text NOT NULL)')
        ddl=Path(__file__).resolve().parents[2]/'docs/implementation/ai-engine-v2/sql/001_foundation.sql'
        await connection.execute(ddl.read_text())
    finally:
        await connection.close()
    engine=create_async_engine('postgresql+asyncpg://v2_test:synthetic-ci-only@127.0.0.1:55431/v2_test' if ci else f'postgresql+asyncpg://v2_test@/v2_test?host={socket}&port=54731')
    sessions=async_sessionmaker(engine,expire_on_commit=False)
    owner,other,conversation=uuid4(),uuid4(),uuid4()
    async with sessions.begin() as db:
        await db.execute(text('INSERT INTO app_users(id) VALUES(:a),(:b)'),{'a':owner,'b':other})
        await db.execute(text("INSERT INTO chat_sessions(id,user_id,status) VALUES(:id,:owner,'active')"),{'id':conversation,'owner':owner})
    try:
        yield sessions,owner,other,conversation
    finally:
        await engine.dispose()
        connection=await asyncpg.connect(**connect_args)
        try:await connection.execute('DROP SCHEMA ai_v2 CASCADE; DROP TABLE public.chat_sessions; DROP TABLE public.app_users')
        finally:await connection.close()


async def test_two_independent_admission_sessions_one_dispatch(database):
    sessions,owner,_,conversation=database;key=uuid4()
    body=ChatRequest(conversation_id=conversation,expected_context_revision=0,query='行业排行')
    first,second=PostgresAdmissionStore(sessions),PostgresAdmissionStore(sessions)
    runs=await asyncio.gather(first.accept(owner,key,body),second.accept(owner,key,body))
    assert runs[0]==runs[1]
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.turn_requests'))==1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.dispatch_outbox'))==1
        assert await db.scalar(text('SELECT revision FROM ai_v2.conversation_state'))==1


async def test_changed_payload_and_cross_account_rejected(database):
    sessions,owner,other,conversation=database;key=uuid4();store=PostgresAdmissionStore(sessions)
    body=ChatRequest(conversation_id=conversation,expected_context_revision=0,query='行业排行')
    await store.accept(owner,key,body)
    with pytest.raises(RuntimeFailure) as conflict:
        await store.accept(owner,key,body.model_copy(update={'query':'报价'}))
    assert conflict.value.status==409
    with pytest.raises(RuntimeFailure) as denied:await store.accept(other,key,body)
    assert denied.value.status==404


async def test_context_cas_conflict_rolls_back_dispatch(database):
    sessions,owner,_,conversation=database;store=PostgresAdmissionStore(sessions)
    body=ChatRequest(conversation_id=conversation,expected_context_revision=0,query='行业排行')
    results=await asyncio.gather(store.accept(owner,uuid4(),body),store.accept(owner,uuid4(),body),return_exceptions=True)
    assert sum(isinstance(x,RuntimeFailure) and x.code=='CONTEXT_VERSION_CONFLICT' for x in results)==1
    async with sessions() as db:assert await db.scalar(text('SELECT count(*) FROM ai_v2.dispatch_outbox'))==1


async def test_snapshot_is_immutable_and_state_json_cannot_disagree(database):
    sessions,_,_,_=database;sid=uuid4()
    packet={'snapshot_id':str(sid),'entity_id':'synthetic_scope','trading_status':'closed','freshness':'eod_current',
            'completeness':'complete','execution_status':'succeeded','answer_completeness':'answered','model_status':'disabled'}
    sql=text("""INSERT INTO ai_v2.data_snapshots(snapshot_id,entity_id,revision,trade_date,source_time,
        fetch_time,available_time,as_of,source_digest,admission_ref,trading_status,freshness,completeness,
        execution_status,answer_completeness,model_status,coverage_valid,coverage_eligible,degrade_reason,evidence_refs,packet,packet_sha256)
        VALUES(:sid,'synthetic_scope',1,'2026-11-23','2026-11-23T08:00:00Z','2026-11-24T00:00:00Z',
        '2026-11-23T08:00:00Z','2026-11-24T01:00:00Z',:digest,'synthetic_not_production',
        'closed','eod_current','complete','succeeded','answered','disabled',9,9,'[]','[]',CAST(:packet AS jsonb),:packet_sha)""")
    async with sessions.begin() as db:
        await db.execute(sql,{'sid':sid,'digest':'a'*64,'packet_sha':'b'*64,'packet':json.dumps(packet)})
    with pytest.raises(DBAPIError):
        async with sessions.begin() as db:await db.execute(text('UPDATE ai_v2.data_snapshots SET revision=2 WHERE snapshot_id=:sid'),{'sid':sid})
    new_sid=uuid4()
    with pytest.raises(DBAPIError) as rejected:
        async with sessions.begin() as db:
            await db.execute(text(str(sql).replace("'synthetic_scope',1","'synthetic_scope',2")),{'sid':new_sid,'digest':'a'*64,'packet_sha':'b'*64,'packet':json.dumps({**packet,'snapshot_id':str(new_sid),'completeness':'unavailable'})})
    assert rejected.value.orig.sqlstate=='23514'


def _runtime(sessions):
    from app.ai_engine_v2.postgres_runtime import PostgresTemplateRuntime
    from tests.ai_v2_fixtures import quote_master
    return PostgresTemplateRuntime(sessions,quote_master(),allow_fixtures=True)


async def _registered_quote(database):
    from tests.ai_v2_fixtures import insert_quote_packet
    sessions,owner,other,conversation=database
    snapshot=uuid4();await insert_quote_packet(sessions,snapshot)
    body=ChatRequest.model_validate_json(json.dumps({'conversation_id':str(conversation),'expected_context_revision':0,
        'query':'东方国信现在多少钱','page_context':{'entity_id':'CN/SZSE/300166','snapshot_id':str(snapshot),'explicitly_attached':True}}))
    runtime=_runtime(sessions);key=uuid4();run=await runtime.accept(owner,key,body)
    return runtime,run,body,key


async def test_r04_real_uuid_commit_status_evidence_sse_and_get_recovery(database):
    import httpx
    from fastapi import FastAPI
    from app.ai_engine_v2.api import build_router
    from app.ai_engine_v2.claims import AnswerEnvelope
    from app.ai_engine_v2.streaming import delivered_events
    sessions,owner,_,_=database;runtime,run,body,key=await _registered_quote(database)
    assert await runtime.process(run)
    state=await runtime.status(owner,run)
    assert state['execution_status']=='succeeded' and state['model_status']=='disabled'
    assert state['result']['turn_request_id']==str(run)
    assert str(__import__('uuid').UUID(state['answer_id']))==state['answer_id']
    AnswerEnvelope.model_validate(state['result'])
    assert '21.40元' in state['result']['blocks'][0]['text']
    evidence=await runtime.evidence(owner,run)
    assert evidence['context']['request_hash']
    stream=''.join([x async for x in delivered_events(runtime.events(owner,run,0),after_seq=0)])
    assert 'answer_committed' in stream and state['answer_id'] in stream
    async def auth():return owner
    app=FastAPI();app.include_router(build_router(runtime,auth))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        resumed=await client.get(f'/api/v2/chat/runs/{run}/events',headers={'Last-Event-ID':f'{run}:2'})
        assert resumed.status_code==200 and 'event: done' in resumed.text and 'answer_committed' not in resumed.text
        assert (await client.get(f'/api/v2/chat/runs/{run}')).json()['answer_id']==state['answer_id']
        assert (await client.get(f'/api/v2/chat/runs/{run}/evidence')).json()==evidence
    assert await runtime.accept(owner,key,body)==run
    assert not await runtime.process(run)
    assert (await runtime.status(owner,run))['result']==state['result']
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits'))==1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations'))==0


async def test_r04_cross_owner_and_cross_run_binding_and_hash_failure(database):
    from app.ai_engine_v2.postgres_runtime import canonical,digest
    sessions,owner,other,_=database;runtime,run,_,_=await _registered_quote(database)
    await runtime.process(run)
    with pytest.raises(RuntimeFailure) as denied:await runtime.status(other,run)
    assert denied.value.status==404
    state=await runtime.status(owner,run)
    # Fault injection is confined to this isolated schema, never production.
    async with sessions.begin() as db:
        await db.execute(text('ALTER TABLE ai_v2.answer_commits DISABLE TRIGGER answer_no_rewrite'))
        await db.execute(text("UPDATE ai_v2.answer_commits SET payload_sha256=:bad WHERE run_id=:run"),{'bad':'0'*64,'run':run})
    for reader in [runtime.status,runtime.evidence]:
        with pytest.raises(RuntimeFailure,match='ANSWER_INTEGRITY_FAILURE'):await reader(owner,run)
    with pytest.raises(RuntimeFailure):[event async for event in runtime.events(owner,run,0)]
    payload=state['result'];payload['turn_request_id']=str(uuid4())
    async with sessions.begin() as db:
        # Temporarily disable the DB check solely to test the reader's own fence.
        result=(await db.execute(text("SELECT conname FROM pg_constraint WHERE conrelid='ai_v2.answer_commits'::regclass AND contype='c'"))).scalars().all()
        for constraint in result:
            if 'check' in constraint:await db.execute(text(f'ALTER TABLE ai_v2.answer_commits DROP CONSTRAINT "{constraint}"'))
        await db.execute(text('UPDATE ai_v2.answer_commits SET payload=CAST(:p AS jsonb),payload_sha256=:d WHERE run_id=:run'),{'p':canonical(payload),'d':digest(payload),'run':run})
    with pytest.raises(RuntimeFailure,match='ANSWER_RUN_BINDING_FAILURE'):await runtime.status(owner,run)


async def test_commit_failure_rolls_back_answer_and_done(database,monkeypatch):
    sessions,owner,_,_=database;runtime,run,_,_=await _registered_quote(database)
    async def broken(db):raise RuntimeError('isolated injected fault')
    monkeypatch.setattr(runtime,'_after_answer_insert',broken)
    with pytest.raises(RuntimeFailure):await runtime.process(run)
    state=await runtime.status(owner,run)
    assert state['execution_status']=='failed' and state['answer_id'] is None
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits'))==0
        assert await db.scalar(text("SELECT count(*) FROM ai_v2.outbox WHERE event_type IN ('done','answer_committed')"))==0


async def test_older_completion_cannot_overwrite_new_confirmed_context(database):
    sessions,owner,_,_=database;runtime,run,body,_=await _registered_quote(database)
    second=body.model_copy(update={'expected_context_revision':1,'query':'今天哪些行业值得关注'})
    await runtime.accept(owner,uuid4(),second)
    assert await runtime.process(run)
    async with sessions() as db:
        row=(await db.execute(text('SELECT active_scope,active_symbol,revision FROM ai_v2.conversation_state'))).one()
        assert row.active_scope=='industry' and row.active_symbol is None and row.revision==2


def _worker_process(url,run,queue):
    async def run_worker():
        engine=create_async_engine(url);sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:return await _runtime(sessions).process(__import__('uuid').UUID(run))
        finally:await engine.dispose()
    try:queue.put(('ok',asyncio.run(run_worker())))
    except Exception as exc:queue.put(('failed',type(exc).__name__))


async def test_two_real_worker_processes_commit_one_answer(database):
    import multiprocessing
    sessions,owner,_,_=database;runtime,run,_,_=await _registered_quote(database)
    url=sessions.kw['bind'].url.render_as_string(hide_password=False)
    context=multiprocessing.get_context('spawn');queue=context.Queue()
    processes=[context.Process(target=_worker_process,args=(url,str(run),queue)) for _ in range(2)]
    try:
        for process in processes:process.start()
        for process in processes:
            await asyncio.to_thread(process.join,20)
            assert not process.is_alive() and process.exitcode==0
        results=[queue.get(timeout=2) for _ in processes]
        assert sorted(results)==[('ok',False),('ok',True)]
        assert (await runtime.status(owner,run))['execution_status']=='succeeded'
        async with sessions() as db:
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits'))==1
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.outbox'))==3
    finally:
        for process in processes:
            if process.is_alive():process.terminate();process.join()
        queue.close()


def _crash_after_claim(url,run):
    import os
    async def claim():
        engine=create_async_engine(url);sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:assert await _runtime(sessions)._claim(__import__('uuid').UUID(run),uuid4())
        finally:await engine.dispose()
    asyncio.run(claim())
    os._exit(0)  # Simulate death after durable dispatch ownership, before answer.


async def test_worker_death_does_not_redispatch_or_invent_completion(database):
    import multiprocessing
    sessions,owner,_,_=database;runtime,run,body,key=await _registered_quote(database)
    process=multiprocessing.get_context('spawn').Process(target=_crash_after_claim,
        args=(sessions.kw['bind'].url.render_as_string(hide_password=False),str(run)))
    try:
        process.start();await asyncio.to_thread(process.join,20)
        assert not process.is_alive() and process.exitcode==0
        state=await runtime.status(owner,run)
        assert state['execution_status']=='running' and state['result'] is None
        assert await runtime.accept(owner,key,body)==run
        assert not await runtime.process(run)
        async with sessions() as db:
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits'))==0
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.dispatch_outbox'))==1
    finally:
        if process.is_alive():process.terminate();process.join()
