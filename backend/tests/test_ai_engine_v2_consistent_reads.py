"""Commit/read interleavings and read-snapshot lifetime; synthetic isolated PG only."""
import asyncio,json
from types import SimpleNamespace
from uuid import uuid4
import pytest
from sqlalchemy import text,event
from sqlalchemy.exc import DBAPIError
from app.ai_engine_v2.api import RuntimeFailure
from tests.test_ai_engine_v2_postgres import database,_registered_quote,_runtime

async def setup_overlap(database,monkeypatch):
    sessions,owner,_,_=database
    worker,run,_,_=await _registered_quote(database)
    reader=_runtime(sessions)
    inserted=asyncio.Event();allow_commit=asyncio.Event();finished=asyncio.Event()
    async def hold(db):
        inserted.set()
        await asyncio.wait_for(allow_commit.wait(),5)
    monkeypatch.setattr(worker,'_after_answer_insert',hold)
    async def write():
        try:return await worker.process(run)
        finally:finished.set()
    task=asyncio.create_task(write())
    await asyncio.wait_for(inserted.wait(),5)
    return owner,run,reader,task,allow_commit,finished

async def test_status_read_during_commit_must_not_report_false_integrity_failure(database,monkeypatch):
    owner,run,reader,task,allow,finished=await setup_overlap(database,monkeypatch)
    original=reader._owned
    async def pause_after_turn_read(db,owner_id,run_id):
        row=await original(db,owner_id,run_id)
        print(json.dumps({'probe':'status_overlap','isolation':await db.scalar(text('SHOW transaction_isolation')),'observed_turn':row['execution_status']}))
        if row['execution_status']=='running':
            allow.set()
            await asyncio.wait_for(finished.wait(),5)
        return row
    monkeypatch.setattr(reader,'_owned',pause_after_turn_read)
    try:
        state=await reader.status(owner,run)
        assert state['execution_status']=='running'
        assert state['result'] is None and state['answer_id'] is None
        assert state['last_seq']==1
    finally:
        allow.set();assert await asyncio.wait_for(task,5)
        persisted=await _runtime(database[0]).status(owner,run)
        assert persisted['execution_status']=='succeeded' and persisted['result'] is not None
        print(json.dumps({'probe':'overlap_postcheck','durable_status':persisted['execution_status'],'answer_present':True}))

async def test_sse_poll_during_commit_must_not_compare_new_events_to_old_answer(database,monkeypatch):
    owner,run,reader,task,allow,finished=await setup_overlap(database,monkeypatch)
    original=reader._verified
    async def pause_after_verification(db,owner_id,run_id):
        value=await original(db,owner_id,run_id)
        if value[0]['execution_status']=='running':
            allow.set()
            await asyncio.wait_for(finished.wait(),5)
        return value
    monkeypatch.setattr(reader,'_verified',pause_after_verification)
    try:
        events=[x async for x in reader.events(owner,run,0)]
        assert [x.seq for x in events]==[1,2,3]
        assert [x.event for x in events]==['status','answer_committed','done']
        assert events[-1].payload=={'answer_id':events[1].payload['answer_id']}
        # Reconnect to this same run delivers only the remaining committed event.
        resumed=[x async for x in reader.events(owner,run,2)]
        assert len(resumed)==1 and resumed[0]==events[-1]
        assert [x async for x in reader.events(owner,run,3)]==[]
    finally:
        allow.set();assert await asyncio.wait_for(task,5)
        persisted=await _runtime(database[0]).status(owner,run)
        assert persisted['execution_status']=='succeeded' and persisted['result'] is not None
        print(json.dumps({'probe':'overlap_postcheck','durable_status':persisted['execution_status'],'answer_present':True}))

async def test_lost_commit_confirmation_must_not_overwrite_committed_answer_as_failed(database,monkeypatch):
    sessions,owner,_,_=database
    runtime,run,_,_=await _registered_quote(database)
    async def inject_after_durable_commit(db):
        def lost_confirmation(session):
            raise ConnectionError('isolated injection: commit durable, confirmation unavailable')
        event.listen(db.sync_session,'after_commit',lost_confirmation,once=True)
    monkeypatch.setattr(runtime,'_after_answer_insert',inject_after_durable_commit)
    try:await runtime.process(run)
    except RuntimeFailure:pass
    async with sessions() as db:
        status=await db.scalar(text('SELECT execution_status FROM ai_v2.turn_requests WHERE run_id=:r'),{'r':run})
        answers=await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits WHERE run_id=:r'),{'r':run})
        dones=await db.scalar(text("SELECT count(*) FROM ai_v2.outbox WHERE run_id=:r AND event_type='done'"),{'r':run})
    print(json.dumps({'probe':'postcommit_exception','status':status,'answers':answers,'done_events':dones}))
    assert not (status=='failed' and answers==1 and dones==1),f'durable answer and done exist but execution_status={status}'
    assert (status,answers,dones)==('succeeded',1,1)
    assert (await runtime.status(owner,run))['result'] is not None
    assert sessions.kw['bind'].pool.checkedout()==0


