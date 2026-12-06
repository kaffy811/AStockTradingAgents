"""Package-only acceptance worker. Synthetic credentials/HTTP, local test PG only.

Run with Python -I from an extracted executor. No tests or application source
from the repository is imported. The outer runner supplies an isolated database
fixture, an archive of synthetic originals and an internal-only Docker network.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(sys.argv[1]).resolve()
INPUT = json.loads((WORK/'input.json').read_bytes())
FROZEN = json.loads((ROOT/'executor-manifest.json').read_bytes())
APP_ROOT = ROOT/'backend/app'
sys.path.insert(0, str(ROOT/'backend'))


class PackageImports(importlib.abc.MetaPathFinder):
    """Reject any application module not frozen in this extracted package."""
    def find_spec(self, fullname: str, path=None, target=None):
        if fullname != 'app' and not fullname.startswith('app.'):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is None:
            raise ModuleNotFoundError('FROZEN_PACKAGE_MODULE_ABSENT: '+fullname)
        if spec.origin is not None:
            actual = Path(spec.origin).resolve()
            if not actual.is_relative_to(APP_ROOT):
                raise ImportError('HOST_APPLICATION_FALLBACK_FORBIDDEN')
            relative = str(actual.relative_to(ROOT))
            if FROZEN['files'].get(relative) != hashlib.sha256(actual.read_bytes()).hexdigest():
                raise ImportError('UNFROZEN_APPLICATION_MODULE')
        elif any(not Path(p).resolve().is_relative_to(APP_ROOT) for p in spec.submodule_search_locations or ()):
            raise ImportError('HOST_NAMESPACE_FALLBACK_FORBIDDEN')
        return spec


sys.meta_path.insert(0, PackageImports())
PG_ADDRESS = (INPUT['database_host'], INPUT['database_port'])
CONNECT = socket.socket.connect
CONNECT_EX = socket.socket.connect_ex
DENIED = []


def allowed_address(address: object) -> bool:
    return isinstance(address, tuple) and address[:2] == PG_ADDRESS


def connect(sock, address):
    if not allowed_address(address):
        DENIED.append('NON_TEST_DATABASE_CONNECTION')
        raise PermissionError('ONLY_ISOLATED_POSTGRESQL_ALLOWED')
    return CONNECT(sock, address)


def connect_ex(sock, address):
    if not allowed_address(address):
        DENIED.append('NON_TEST_DATABASE_CONNECTION')
        raise PermissionError('ONLY_ISOLATED_POSTGRESQL_ALLOWED')
    return CONNECT_EX(sock, address)


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex

import httpx
from fastapi import Header, HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from app.ai_engine_v2.beta_capture import BetaOnceCapture, CaptureError, PrivateIntentJournal
from app.ai_engine_v2.beta_equity_source import FIELDS
from app.ai_engine_v2.beta_source_tasks import FiniteTaskLedger, SourceTaskManifest
from app.ai_engine_v2.beta_source_store import BetaCaptureStore, collect_first_close
from app.ai_engine_v2.beta_source_application import build_beta_source_slice
from app.services.industry_source_archive import PrivateSourceArchive
from app.services.provider_request_budget import PostgresAccountPermit, ProviderBudgetError, approve_policy

TOKEN = 'synthetic-beta-source-token'
KEY = b'synthetic-archive-key-only-000000000'


def save(name: str, value: object) -> None:
    path = WORK/name
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def send_count() -> int:
    p = WORK/'mock-send-count.json'
    return json.loads(p.read_bytes()) if p.exists() else 0


def response_body(m: SourceTaskManifest, endpoint: str, params: dict) -> dict:
    if endpoint == 'stock_basic':
        rows = [{k: getattr(r, k) for k in ('ts_code','symbol','name','exchange')}
                | {'list_status':'L','list_date':'20200101','delist_date':None}
                for r in m.profile.scope.equities]
    elif endpoint == 'trade_cal':
        rows = [{'exchange':'SSE','cal_date':m.trade_date.strftime('%Y%m%d'),
                 'is_open':1,'pretrade_date':(m.trade_date-timedelta(days=1)).strftime('%Y%m%d')}]
    else:
        rows = [{'ts_code':params['ts_code'],'trade_date':params['trade_date'],
                 'open':'20','high':'22','low':'19','close':'21','pre_close':'20',
                 'change':'1','pct_chg':'5','vol':'100','amount':'210'}]
    return {'code':0,'data':{'fields':list(FIELDS[endpoint]),
                            'items':[[r[k] for k in FIELDS[endpoint]] for r in rows]}}


async def verify_midnight(sessions) -> dict:
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(hour=23,minute=59,second=50,microsecond=0)
    current = [now]
    async def clock(_): return current[0]
    await approve_policy(sessions,account_ref='c'*64,token='synthetic-midnight-token',daily_limit=1,minute_limit=1,
        valid_from=now-timedelta(minutes=1),valid_until=now+timedelta(hours=1),
        approved_by='synthetic-package-midnight-check',manifest_hash='e'*64)
    permit = PostgresAccountPermit(sessions,'c'*64,'synthetic-midnight-token',_clock=clock)
    first = uuid4()
    assert await permit.reserve(first,'daily','e'*64)
    await permit.outcome(first,'unknown','transport_timeout')
    current[0] += timedelta(seconds=20)
    try:
        await permit.reserve(uuid4(),'daily','e'*64)
    except ProviderBudgetError as exc:
        assert str(exc) == 'PROVIDER_BUDGET_EXHAUSTED'
    else: raise AssertionError('rolling minute reset at midnight')
    current[0] += timedelta(minutes=1)
    assert await permit.reserve(uuid4(),'daily','e'*64)
    async with sessions() as db:
        assert await db.scalar(text("SELECT count(*) FROM provider_requests WHERE account_ref=:a"),{'a':'c'*64}) == 2
    return {'shanghai_daily_reset':True,'cross_midnight_rolling_minute_preserved':True,'unknown_history_preserved':True}


async def full_flow(capture, store, acceptance, m) -> dict:
    result = await collect_first_close(capture,store)
    assert send_count() == 7 and len(result['captures']) == 5
    assert (await collect_first_close(capture,store))['captures'] == result['captures']
    assert send_count() == 7
    async def auth(authorization: str | None = Header(default=None)) -> UUID:
        if authorization == 'Bearer synthetic-owner': return m.owner_id
        if authorization == 'Bearer synthetic-other': return UUID(INPUT['other_owner_id'])
        raise HTTPException(401)
    sliced = build_beta_source_slice(store,auth)
    snapshots = []
    cutoff = datetime.now(timezone.utc).isoformat()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sliced.app),
            base_url='https://isolated.test',headers={'Authorization':'Bearer synthetic-owner'}) as client:
        for identity in m.profile.scope.equities:
            request = {'entity_id':identity.entity_id,'capture_id':result['captures'][identity.entity_id],'as_of':cutoff}
            response = await client.post('/api/v2/beta/close-snapshots',json=request)
            assert response.status_code == 200, response.text
            packet = response.json()
            assert packet['source_time'] is None and packet['freshness'] == 'unknown'
            assert packet['data']['context']['evidence'][0]['value'] == '21'
            assert (await client.post('/api/v2/beta/close-snapshots',json=request)).json() == packet
            conversation = uuid4()
            async with acceptance() as db,db.begin():
                await db.execute(text("INSERT INTO chat_sessions(id,user_id,status) VALUES(:id,:owner,'active')"),
                                 {'id':conversation,'owner':m.owner_id})
            body = {'conversation_id':str(conversation),'expected_context_revision':0,'query':identity.name+'当前价',
                    'page_context':{'entity_id':identity.entity_id,'snapshot_id':packet['snapshot_id'],'explicitly_attached':True}}
            key = str(uuid4())
            registered = await client.post('/api/v2/chat/turns',json=body,headers={'Idempotency-Key':key})
            assert registered.status_code == 202, registered.text
            run_id = registered.json()['run_id']
            assert await sliced.runtime.process(UUID(run_id))
            for suffix in ('','/evidence','/events'):
                read = await client.get('/api/v2/chat/runs/'+run_id+suffix)
                assert read.status_code == 200, read.text
                if suffix == '/events': assert 'event: answer_committed' in read.text
                elif not suffix: assert read.json()['model_status'] == 'disabled' and read.json()['answer_completeness'] == 'partial'
                foreign = await client.get('/api/v2/chat/runs/'+run_id+suffix,headers={'Authorization':'Bearer synthetic-other'})
                assert foreign.status_code == 404 and 'CHAT_TURN_NOT_AVAILABLE' in foreign.text
            assert (await client.post('/api/v2/chat/turns',json=body,headers={'Idempotency-Key':key})).json()['run_id'] == run_id
            assert (await client.post('/api/v2/beta/close-snapshots',json={**request,'close':'888.88'})).status_code == 422
            snapshots.append({'entity_id':identity.entity_id,'snapshot_id':packet['snapshot_id'],'run_id':run_id,
                              'json_evidence_sse':True,'same_key_replayed':True})
        # A frozen snapshot cannot remain usable when its original is lost.
        identity = m.profile.scope.equities[0]
        ref = capture.archive.read_signed('receipt',result['receipts']['first_close_'+identity.symbol])['payload_sha256']
        raw_path = WORK/'archive'/('raw-'+ref)
        original = raw_path.read_bytes()
        raw_path.unlink()  # Explicitly disposable synthetic fixture only.
        try:
            assert (await client.get('/api/v2/chat/runs/'+snapshots[0]['run_id'])).status_code == 503
        finally:
            fd = os.open(raw_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(fd,'wb') as stream: stream.write(original)
        assert (await client.get('/api/v2/chat/runs/'+snapshots[0]['run_id'])).status_code == 200
    assert send_count() == 7
    return {'snapshots':snapshots,'five_capture_snapshot_answer_replays':True,'lost_original_refused':True}


async def main() -> None:
    mode = INPUT['mode']
    spec = importlib.util.spec_from_file_location('frozen_operator', ROOT/'scripts/run_ai_beta_source.py')
    operator = importlib.util.module_from_spec(spec); spec.loader.exec_module(operator)
    operator.verify_executor({'executor_manifest':str(ROOT/'executor-manifest.json'),'executor_sha256':FROZEN['executor_sha256']})
    from importlib import metadata as library_metadata
    runtime = json.loads((ROOT/'docs/implementation/ai-engine-v2/beta-executor-runtime.v1.json').read_bytes())
    versions = {name:library_metadata.version(name) for name in runtime['third_party_versions']}
    if sys.platform == 'linux':
        assert versions == runtime['third_party_versions']
        assert sys.version.split()[0] == runtime['python_version']
    save('runtime-distributions.json', sorted((d.metadata['Name'],d.version) for d in library_metadata.distributions()))
    authority_engine = create_async_engine(INPUT['authority_url'],pool_size=2,max_overflow=0,hide_parameters=True)
    acceptance_engine = create_async_engine(INPUT['acceptance_url'],pool_size=2,max_overflow=0,hide_parameters=True)
    authority = async_sessionmaker(authority_engine,expire_on_commit=False)
    acceptance = async_sessionmaker(acceptance_engine,expire_on_commit=False)
    m = SourceTaskManifest.model_validate_json(json.dumps(INPUT['manifest']))
    ready = asyncio.Event()
    async def transport(request):
        value = json.loads(request.content)
        assert value['token'] == TOKEN
        save('mock-send-count.json',send_count()+1)
        ready.set()
        if mode == 'die_after_send':
            save('ready.json',{'state':'mock HTTP entered after reservation commit'})
            await asyncio.Event().wait()
        if mode == 'cancel': await asyncio.Event().wait()
        if mode == 'timeout': raise httpx.ReadTimeout('synthetic timeout')
        return httpx.Response(200,json=response_body(m,value['api_name'],value['params']))
    try:
        with PrivateSourceArchive(WORK/'archive',KEY) as archive:
            capture = BetaOnceCapture(FiniteTaskLedger(authority,m,TOKEN),archive,PrivateIntentJournal(WORK/'journal'),
                                      _transport=httpx.MockTransport(transport))
            store = BetaCaptureStore(acceptance,capture.ledger,archive)
            details = {}
            slot = m.slots[0]
            if mode == 'full':
                from argparse import Namespace
                save('manifest.json',m.model_dump(mode='json'))
                key_file = WORK/'synthetic-key'
                fd = os.open(key_file,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                with os.fdopen(fd,'wb') as stream: stream.write(KEY)
                config = {'kind':'beta_source_operator.v1','environment':'isolated_acceptance',
                    'executor_manifest':str(ROOT/'executor-manifest.json'),'executor_sha256':FROZEN['executor_sha256'],
                    'manifest':str(WORK/'manifest.json'),'manifest_sha256':m.sha256,
                    'authority_database_env':'R42_TEST_AUTHORITY_DSN','acceptance_database_env':'R42_TEST_ACCEPTANCE_DSN',
                    'token_env':'R42_SYNTHETIC_TOKEN','archive_root':str(WORK/'archive'),
                    'archive_key_file':str(key_file),'journal_root':str(WORK/'journal')}
                save('operator-config.json',config)
                os.environ.update(R42_TEST_AUTHORITY_DSN=INPUT['authority_url'],R42_TEST_ACCEPTANCE_DSN=INPUT['acceptance_url'],R42_SYNTHETIC_TOKEN=TOKEN)
                args = Namespace(config=WORK/'operator-config.json',command='check')
                assert (await operator.run(args))['provider_calls'] == 0
                real_capture_class = operator.BetaOnceCapture
                operator.BetaOnceCapture = lambda *a,**kw: real_capture_class(*a,**kw,_transport=httpx.MockTransport(transport))
                try:
                    args.command = 'capture'
                    assert (await operator.run(args))['actual_registered_slots'] == 7
                finally:
                    operator.BetaOnceCapture = real_capture_class
                details = await full_flow(capture,store,acceptance,m)
                args.command = 'replay'
                assert len((await operator.run(args))['replay_verified']) == 5
                assert send_count() == 7
                details['operator_check_capture_replay'] = True
                details['midnight'] = await verify_midnight(authority)
            elif mode == 'reserve':
                assert await capture.ledger.permit(slot).reserve(slot.request_id,slot.request.endpoint,slot.request.parameter_sha256)
                assert not await capture.ledger.permit(slot).reserve(slot.request_id,slot.request.endpoint,slot.request.parameter_sha256)
                assert send_count() == 0
            elif mode == 'die_after_send': await capture.capture(slot)
            else:
                if mode == 'cancel':
                    task = asyncio.create_task(capture.capture(slot)); await ready.wait(); task.cancel()
                    try: await task
                    except asyncio.CancelledError: pass
                    else: raise AssertionError('cancellation swallowed')
                elif mode == 'commit_unknown':
                    def failed_ack(_): raise RuntimeError('synthetic post-commit callback failure')
                    event.listen(Session,'after_commit',failed_ack)
                    try:
                        try: await capture.capture(slot)
                        except CaptureError as exc: assert 'RESERVATION_NOT_CONFIRMED' in str(exc)
                        else: raise AssertionError('unconfirmed reservation allowed a send')
                    finally: event.remove(Session,'after_commit',failed_ack)
                    assert send_count() == 0
                elif mode == 'expired':
                    assert datetime.now(timezone.utc) >= m.valid_until
                    try: await capture.capture(slot)
                    except CaptureError as exc: assert 'WINDOW_CLOSED' in str(exc)
                    else: raise AssertionError('expired task allowed a send')
                    assert send_count() == 0
                elif mode != 'recover':
                    try: await capture.capture(slot)
                    except CaptureError: pass
                    else: raise AssertionError('fault allowed successful capture')
                if mode != 'expired':
                    for attempt in (slot,m.slots[1]):
                        try: await capture.capture(attempt)
                        except (CaptureError,ValueError): pass
                        else: raise AssertionError('unsettled task resumed')
                details['no_resend_after_fault'] = True
                assert send_count() == (0 if mode in {'commit_unknown','expired'} else 1)
            async with authority() as db:
                rows = (await db.execute(text('SELECT id FROM provider_requests WHERE account_ref=:a'),{'a':m.profile.account_ref})).all()
                old_status = await db.scalar(text('SELECT status FROM provider_request_outcomes WHERE request_id=:id'),{'id':UUID(INPUT['old_request_id'])})
                assert old_status == 'unknown'
                assert len(rows) == (8 if mode == 'full' else 1 if mode == 'expired' else 2)
            assert authority_engine.pool.checkedout() == acceptance_engine.pool.checkedout() == 0
        loaded = {}
        for name,module in tuple(sys.modules.items()):
            if name == 'app' or name.startswith('app.'):
                path = getattr(module,'__file__',None)
                if path:
                    path = Path(path).resolve()
                    assert path.is_relative_to(APP_ROOT)
                    loaded[name] = str(path.relative_to(ROOT))
        assert 'app.services.chat_industry_ranking' not in loaded
        assert not DENIED
        save('result.json',{'status':'passed','mode':mode,'system':sys.platform,'python_isolated':bool(sys.flags.isolated),
            'executor_sha256':FROZEN['executor_sha256'],'data_kind':'synthetic_signed_fixture_not_provider_sample',
            'mock_http_sends':send_count(),'old_unknown_request_preserved':True,'shared_account_rows':len(rows),
            'application_module_origins':loaded,'repository_app_fallback':False,
            'external_socket_attempts':len(DENIED),'real_vendor_calls':0,'model_calls':0,**details})
        print(json.dumps({'status':'passed','mode':mode,'mock_http_sends':send_count(),'system':sys.platform}))
    finally:
        await authority_engine.dispose()
        await acceptance_engine.dispose()


if __name__ == '__main__': asyncio.run(main())
