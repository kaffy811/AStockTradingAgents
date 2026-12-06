"""New R3 source/model/role boundary: synthetic source and MockTransport ONLY."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from fastapi import Header, HTTPException
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.beta_capture import BetaOnceCapture, PrivateIntentJournal
from app.ai_engine_v2.beta_source_store import BetaCaptureStore, BetaClosePackets, BetaSnapshotRequest
from app.ai_engine_v2.beta_source_tasks import build_task, approve_task, FiniteTaskLedger
from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.gemini_trial import GeminiTrialCall, SYSTEM
from app.ai_engine_v2.model_use import ExternalModelUseGrant, ExternalModelUseGate, DISCLOSED_FIELDS, ORIGIN, restricted_close_request
from app.ai_engine_v2.private_model_application import build_private_model_source_slice, SourceRestrictedGeminiCall
from app.ai_engine_v2.target_permissions import target_runtime_grants
from app.ai_engine_v2.target_trial import TargetTrialPolicy, TargetTrialBinding, TargetTrialBudget, database_witness, install_target_policy
from app.ai_engine_v2.trial_budget import TrialError, TrialBudget, digest, canonical
from tests.test_ai_engine_v2_beta_r2 import r2, TOKEN
from tests.test_ai_engine_v2_postgres import database
from tests.test_ai_engine_v2_personal_source_use import personal
from tests.test_ai_engine_v2_gemini_trial import exact_proposal, response_body

ROOT=Path(__file__).resolve().parents[2]


def script_module(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest_asyncio.fixture
async def private_case(r2):
    now=datetime.now(timezone.utc);owner=r2['owner'];original=r2['sessions']
    profile,_=personal({'profile':r2['profile'],'archive':r2['archive'],'now':now,'kwargs':{'owner':owner}})
    profile=profile.model_copy(update={'version':'r2-'+'a'*24})
    manifest=build_task(profile,task_id=uuid4(),owner_id=owner,trade_date=r2['manifest'].trade_date,
        start=now,end=now+timedelta(minutes=10),now=now)
    await approve_task(r2['authority'],manifest,token=TOKEN,approval_ref='synthetic-r3-source')
    ledger=FiniteTaskLedger(r2['authority'],manifest,TOKEN)
    capture=BetaOnceCapture(ledger,r2['archive'],PrivateIntentJournal(r2['tmp_path']/'r3-journal'),_transport=r2['capture'].transport)
    store=BetaCaptureStore(original,ledger,r2['archive']);receipts={}
    for slot in manifest.slots[:3]:receipts[slot.request.slot_id]=await capture.capture(slot)
    entity=profile.scope.equities[0].entity_id;capture_id=await store.seal(entity,receipts)
    packet=await BetaClosePackets(store).prepare(owner,BetaSnapshotRequest(capture_id=capture_id,entity_id=entity,as_of=datetime.now(timezone.utc)))
    body=ChatRequest.model_validate_json(json.dumps({'conversation_id':str(r2['conversation']),
        'expected_context_revision':0,'query':profile.scope.equities[0].symbol+'收盘价',
        'page_context':{'entity_id':entity,'snapshot_id':str(packet.snapshot_id),'explicitly_attached':True}}))
    request=restricted_close_request(packet.data['context'],packet.data['templates'])
    wire=GeminiTrialCall.wire_request(request,2048);key=uuid4();archive=r2['archive']
    common={'owner_id':str(owner),'snapshot_id':str(packet.snapshot_id),'receiver':ORIGIN,
        'source_packet_sha256':digest(packet.model_dump(mode='json')),'wire_sha256':digest(wire),
        'parent_source_review_ref':profile.source_use_review_ref,'project':'synthetic-r3-project',
        'credential_sha256':hashlib.sha256(b'synthetic-r3-key').hexdigest()}
    consent=archive.write_raw(canonical({**common,'kind':'external_model_owner_consent.v1',
        'explicit_user_approval':True,'disclosed_fields':list(DISCLOSED_FIELDS),
        'price_value_disclosed':False,'website_display':False}).encode())
    fixture_doc=archive.write_raw(b'SYNTHETIC reviewed document; not actual supplier or Google permission')
    review=archive.write_signed('bundle',{**common,'kind':'source_processor_review.v1',
        'source_processing_confirmed':True,'google_paid_standard_confirmed':True,'contributor_tier':False,
        'supplier_processing_basis_ref':fixture_doc,'google_terms_ref':fixture_doc,'billing_review_ref':fixture_doc})
    grant=ExternalModelUseGrant(owner_id=owner,snapshot_id=packet.snapshot_id,
        source_packet_sha256=common['source_packet_sha256'],parent_source_review_ref=profile.source_use_review_ref,
        project=common['project'],credential_sha256=hashlib.sha256(b'synthetic-r3-key').hexdigest(),
        wire_sha256=digest(wire),user_consent_ref=consent,processing_review_ref=review,
        approved=True,approved_at=now-timedelta(minutes=1),expires_at=now+timedelta(hours=1))
    grant_ref=archive.write_signed('bundle',grant.model_dump(mode='json'))
    policy_id=uuid4()
    role='pxr3_test_'+uuid4().hex[:12]
    url=original.kw['bind'].url;ci=os.environ.get('CI')=='true'
    conn=await asyncpg.connect(user='v2_test',database='v2_test',host='127.0.0.1' if ci else os.environ['TRADING_V2_PG_SOCKET'],
        port=55431 if ci else 54731,**({'password':'synthetic-ci-only'} if ci else {}))
    try:
        base=Path(__file__).resolve().parents[2]/'docs/implementation/ai-engine-v2/sql'
        await conn.execute((base/'003_isolated_model_trials.sql').read_text())
        await conn.execute((base/'006_target_model_trial.sql').read_text())
        await conn.execute((base/'007_target_model_usage_links.sql').read_text())
        await conn.execute(f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD 'synthetic-ci-only'")
        await conn.execute(target_runtime_grants(role,owner=owner,conversation=r2['conversation'],snapshot=packet.snapshot_id,capture=capture_id,policy=policy_id))
    finally:await conn.close()
    async with original() as db:witness=await database_witness(db)
    files={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
           for p in script_module('build_ai_beta_executor').executable_paths()}
    executor={'files':files,'executor_sha256':digest(files),'production_enabled':False}
    binding=TargetTrialBinding(deployment_id=uuid4(),database_name='v2_test',database_witness_sha256=witness,
        runtime_role=role,conversation_id=r2['conversation'],idempotency_key=key,
        turn_request_sha256=digest(body.model_dump(mode='json')),snapshot_id=packet.snapshot_id,capture_id=capture_id,
        source_packet_sha256=common['source_packet_sha256'],source_use_review_ref=profile.source_use_review_ref,
        external_model_use_ref=grant_ref,wire_sha256=digest(wire),system_prompt_sha256=hashlib.sha256(SYSTEM.encode()).hexdigest(),
        executor_sha256=executor['executor_sha256'],image_sha256='f'*64)
    policy=TargetTrialPolicy(batch_id=policy_id,owner_id=owner,project=common['project'],approval_ref='synthetic-r3-new-approval',
        approved_at=now-timedelta(minutes=1),expires_at=now+timedelta(hours=1),
        binding_sha256=digest(binding.model_dump(mode='json')),credential_sha256=grant.credential_sha256,old_trial_evidence_ref='c'*64)
    approval={'kind':'r3_target_budget_approval.v1','approved':True,'approval_ref':policy.approval_ref,
        'policy_sha256':digest(policy.model_dump(mode='json')),'binding_sha256':policy.binding_sha256}
    await install_target_policy(original,policy,binding,approval)
    engine=create_async_engine(url.set(username=role,password='synthetic-ci-only'),pool_size=2,max_overflow=0,hide_parameters=True)
    sessions=async_sessionmaker(engine,expire_on_commit=False)
    targetstore=BetaCaptureStore(sessions,ledger,archive)
    budget=TargetTrialBudget(sessions,policy,binding);gate=ExternalModelUseGate(archive,grant_ref)
    calls=[];release=asyncio.Event();sent=asyncio.Event()
    async def handler(req):
        calls.append(req.url.path)
        assert req.url.host=='generativelanguage.googleapis.com'
        payload=json.loads(req.content)
        if 'countTokens' in req.url.path:
            if state['mode']=='revoke_after_count':gate.grant_ref=None
            return httpx.Response(200,json={'totalTokens':120})
        sent.set()
        if state['mode']=='timeout':raise httpx.ReadTimeout('synthetic')
        if state['mode']=='cancel':await release.wait()
        if state['mode']=='402':return httpx.Response(402,json={'error':'synthetic payment','usageMetadata':{'totalTokenCount':1}})
        if state['mode']=='usage_missing':return httpx.Response(200,json={'modelVersion':'gemini-3.8-flash'})
        if state['mode']=='bare_number':
            proposal=json.loads(exact_proposal(payload))
            proposal['blocks'][0]['text']='收盘价为888.88元。'
            return httpx.Response(200,json=response_body(proposal=json.dumps(proposal)))
        return httpx.Response(200,json=response_body(proposal=exact_proposal(payload)))
    state={'mode':'valid'}
    async def auth(authorization: str | None=Header(default=None)):
        if authorization=='Bearer synthetic-owner':return owner
        if authorization=='Bearer synthetic-other':return r2['other']
        raise HTTPException(401)
    slice=build_private_model_source_slice(targetstore,auth,budget=budget,use_gate=gate,
        api_key='synthetic-r3-key',transport=httpx.MockTransport(handler))
    try:
        yield dict(r2=r2,sessions=sessions,original=original,owner=owner,policy=policy,binding=binding,
            budget=budget,gate=gate,grant=grant,body=body,key=key,packet=packet,wire=wire,slice=slice,
            calls=calls,state=state,sent=sent,release=release,approval=approval,executor=executor,
            transport=httpx.MockTransport(handler))
    finally:
        await engine.dispose()
        conn=await asyncpg.connect(user='v2_test',database='v2_test',host='127.0.0.1' if ci else os.environ['TRADING_V2_PG_SOCKET'],port=55431 if ci else 54731,**({'password':'synthetic-ci-only'} if ci else {}))
        try:await conn.execute(f'DROP OWNED BY {role}; DROP ROLE {role}')
        finally:await conn.close()


async def register(c):
    return await c['slice'].runtime.accept(c['owner'],c['key'],c['body'])


async def test_real_program_private_mock_model_commit_sse_replay(private_case):
    c=private_case;run=await register(c);assert await c['slice'].runtime.process(run)
    runtime=c['slice'].runtime
    status=await runtime.status(c['owner'],run)
    assert status['model_status']=='enabled' and status['answer_completeness']=='partial'
    assert c['packet'].freshness.value=='unknown'
    assert (await runtime.evidence(c['owner'],run))['model_use_ref']==c['gate'].grant_ref
    events=[e async for e in runtime.events(c['owner'],run,0)]
    assert any(e.event=='answer_committed' for e in events)
    assert await register(c)==run and await runtime.process(run) is False
    assert (await runtime.status(c['owner'],run))==status and len(c['calls'])==2
    with pytest.raises(RuntimeFailure):await runtime.status(c['r2']['other'],run)
    async with c['sessions']() as db:
        assert all(tuple(r)==(1,20000,200) for r in (await db.execute(text('SELECT calls,tokens,cost_fen FROM ai_v2.trial_usage'))).all())


async def test_minimized_payload_excludes_financial_value_and_user_query(private_case):
    c=private_case;message=json.loads(c['wire']['contents'][0]['parts'][0]['text'])
    fact=message['context']['evidence'][0]
    assert 'value' not in fact and fact['value_withheld'] is True
    assert message['context']['user_query']!=c['body'].query
    for key in ('owner_scope_hash','request_hash','source_digest','account_ref'):
        assert key not in canonical(message)


async def test_missing_model_use_stops_before_budget_or_network(private_case):
    c=private_case;c['gate'].grant_ref=None;run=await register(c)
    with pytest.raises(RuntimeFailure):await c['slice'].runtime.process(run)
    assert c['calls']==[]
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.trial_calls'))==0
        assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==0


@pytest.mark.parametrize('mode',['402','timeout','usage_missing','cancel'])
async def test_paid_failure_preserves_hold_and_never_resends(private_case,mode):
    c=private_case;c['state']['mode']=mode;run=await register(c)
    if mode=='cancel':
        task=asyncio.create_task(c['slice'].runtime.process(run))
        try:
            await asyncio.wait_for(c['sent'].wait(),3)
        finally:
            if not task.done():task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    else:assert await c['slice'].runtime.process(run)
    assert len(c['calls'])==2
    with pytest.raises(TrialError):
        await c['slice'].runtime.model.generate_once(owner_id=c['owner'],run_id=run,
            request=restricted_close_request(c['packet'].data['context'],c['packet'].data['templates']),output_limit=2048)
    assert len(c['calls'])==2
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT halted FROM ai_v2.trial_policies'))
        assert await db.scalar(text('SELECT status FROM ai_v2.trial_calls'))=='unknown_hold'
        assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==1
        if mode=='402':assert (await db.scalar(text('SELECT raw_response FROM ai_v2.trial_calls')))['usageMetadata']['totalTokenCount']==1


async def test_target_admin_session_or_wrong_database_witness_denied(private_case):
    c=private_case;run=await register(c)
    bad=TargetTrialBudget(c['original'],c['policy'],c['binding'])
    with pytest.raises(TrialError,match='ROLE_MISMATCH'):
        await bad.reserve(c['owner'],run,c['wire'],2048)
    binding=c['binding'].model_copy(update={'database_witness_sha256':'0'*64})
    policy=c['policy'].model_copy(update={'binding_sha256':digest(binding.model_dump(mode='json'))})
    with pytest.raises(TrialError,match='MISMATCH'):
        await TargetTrialBudget(c['sessions'],policy,binding).reserve(c['owner'],run,c['wire'],2048)
    assert c['calls']==[]


async def test_no_runtime_install_or_counter_refund(private_case):
    c=private_case
    with pytest.raises(TrialError):await c['budget'].install_policy()
    run=await register(c)
    await c['budget'].reserve(c['owner'],run,c['wire'],2048)
    with pytest.raises(Exception):
        async with c['sessions'].begin() as db:
            await db.execute(text("UPDATE ai_v2.trial_usage SET calls=0,tokens=0,cost_fen=0 WHERE bucket='global'"))
    with pytest.raises(Exception):
        async with c['sessions'].begin() as db:await db.execute(text('DELETE FROM ai_v2.target_model_domain'))
    async with c['sessions']() as db:
        assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==1
    with pytest.raises(TrialError):await install_target_policy(c['original'],c['policy'],c['binding'],{**c['approval'],'approved':False})


async def test_single_domain_second_policy_cannot_reset_allowance(private_case):
    c=private_case;policy=c['policy'].model_copy(update={'batch_id':uuid4(),'approval_ref':'synthetic-second'})
    approval={**c['approval'],'approval_ref':policy.approval_ref,'policy_sha256':digest(policy.model_dump(mode='json'))}
    with pytest.raises(TrialError,match='DOMAIN_ALREADY_BOUND'):await install_target_policy(c['original'],policy,c['binding'],approval)
    async with c['sessions']() as db:assert await db.scalar(text('SELECT count(*) FROM ai_v2.trial_policies'))==1


async def test_frozen_request_rejects_new_key_or_body_before_registration(private_case):
    c=private_case;runtime=c['slice'].runtime
    for owner,key,body in ((c['owner'],uuid4(),c['body']),
            (c['r2']['other'],c['key'],c['body']),
            (c['owner'],c['key'],c['body'].model_copy(update={'query':'PE是什么'}))):
        with pytest.raises(RuntimeFailure):await runtime.accept(owner,key,body)
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.turn_requests'))==0
    assert c['calls']==[]


async def test_use_revocation_between_endpoints_stops_generation(private_case):
    c=private_case;c['state']['mode']='revoke_after_count';run=await register(c)
    assert await c['slice'].runtime.process(run)
    assert len(c['calls'])==1 and c['calls'][0].endswith(':countTokens')
    assert (await c['slice'].runtime.status(c['owner'],run))['model_status']=='provider_error'
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT halted FROM ai_v2.trial_policies'))
        assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==1


async def test_bad_model_numbers_never_publish_but_usage_is_preserved(private_case):
    c=private_case;c['state']['mode']='bare_number';run=await register(c)
    assert await c['slice'].runtime.process(run)
    status=await c['slice'].runtime.status(c['owner'],run)
    assert status['model_status']=='provider_error' and '888.88' not in canonical(status)
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT status FROM ai_v2.trial_calls'))=='settled'
        assert await db.scalar(text('SELECT usage IS NOT NULL FROM ai_v2.trial_calls'))


async def test_competing_workers_same_case_dispatch_once(private_case):
    c=private_case;run=await register(c);runtime=c['slice'].runtime
    results=await asyncio.gather(runtime.process(run),runtime.process(run))
    assert sorted(results)==[False,True] and len(c['calls'])==2
    assert (await runtime.status(c['owner'],run))['model_status']=='enabled'


@pytest.mark.parametrize('defect',['expired','billing_unknown','wrong_wire','wrong_snapshot'])
async def test_grant_boundaries_fail_closed(private_case,defect):
    c=private_case;gate=c['gate'];grant=c['grant'];archive=gate.archive
    if defect=='expired':
        grant=grant.model_copy(update={'approved_at':datetime.now(timezone.utc)-timedelta(hours=2),
                                     'expires_at':datetime.now(timezone.utc)-timedelta(hours=1)})
    elif defect=='billing_unknown':
        review=archive.read_signed('bundle',grant.processing_review_ref)
        review['google_paid_standard_confirmed']=False
        grant=grant.model_copy(update={'processing_review_ref':archive.write_signed('bundle',review)})
    elif defect=='wrong_wire':grant=grant.model_copy(update={'wire_sha256':'0'*64})
    else:grant=grant.model_copy(update={'snapshot_id':uuid4()})
    gate.grant_ref=archive.write_signed('bundle',grant.model_dump(mode='json'))
    with pytest.raises(TrialError):
        gate.authorize(owner=c['owner'],snapshot=c['binding'].snapshot_id,
            packet_sha256=c['binding'].source_packet_sha256,parent_review_ref=c['binding'].source_use_review_ref,
            project=c['policy'].project,credential_sha256=c['policy'].credential_sha256,wire=c['wire'])
    assert c['calls']==[]


async def test_operator_check_execute_and_replay_from_private_files(private_case,monkeypatch):
    """Actual CLI core, two databases and restricted logins; HTTP is synthetic."""
    c=private_case;operator=script_module('run_ai_beta_model_case')
    folder=c['r2']['tmp_path']/'r3-operator';folder.mkdir(mode=0o700)
    def save(name,value):
        path=folder/name
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,'w') as stream:stream.write(canonical(value))
        return str(path)
    reader='pxr3_reader_'+uuid4().hex[:10]
    conn=await asyncpg.connect(user='v2_test',database='beta_r2_authority',host='127.0.0.1',
                              port=55431,password='synthetic-ci-only')
    await conn.execute(f"CREATE ROLE {reader} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD 'synthetic-ci-only'")
    await conn.execute(f'''GRANT USAGE ON SCHEMA public TO {reader};
        GRANT SELECT ON alembic_version,beta_source_extension,beta_source_tasks,
        provider_requests,provider_request_outcomes TO {reader}''')
    source_url=c['r2']['authority'].kw['bind'].url.set(username=reader,password='synthetic-ci-only')
    monkeypatch.setenv('SYNTHETIC_R3_READER',source_url.render_as_string(hide_password=False))
    monkeypatch.setenv('SYNTHETIC_R3_TARGET',c['sessions'].kw['bind'].url.render_as_string(hide_password=False))
    monkeypatch.setenv('SYNTHETIC_R3_KEY','synthetic-r3-key')
    monkeypatch.setenv('PANXIAO_R3_HOST_IMAGE_SHA256',c['binding'].image_sha256)
    keyfile=folder/'archive.key';keyfile.write_bytes(c['gate'].archive._key);keyfile.chmod(0o600)
    source_manifest=c['slice'].packets.store.ledger.manifest
    config={'kind':'private_single_model_case.v1','environment':'private_isolation',
        'executor_manifest':save('executor.json',c['executor']),'executor_sha256':c['binding'].executor_sha256,
        'binding':save('binding.json',c['binding'].model_dump(mode='json')),
        'policy':save('policy.json',c['policy'].model_dump(mode='json')),
        'request':save('request.json',c['body'].model_dump(mode='json')),
        'source_manifest':save('source.json',source_manifest.model_dump(mode='json')),
        'source_manifest_sha256':source_manifest.sha256,'source_executor_sha256':'a'*64,
        'source_reader_database_env':'SYNTHETIC_R3_READER','model_database_env':'SYNTHETIC_R3_TARGET',
        'gemini_key_env':'SYNTHETIC_R3_KEY','archive_root':str(c['r2']['tmp_path']/'synthetic-archive'),
        'archive_key_file':str(keyfile)}
    configpath=Path(save('config.json',config))
    original=operator.build_private_model_source_slice
    def synthetic_http(*args,**kwargs):
        return original(*args,**kwargs,transport=c['transport'])
    monkeypatch.setattr(operator,'build_private_model_source_slice',synthetic_http)
    try:
        result=await operator.check_or_run('check',configpath)
        assert result['writes']==0 and c['calls']==[]
        async with c['sessions']() as db:
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.turn_requests'))==0
        execution=await operator.check_or_run('execute',configpath)
        assert execution['model_case_checks_passed'] and len(c['calls'])==2
        replay=await operator.check_or_run('replay',configpath)
        assert replay['answer_id']==execution['answer_id'] and len(c['calls'])==2
    finally:
        await conn.execute(f'DROP OWNED BY {reader}; DROP ROLE {reader}')
        await conn.close()