async def test_evidence_overlap_is_pending_then_verified_not_false_corruption(database,monkeypatch):
    owner,run,reader,task,allow,finished=await setup_overlap(database,monkeypatch)
    original=reader._owned
    async def commit_after_owned(db,owner_id,run_id):
        row=await original(db,owner_id,run_id)
        allow.set()
        await asyncio.wait_for(finished.wait(),5)
        return row
    monkeypatch.setattr(reader,'_owned',commit_after_owned)
    try:
        with pytest.raises(RuntimeFailure) as pending:
            await reader.evidence(owner,run)
        assert (pending.value.status,pending.value.code)==(409,'ANSWER_NOT_COMMITTED')
    finally:
        allow.set()
        assert await asyncio.wait_for(task,5)
    archive=await reader.evidence(owner,run)
    state=await reader.status(owner,run)
    assert archive['context']['context_id']==state['result']['context_id']


async def test_status_cursor_cannot_advance_past_its_answer_snapshot(database,monkeypatch):
    owner,run,reader,task,allow,finished=await setup_overlap(database,monkeypatch)
    original=reader._verified
    async def commit_after_verified(db,owner_id,run_id):
        value=await original(db,owner_id,run_id)
        if value[0]['execution_status']=='running':
            allow.set()
            await asyncio.wait_for(finished.wait(),5)
        return value
    monkeypatch.setattr(reader,'_verified',commit_after_verified)
    try:
        state=await reader.status(owner,run)
        assert state['execution_status']=='running'
        assert state['result'] is None and state['answer_id'] is None
        assert state['last_seq']==1
    finally:
        allow.set()
        assert await asyncio.wait_for(task,5)
    complete=await reader.status(owner,run)
    assert complete['execution_status']=='succeeded' and complete['last_seq']==3
    assert complete['answer_id']==complete['result']['answer_id']


async def test_snapshot_read_only_isolation_is_transaction_local(database):
    sessions,_,_,_=database
    reader=_runtime(sessions)
    async with reader._read_snapshot() as db:
        assert await db.scalar(text('SHOW transaction_isolation'))=='repeatable read'
        assert await db.scalar(text('SHOW transaction_read_only'))=='on'
    with pytest.raises(DBAPIError) as readonly:
        async with reader._read_snapshot() as db:
            await db.execute(text('UPDATE ai_v2.turn_requests SET execution_status=execution_status'))
    assert readonly.value.orig.sqlstate=='25006'
    async with sessions() as db:
        assert await db.scalar(text('SHOW transaction_isolation'))=='read committed'
        assert await db.scalar(text('SHOW transaction_read_only'))=='off'
    assert sessions.kw['bind'].pool.checkedout()==0


async def test_sse_releases_connection_before_yield_poll_sleep_and_cancellation(database,monkeypatch):
    from app.ai_engine_v2 import postgres_runtime
    sessions,owner,_,_=database
    reader,run,_,_=await _registered_quote(database)
    assert await reader._claim(run,uuid4()) is not None
    pool=sessions.kw['bind'].pool
    sleeping=asyncio.Event()
    async def observe_sleep(delay):
        assert pool.checkedout()==0
        sleeping.set()
        await asyncio.Event().wait()
    # Replace only this module's binding, never asyncio.sleep process-wide.
    monkeypatch.setattr(postgres_runtime,'asyncio',SimpleNamespace(
        timeout=asyncio.timeout,get_running_loop=asyncio.get_running_loop,sleep=observe_sleep))
    stream=reader.events(owner,run,0)
    pending=None
    try:
        first=await anext(stream)
        assert first.event=='status' and first.seq==1
        assert pool.checkedout()==0
        pending=asyncio.create_task(anext(stream))
        await asyncio.wait_for(sleeping.wait(),5)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)
        await stream.aclose()
    assert pool.checkedout()==0


async def test_cancelled_snapshot_rolls_back_and_returns_connection(database,monkeypatch):
    sessions,owner,_,_=database
    reader,run,_,_=await _registered_quote(database)
    entered=asyncio.Event()
    original=reader._owned
    async def wait_after_read(db,owner_id,run_id):
        row=await original(db,owner_id,run_id)
        entered.set()
        await asyncio.Event().wait()
        return row
    monkeypatch.setattr(reader,'_owned',wait_after_read)
    task=asyncio.create_task(reader.status(owner,run))
    try:
        await asyncio.wait_for(entered.wait(),5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert sessions.kw['bind'].pool.checkedout()==0
    assert (await _runtime(sessions).status(owner,run))['execution_status']=='queued'


@pytest.mark.parametrize(('sql','code'),[
    ("UPDATE ai_v2.outbox SET payload='{}'::jsonb WHERE run_id=:run AND seq=2",'EVENT_ANSWER_INTEGRITY_FAILURE'),
    ("UPDATE ai_v2.outbox SET payload='{}'::jsonb WHERE run_id=:run AND seq=3",'EVENT_ANSWER_INTEGRITY_FAILURE'),
    ('DELETE FROM ai_v2.outbox WHERE run_id=:run AND seq=2','EVENT_SEQUENCE_GAP'),
])
async def test_snapshot_does_not_hide_wrong_events_or_sequence_gaps(database,sql,code):
    sessions,owner,_,_=database
    reader,run,_,_=await _registered_quote(database)
    assert await reader.process(run)
    async with sessions.begin() as db:
        await db.execute(text(sql),{'run':run})
    with pytest.raises(RuntimeFailure) as rejected:
        _=[entry async for entry in reader.events(owner,run,0)]
    assert (rejected.value.status,rejected.value.code)==(503,code)
