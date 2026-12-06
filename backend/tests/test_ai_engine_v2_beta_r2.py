"""Real isolated PG/ASGI, synthetic signed source and HTTP transport only."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
from fastapi import Header, HTTPException
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text, event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.ai_engine_v2.beta_equity_source import BetaSourceProfile, FIELDS, BetaSourceRejected
from app.ai_engine_v2.beta_capture import BetaOnceCapture, CaptureError, PrivateIntentJournal
from app.ai_engine_v2.beta_source_tasks import build_task, approve_task, FiniteTaskLedger
from app.ai_engine_v2.beta_source_store import BetaCaptureStore, collect_first_close
from app.ai_engine_v2.beta_source_application import build_beta_source_slice
from app.services.provider_request_budget import PostgresAccountPermit, ProviderBudgetError, approve_policy
from tests.test_ai_engine_v2_postgres import database
from tests.test_ai_engine_v2_beta_equity_source import source as r1_source

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "synthetic-beta-source-token"


@pytest_asyncio.fixture
async def r2(database, tmp_path):
    sessions, owner, other, conversation = database
    admin = await asyncpg.connect(user="v2_test", password="synthetic-ci-only", database="v2_test", host="127.0.0.1", port=55431)
    try:
        await admin.execute('CREATE DATABASE beta_r2_authority')
    finally:
        await admin.close()
    authority_engine = create_async_engine(sessions.kw['bind'].url.set(database='beta_r2_authority'), pool_size=2, max_overflow=0, hide_parameters=True)
    authority = async_sessionmaker(authority_engine, expire_on_commit=False)
    gen = r1_source.__wrapped__(tmp_path.resolve())
    original = next(gen)
    archive = original["archive"]
    spec = importlib.util.spec_from_file_location("provider_test_migration", ROOT/"backend/alembic/versions/2026_11_18_0001_provider_account_budget.py")
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    statements = []; migration.op = SimpleNamespace(execute=statements.append); migration.upgrade()
    async with authority() as db, db.begin():
        await db.execute(text("CREATE TABLE alembic_version(version_num text PRIMARY KEY)"))
        await db.execute(text("INSERT INTO alembic_version VALUES('j4e5f6g7h8i9')"))
        await db.execute(text("CREATE TABLE industry_collection_runs(id uuid PRIMARY KEY,status text CONSTRAINT industry_collection_runs_status_check CHECK(status IN ('collecting')))"))
        await db.execute(text("CREATE FUNCTION industry_v2_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'IMMUTABLE'; END $$"))
        for sql in statements:
            await db.execute(text(sql))
    conn = await asyncpg.connect(user="v2_test", password="synthetic-ci-only", database="beta_r2_authority", host="127.0.0.1", port=55431)
    try:
        await conn.execute((ROOT/"docs/implementation/ai-engine-v2/sql/004_beta_source_capture.sql").read_text())
    finally:
        await conn.close()
    conn = await asyncpg.connect(user="v2_test", password="synthetic-ci-only", database="v2_test", host="127.0.0.1", port=55431)
    try:
        await conn.execute((ROOT/"docs/implementation/ai-engine-v2/sql/005_beta_close_snapshots.sql").read_text())
    finally:
        await conn.close()
    now = datetime.now(timezone.utc)
    identities = tuple(r.model_copy(update={"verified_at": now-timedelta(hours=2)}) for r in original["profile"].scope.equities)
    scope = original["profile"].scope.model_copy(update={"equities": identities})
    review = archive.read_signed("bundle", original["profile"].source_use_review_ref)
    review.update(owner_ids=[str(owner)],reviewed_at=(now-timedelta(minutes=4)).isoformat(),
                  valid_from=(now-timedelta(days=1)).isoformat(),valid_until=(now+timedelta(days=2)).isoformat())
    review_ref = archive.write_signed("bundle", review)
    config = archive.write_signed("bundle", {"kind":"beta_archive_config.v1","account_ref":"a"*64,
        "release_id":"synthetic-r2","image_sha256":"d"*64})
    p = original["profile"].model_copy(update={"scope":scope,"roster_sha256":scope.roster_sha256,
        "source_use_review_ref":review_ref,"archive_config_ref":config,"release_id":"synthetic-r2",
        "valid_from":now-timedelta(minutes=3),"valid_until":now+timedelta(days=1)})
    day = now.astimezone(__import__('zoneinfo').ZoneInfo('Asia/Shanghai')).date()-timedelta(days=7)
    manifest = build_task(p,task_id=uuid4(),owner_id=owner,trade_date=day,start=now,end=now+timedelta(minutes=10),now=now)
    await approve_policy(authority,account_ref=p.account_ref,token=TOKEN,daily_limit=8000,minute_limit=50,
        valid_from=now-timedelta(minutes=1),valid_until=now+timedelta(minutes=20),approved_by="synthetic-old-policy",manifest_hash="9"*64)
    legacy = PostgresAccountPermit(authority,p.account_ref,TOKEN)
    old_id = uuid4(); await legacy.reserve(old_id,"daily","0"*64)
    await legacy.outcome(old_id,"unknown","transport_timeout")
    await approve_task(authority,manifest,token=TOKEN,approval_ref="synthetic-finite-approval-"+str(manifest.task_id))
    ledger = FiniteTaskLedger(authority,manifest,TOKEN)
    calls = []
    def body(api, params):
        if api == "stock_basic":
            rows = [{"ts_code":r.ts_code,"symbol":r.symbol,"name":r.name,"exchange":r.exchange,
                "list_status":"L","list_date":"20200101","delist_date":None} for r in scope.equities]
        elif api == "trade_cal":
            rows = [{"exchange":"SSE","cal_date":day.strftime('%Y%m%d'),"is_open":1,"pretrade_date":(day-timedelta(days=1)).strftime('%Y%m%d')}]
        else:
            rows = [{**original['daily'],"ts_code":params['ts_code'],"trade_date":day.strftime('%Y%m%d')}]
        return {"code":0,"data":{"fields":list(FIELDS[api]),"items":[[r[k] for k in FIELDS[api]] for r in rows]}}
    async def handler(request):
        value=json.loads(request.content);calls.append(value)
        return httpx.Response(200,json=body(value['api_name'],value['params']))
    capture = BetaOnceCapture(ledger,archive,PrivateIntentJournal(tmp_path.resolve()/"journal"),_transport=httpx.MockTransport(handler))
    store = BetaCaptureStore(sessions,ledger,archive)
    async def auth(authorization: str | None = Header(default=None)):
        if authorization=="Bearer synthetic-owner":return owner
        if authorization=="Bearer synthetic-other":return other
        raise HTTPException(401)
    sliced = build_beta_source_slice(store,auth)
    try:
        yield dict(sessions=sessions,authority=authority,owner=owner,other=other,conversation=conversation,
            profile=p,manifest=manifest,archive=archive,capture=capture,store=store,slice=sliced,
            calls=calls,body=body,legacy=legacy,old_id=old_id,tmp_path=tmp_path.resolve())
    finally:
        await authority_engine.dispose()
        conn = await asyncpg.connect(user="v2_test", password="synthetic-ci-only", database="v2_test", host="127.0.0.1", port=55431)
        try:
            await conn.execute('DROP DATABASE beta_r2_authority')
        finally:
            await conn.close();gen.close()


async def test_seven_capture_real_pg_snapshot_json_sse_and_raw_replay(r2):
    result = await collect_first_close(r2['capture'],r2['store'])
    assert len(r2['calls'])==7 and len(result['captures'])==5
    async with r2['authority']() as db:
        assert await db.scalar(text('SELECT count(*) FROM provider_requests'))==8  # Includes OLD unknown request.
        assert await db.scalar(text('SELECT count(*) FROM provider_request_outcomes WHERE status=\'completed\''))==7
    m=r2['manifest'];entity=m.profile.scope.equities[0].entity_id;cutoff=datetime.now(timezone.utc)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=r2['slice'].app),base_url='https://isolated.test',headers={'Authorization':'Bearer synthetic-owner'}) as client:
        request={'entity_id':entity,'capture_id':result['captures'][entity],'as_of':cutoff.isoformat()}
        prepared=await client.post('/api/v2/beta/close-snapshots',json=request)
        assert prepared.status_code==200, prepared.text
        packet=prepared.json();assert packet['source_time'] is None and packet['freshness']=='unknown'
        assert (await client.post('/api/v2/beta/close-snapshots',json={**request,'close':'9999'})).status_code==422
        assert (await client.post('/api/v2/beta/close-snapshots',json=request,headers={'Authorization':'Bearer synthetic-other'})).status_code==404
        assert (await client.post('/api/v2/beta/close-snapshots',json=request,headers={'Authorization':''})).status_code==401
        assert (await client.post('/api/v2/beta/close-snapshots',json={**request,'as_of':(cutoff+timedelta(days=1)).isoformat()})).status_code==422
        assert packet['data']['context']['fixture_only'] is False  # Gate actually ran; inputs are nevertheless synthetic test originals.
        body={'conversation_id':str(r2['conversation']),'expected_context_revision':0,'query':m.profile.scope.equities[0].name+'当前价',
              'page_context':{'entity_id':entity,'snapshot_id':packet['snapshot_id'],'explicitly_attached':True}}
        key=str(uuid4());registered=await client.post('/api/v2/chat/turns',json=body,headers={'Idempotency-Key':key})
        assert registered.status_code==202
        from uuid import UUID
        run=UUID(registered.json()['run_id']);assert await r2['slice'].runtime.process(run)
        state=await client.get(f'/api/v2/chat/runs/{run}');assert state.status_code==200,state.text
        assert state.json()['answer_completeness']=='partial' and state.json()['model_status']=='disabled'
        assert (await client.get(f'/api/v2/chat/runs/{run}/evidence')).status_code==200
        stream=await client.get(f'/api/v2/chat/runs/{run}/events');assert stream.status_code==200 and 'event: answer_committed' in stream.text
        assert (await client.post('/api/v2/chat/turns',json=body,headers={'Idempotency-Key':key})).json()['run_id']==str(run)
        assert (await client.post('/api/v2/beta/close-snapshots',json=request)).json()==packet
        for suffix in ('','/evidence','/events'):
            foreign=await client.get(f'/api/v2/chat/runs/{run}'+suffix,headers={'Authorization':'Bearer synthetic-other'})
            assert foreign.status_code==404 and 'CHAT_TURN_NOT_AVAILABLE' in foreign.text
        ref=r2['archive'].read_signed('receipt',result['receipts']['first_close_'+m.profile.scope.equities[0].symbol])['payload_sha256']
        (r2['tmp_path']/'synthetic-archive'/('raw-'+ref)).unlink()
        assert (await client.get(f'/api/v2/chat/runs/{run}')).status_code==503
    assert len(r2['calls'])==7


async def test_legacy_wrong_slot_and_skip_predecessor_refused_without_reset(r2):
    with pytest.raises(Exception):await r2['legacy'].reserve(uuid4(),'daily','0'*64)
    with pytest.raises(Exception):
        s=r2['manifest'].slots[2];await r2['capture'].ledger.permit(s).reserve(s.request_id,s.request.endpoint,s.request.parameter_sha256)
    async with r2['authority']() as db:assert await db.scalar(text('SELECT count(*) FROM provider_requests'))==1
    assert r2['calls']==[]


async def test_same_slot_capture_race_and_replay_only_send_once(r2):
    import asyncio
    s=r2['manifest'].slots[0]
    results=await asyncio.gather(*(r2['capture'].capture(s) for _ in range(2)),return_exceptions=True)
    assert sum(isinstance(r,str) for r in results)==1 and len(r2['calls'])==1
    ref=next(x for x in results if isinstance(x,str))
    assert await r2['capture'].capture(s)==ref and len(r2['calls'])==1


@pytest.mark.parametrize('fault',['timeout','402','invalid_json','cancel'])
async def test_failure_unknown_cancel_and_restart_do_not_resend(r2,fault):
    import asyncio
    entered=asyncio.Event()
    async def fail(request):
        r2['calls'].append('attempt');entered.set()
        if fault=='timeout':raise httpx.ReadTimeout('synthetic timeout')
        if fault=='cancel':await asyncio.Event().wait()
        if fault=='402':return httpx.Response(402,json={'error':'synthetic'})
        return httpx.Response(200,json=[])
    capture=BetaOnceCapture(r2['capture'].ledger,r2['archive'],r2['capture'].journal,_transport=httpx.MockTransport(fail))
    s=r2['manifest'].slots[0]
    if fault=='cancel':
        task=asyncio.create_task(capture.capture(s));await entered.wait();task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    else:
        with pytest.raises(CaptureError):await capture.capture(s)
    restarted=BetaOnceCapture(r2['capture'].ledger,r2['archive'],r2['capture'].journal,_transport=httpx.MockTransport(lambda _:pytest.fail('must not resend')))
    with pytest.raises(CaptureError):await restarted.capture(s)
    with pytest.raises(CaptureError):await restarted.capture(r2['manifest'].slots[1])
    assert len(r2['calls'])==1


async def test_durable_intent_blocks_recovery_even_if_reservation_never_committed(r2):
    s=r2['manifest'].slots[0]
    r2['capture'].journal.begin(s,r2['manifest'].sha256)
    with pytest.raises(CaptureError,match='UNKNOWN_NO_RESEND'):await r2['capture'].capture(s)
    assert r2['calls']==[]


async def test_commit_after_callback_failure_closes_session_and_sends_nothing(r2):
    sessions=r2['authority'];sync=sessions.kw['bind'].sync_engine
    def after_commit(connection):
        raise RuntimeError('synthetic callback after COMMIT')
    # Session after_commit runs after the DB has committed the reservation.
    from sqlalchemy.orm import Session
    event.listen(Session,'after_commit',after_commit)
    try:
        with pytest.raises(CaptureError,match='RESERVATION_NOT_CONFIRMED'):
            await r2['capture'].capture(r2['manifest'].slots[0])
    finally:event.remove(Session,'after_commit',after_commit)
    assert r2['calls']==[] and sessions.kw['bind'].pool.checkedout()==0
    with pytest.raises(CaptureError):await r2['capture'].capture(r2['manifest'].slots[0])


async def test_local_worker_kill_after_send_preserves_reservation_and_refuses_resend(r2):
    import asyncio
    import os
    import sys
    marker=r2['tmp_path']/'synthetic-sent-marker'
    code='''
import asyncio,json,sys
from pathlib import Path
import httpx
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.ai_engine_v2.beta_source_tasks import SourceTaskManifest,FiniteTaskLedger
from app.ai_engine_v2.beta_capture import BetaOnceCapture,PrivateIntentJournal
from app.services.industry_source_archive import PrivateSourceArchive
async def main():
 m=SourceTaskManifest.model_validate_json(sys.argv[1]);root=Path(sys.argv[2]);marker=Path(sys.argv[3])
 e=create_async_engine('postgresql+asyncpg://v2_test:synthetic-ci-only@127.0.0.1:55431/beta_r2_authority',hide_parameters=True)
 async def transport(request):
  marker.write_text('synthetic HTTP accepted; no external send');await asyncio.Event().wait()
 with PrivateSourceArchive(root/'synthetic-archive',b'synthetic-archive-key-only-000000000') as archive:
  c=BetaOnceCapture(FiniteTaskLedger(async_sessionmaker(e),m,'synthetic-beta-source-token'),archive,PrivateIntentJournal(root/'journal'),_transport=httpx.MockTransport(transport))
  await c.capture(m.slots[0])
asyncio.run(main())
'''
    process=await asyncio.create_subprocess_exec(sys.executable,'-c',code,r2['manifest'].model_dump_json(),str(r2['tmp_path']),str(marker),
        env={**os.environ,'PYTHONPATH':str(ROOT/'backend'),'TUSHARE_TOKEN':'','GEMINI_API_KEY':''},
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(8):
            while not marker.exists() and process.returncode is None:await asyncio.sleep(.02)
        assert marker.exists()
        process.kill();await process.communicate();assert process.returncode < 0
        slot=r2['manifest'].slots[0]
        with pytest.raises(CaptureError,match='UNKNOWN_NO_RESEND'):await r2['capture'].capture(slot)
        assert r2['calls']==[]
        async with r2['authority']() as db:
            assert await db.scalar(text('SELECT count(*) FROM provider_requests'))==2
            assert await db.scalar(text('SELECT count(*) FROM provider_requests WHERE id=:id'),{'id':slot.request_id})==1
            assert await db.scalar(text('SELECT count(*) FROM provider_request_outcomes WHERE request_id=:id'),{'id':slot.request_id})==0
    finally:
        if process.returncode is None:process.kill();await process.communicate()


@pytest.mark.parametrize('fault',['closed','wrong_identity'])
async def test_bad_metadata_stops_before_any_daily_send(r2,fault):
    async def handler(request):
        value=json.loads(request.content);r2['calls'].append(value)
        payload=r2['body'](value['api_name'],value['params'])
        if fault=='closed' and value['api_name']=='trade_cal':payload['data']['items'][0][2]=0
        if fault=='wrong_identity' and value['api_name']=='stock_basic':payload['data']['items'][0][2]='错误证券'
        return httpx.Response(200,json=payload)
    c=BetaOnceCapture(r2['capture'].ledger,r2['archive'],r2['capture'].journal,_transport=httpx.MockTransport(handler))
    with pytest.raises(CaptureError):await collect_first_close(c,r2['store'])
    assert len(r2['calls'])==2 and all(x['api_name']!='daily' for x in r2['calls'])


async def test_slot_parameters_manifest_immutable_and_shared_daily_count_preserved(r2):
    from sqlalchemy.exc import DBAPIError
    slot=r2['manifest'].slots[0]
    with pytest.raises(DBAPIError):
        async with r2['authority']() as db,db.begin():
            await db.execute(text('UPDATE beta_source_slots SET params_hash=:h WHERE request_id=:id'),{'h':'0'*64,'id':slot.request_id})
    with pytest.raises(Exception):await r2['capture'].ledger.permit(slot).reserve(slot.request_id,slot.request.endpoint,'0'*64)
    assert r2['calls']==[]
    async with r2['authority']() as db:
        assert await db.scalar(text('SELECT count(*) FROM provider_requests'))==1
        assert await db.scalar(text("SELECT status FROM provider_request_outcomes WHERE request_id=:id"),{'id':r2['old_id']})=='unknown'


async def test_archive_failure_after_send_keeps_unknown_and_cannot_resend(r2,monkeypatch):
    def reject_raw(_):raise OSError('synthetic disk write failure')
    monkeypatch.setattr(r2['archive'],'write_raw',reject_raw)
    s=r2['manifest'].slots[0]
    with pytest.raises(CaptureError,match='ARCHIVE_OR_SETTLEMENT_UNCONFIRMED'):await r2['capture'].capture(s)
    assert len(r2['calls'])==1
    with pytest.raises(CaptureError,match='UNKNOWN_NO_RESEND'):await r2['capture'].capture(s)
    assert len(r2['calls'])==1
    async with r2['authority']() as db:
        assert await db.scalar(text('SELECT count(*) FROM provider_requests WHERE id=:id'),{'id':s.request_id})==1
        assert await db.scalar(text('SELECT count(*) FROM provider_request_outcomes WHERE request_id=:id'),{'id':s.request_id})==0
