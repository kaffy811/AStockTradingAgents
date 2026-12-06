"""Actual PG budgeting, synthetic HTTP only. Never loads runtime credentials."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.gemini_trial import GeminiTrialCall
from app.ai_engine_v2.trial_budget import TrialBudget, TrialError, TrialPolicy
from app.ai_engine_v2.turn_store import PostgresAdmissionStore
from tests.test_ai_engine_v2_postgres import database


@pytest_asyncio.fixture
async def trial(database):
    sessions, owner, other, conversation = database
    ddl = Path(__file__).resolve().parents[2]/'docs/implementation/ai-engine-v2/sql/003_isolated_model_trials.sql'
    # asyncpg handles the reviewable multi-statement DDL only in this empty test schema.
    import asyncpg
    import os
    ci = os.environ.get('TRADING_V2_CI_DATABASE')=='v2_test' and os.environ.get('CI')=='true'
    conn = await asyncpg.connect(user='v2_test',database='v2_test',host='127.0.0.1' if ci else os.environ['TRADING_V2_PG_SOCKET'],
                                port=55431 if ci else 54731,**({'password':'synthetic-ci-only'} if ci else {}))
    try:await conn.execute(ddl.read_text())
    finally:await conn.close()
    now = datetime.now(timezone.utc)
    policy = TrialPolicy(batch_id=uuid4(),owner_id=owner,project='synthetic-project',approval_ref='synthetic-test',
                         approved_at=now-timedelta(minutes=1),expires_at=now+timedelta(hours=1),
                         max_calls=5,max_reserved_tokens=100000,max_reserved_fen=1000)
    budget = TrialBudget(sessions,policy);await budget.install_policy()
    async def run():
        async with sessions() as db:
            revision = await db.scalar(text('SELECT COALESCE(max(revision),0) FROM ai_v2.conversation_state WHERE conversation_id=:id'), {'id':conversation})
        return await PostgresAdmissionStore(sessions).accept(owner,uuid4(),ChatRequest(conversation_id=conversation,expected_context_revision=revision,query='PE是什么'))
    return budget,run,sessions,owner,other


REQUEST = b'{"context":{},"templates":{}}'


def response_body(*, total=120, proposal='{}', model='gemini-3.8-flash', finish='STOP'):
    return {'modelVersion':model,'responseId':'synthetic-response',
            'usageMetadata':{'promptTokenCount':100,'candidatesTokenCount':total-100,'totalTokenCount':total},
            'candidates':[{'finishReason':finish,'content':{'parts':[{'text':proposal}]}}]}


def mocked(handler):
    async def request(req):
        assert req.url.host=='generativelanguage.googleapis.com'
        assert req.headers['x-goog-api-key']=='synthetic-not-a-key'
        return await handler(req)
    return httpx.MockTransport(request)


async def test_one_dispatch_settle_and_exact_replay_without_network(trial):
    budget,new_run,sessions,owner,_=trial;run=await new_run();calls=[]
    async def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,json={'totalTokens':100} if 'countTokens' in req.url.path else response_body())
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler))
    kwargs=dict(owner_id=owner,run_id=run,request=REQUEST,output_limit=2048)
    assert await adapter.generate_once(**kwargs)==b'{}'
    assert await adapter.generate_once(**kwargs)==b'{}'
    with pytest.raises(TrialError,match='INPUT_CHANGED'):
        await adapter.generate_once(**{**kwargs,'request':b'{"context":{"changed":true},"templates":{}}'})
    assert len(calls)==2
    async with sessions() as db:
        counts=(await db.execute(text('SELECT calls,tokens,cost_fen FROM ai_v2.trial_usage'))).all()
        assert len(counts)==3 and all(tuple(row)==(1,20000,200) for row in counts)
        assert await db.scalar(text('SELECT status FROM ai_v2.model_call_reservations'))=='settled'
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==120
    assert sessions.kw['bind'].pool.checkedout()==0


async def test_atomic_all_bucket_cap_and_no_sixth_send(trial):
    budget,new_run,sessions,owner,_=trial;calls=[]
    async def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,json={'totalTokens':100} if 'countTokens' in req.url.path else response_body())
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler))
    for _ in range(5):
        await adapter.generate_once(owner_id=owner,run_id=await new_run(),request=REQUEST,output_limit=2048)
    with pytest.raises(TrialError,match='TRIAL_BUDGET_EXCEEDED'):
        await adapter.generate_once(owner_id=owner,run_id=await new_run(),request=REQUEST,output_limit=2048)
    assert len(calls)==10
    async with sessions() as db:
        assert all(tuple(r)==(5,100000,1000) for r in (await db.execute(text('SELECT calls,tokens,cost_fen FROM ai_v2.trial_usage'))).all())


@pytest.mark.parametrize('fault',['timeout','usage_missing','402','wrong_model','count_invalid','count_http','usage_overrun'])
async def test_unknown_or_rejected_call_halts_batch_and_never_retries(trial,fault):
    budget,new_run,sessions,owner,_=trial;run=await new_run();calls=[]
    async def handler(req):
        calls.append(req.url.path)
        if 'countTokens' in req.url.path:
            return httpx.Response(503 if fault=='count_http' else 200,json={'totalTokens':None if fault=='count_invalid' else 100})
        if fault=='timeout':raise httpx.ReadTimeout('synthetic timeout')
        if fault=='402':return httpx.Response(402,json={'error':'not retained'})
        raw=response_body(model='wrong-model' if fault=='wrong_model' else 'gemini-3.8-flash',total=21000 if fault=='usage_overrun' else 120)
        if fault=='usage_missing':raw.pop('usageMetadata')
        return httpx.Response(200,json=raw)
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler))
    with pytest.raises(TrialError):await adapter.generate_once(owner_id=owner,run_id=run,request=REQUEST,output_limit=2048)
    count=len(calls)
    # A new adapter/process view sees the same stopped policy and pending count.
    other_adapter=GeminiTrialCall(TrialBudget(sessions,budget.policy),api_key='synthetic-not-a-key',transport=mocked(handler))
    with pytest.raises(TrialError):await other_adapter.generate_once(owner_id=owner,run_id=run,request=REQUEST,output_limit=2048)
    with pytest.raises(TrialError):await other_adapter.generate_once(owner_id=owner,run_id=await new_run(),request=REQUEST,output_limit=2048)
    assert len(calls)==count
    async with sessions() as db:
        assert await db.scalar(text('SELECT halted FROM ai_v2.trial_policies')) is True
        assert await db.scalar(text('SELECT calls FROM ai_v2.trial_usage WHERE bucket=\'batch\''))==1
        assert await db.scalar(text('SELECT status FROM ai_v2.model_call_reservations'))=='unknown_hold'


async def test_simultaneous_duplicate_only_one_network_execution(trial):
    budget,new_run,sessions,owner,_=trial;run=await new_run();sent=asyncio.Event();release=asyncio.Event();calls=[]
    async def handler(req):
        calls.append(req.url.path)
        if 'countTokens' in req.url.path:return httpx.Response(200,json={'totalTokens':100})
        sent.set();await release.wait();return httpx.Response(200,json=response_body())
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler));kw=dict(owner_id=owner,run_id=run,request=REQUEST,output_limit=2048)
    task=asyncio.create_task(adapter.generate_once(**kw));await sent.wait()
    with pytest.raises(TrialError,match='NO_RESEND'):await adapter.generate_once(**kw)
    release.set();assert await task==b'{}';assert len(calls)==2


async def test_cancel_preserves_count_and_halts(trial):
    budget,new_run,sessions,owner,_=trial;sent=asyncio.Event()
    async def handler(req):
        if 'countTokens' in req.url.path:return httpx.Response(200,json={'totalTokens':100})
        sent.set();await asyncio.Event().wait()
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler))
    task=asyncio.create_task(adapter.generate_once(owner_id=owner,run_id=await new_run(),request=REQUEST,output_limit=2048))
    await sent.wait();task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    async with sessions() as db:
        assert await db.scalar(text('SELECT status FROM ai_v2.trial_calls'))=='unknown_hold'
        assert await db.scalar(text('SELECT halted FROM ai_v2.trial_policies')) is True
    assert sessions.kw['bind'].pool.checkedout()==0


async def test_domain_parse_failure_does_not_erase_usage_or_resend(trial):
    budget,new_run,sessions,owner,_=trial;calls=[]
    async def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,json={'totalTokens':100} if 'countTokens' in req.url.path else response_body(proposal='not-json'))
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler));run=await new_run()
    kw=dict(owner_id=owner,run_id=run,request=REQUEST,output_limit=2048)
    assert await adapter.generate_once(**kw)==b'not-json'
    assert await adapter.generate_once(**kw)==b'not-json';assert len(calls)==2
    async with sessions() as db:
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==120


async def test_owner_payload_policy_and_size_rejections_send_nothing(trial):
    budget,new_run,sessions,owner,other=trial;run=await new_run()
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=httpx.MockTransport(lambda _:pytest.fail('must not send')))
    with pytest.raises(TrialError,match='OWNER'):await adapter.generate_once(owner_id=other,run_id=run,request=REQUEST,output_limit=2048)
    huge=json.dumps({'context':{'text':'x'*20000},'templates':{}}).encode()
    with pytest.raises(TrialError,match='BYTES'):await adapter.generate_once(owner_id=owner,run_id=run,request=huge,output_limit=2048)
    async with sessions() as db:assert await db.scalar(text('SELECT count(*) FROM ai_v2.trial_calls'))==0


def exact_proposal(wire):
    message=json.loads(wire['contents'][0]['parts'][0]['text']);context=message['context']
    blocks=[]
    for i,p in enumerate(context['claim_contracts']):
        template=p['allowed_template_ids'][0]
        blocks.append({'block_id':'selected_'+str(i),'contract_id':p['contract_id'],'task_id':p['task_id'],
            'subject_id':p['subject_id'],'kind':p['kind'],'predicate':p['predicate'],'template_id':template,
            'text':message['templates'][template],'evidence_refs':p['required_evidence_refs'],
            'conflict_id':p['conflict_id'],'required_capabilities':p['required_capabilities']})
    return json.dumps({'schema_version':'assistant_answer.v2','context_id':context['context_id'],
                       'blocks':blocks,'missing_reason_codes':context['missing_reason_codes'],'action_ids':[]},ensure_ascii=False)


@pytest.mark.parametrize('mode',['valid','402','invalid_proposal'])
async def test_trial_application_commit_stream_replay_and_model_state(trial,mode):
    from fastapi import FastAPI
    from app.ai_engine_v2.api import build_router
    from app.ai_engine_v2.trial_runtime import TrialExplanationRuntime
    from tests.ai_v2_fixtures import quote_master,insert_quote_packet
    budget,_,sessions,owner,_=trial;calls=[];snapshot=uuid4();await insert_quote_packet(sessions,snapshot)
    async def handler(req):
        calls.append(req.url.path)
        if 'countTokens' in req.url.path:return httpx.Response(200,json={'totalTokens':100})
        if mode=='402':return httpx.Response(402,json={'error':'synthetic billing rejection'})
        return httpx.Response(200,json=response_body(proposal='{"invalid":"123.45"}' if mode=='invalid_proposal' else exact_proposal(json.loads(req.content))))
    model=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=mocked(handler))
    service=TrialExplanationRuntime(sessions,quote_master(),model=model,allow_fixtures=True)
    async def auth():return owner
    app=FastAPI();app.include_router(build_router(service,auth));key=uuid4()
    body=ChatRequest(conversation_id=await _conversation(sessions),expected_context_revision=0,
                     query='300166当前价',page_context={'entity_id':'CN/SZSE/300166','snapshot_id':snapshot,'explicitly_attached':True})
    from uuid import UUID
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://isolated.test') as client:
        registered=await client.post('/api/v2/chat/turns',json=body.model_dump(mode='json'),headers={'Idempotency-Key':str(key)})
        assert registered.status_code==202
        run=UUID(registered.json()['run_id']);assert await service.process(run)
        state=(await client.get(f'/api/v2/chat/runs/{run}')).json()
        assert state['model_status']==('enabled' if mode=='valid' else 'provider_error')
        assert state['result']['model_state']==state['model_status']
        assert '123.45' not in state['result']['blocks'][0]['text']
        streamed=await client.post('/api/v2/chat/stream',json=body.model_dump(mode='json'),headers={'Idempotency-Key':str(key)})
        assert streamed.status_code==200 and streamed.text.count('event: answer_committed')==1
        assert (await client.get(f'/api/v2/chat/runs/{run}/evidence')).json()['input_kind']=='synthetic_source'
        assert (await client.get(f'/api/v2/chat/runs/{run}')).json()==state
        if mode=='valid':
            # Match every rehash/outbox value; model-derived metadata must still
            # come from the source and receipt, not a modified saved envelope.
            from app.ai_engine_v2.postgres_runtime import canonical,digest
            payload=json.loads(canonical(state['result']));payload['model_state']='disabled'
            async with sessions.begin() as db:
                await db.execute(text('ALTER TABLE ai_v2.answer_commits DISABLE TRIGGER answer_no_rewrite'))
                await db.execute(text('UPDATE ai_v2.answer_commits SET payload=CAST(:p AS jsonb),payload_sha256=:h WHERE run_id=:id'),
                                 {'id':run,'p':canonical(payload),'h':digest(payload)})
                await db.execute(text("UPDATE ai_v2.outbox SET payload=CAST(:p AS jsonb) WHERE run_id=:id AND event_type='answer_committed'"),{'id':run,'p':canonical(payload)})
            for suffix in ('','/evidence','/events'):
                refused=await client.get(f'/api/v2/chat/runs/{run}'+suffix)
                assert refused.status_code==503
    assert len(calls)==2 and sessions.kw['bind'].pool.checkedout()==0


async def _conversation(sessions):
    async with sessions() as db:
        return await db.scalar(text('SELECT id FROM public.chat_sessions LIMIT 1'))


async def test_missing_global_bucket_rolls_back_account_and_batch_reservations(trial):
    budget,new_run,sessions,owner,_=trial;run=await new_run()
    async with sessions.begin() as db:await db.execute(text("DELETE FROM ai_v2.trial_usage WHERE bucket='global'"))
    wire=GeminiTrialCall.wire_request(REQUEST,2048)
    with pytest.raises(TrialError,match='BUDGET_EXCEEDED'):await budget.reserve(owner,run,wire,2048)
    async with sessions() as db:
        assert all(tuple(r)==(0,0,0) for r in (await db.execute(text('SELECT calls,tokens,cost_fen FROM ai_v2.trial_usage'))).all())
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.trial_calls'))==0


@pytest.mark.parametrize('query,clarify',[('PE是什么，再看东方国信今天行情',True),('300166当前价以及走势',False)])
async def test_trial_whole_question_gate_never_spends_on_unfulfilled_mixed_tasks(trial,query,clarify):
    from app.ai_engine_v2.trial_runtime import TrialExplanationRuntime
    from app.ai_engine_v2.api import RuntimeFailure
    from tests.ai_v2_fixtures import quote_master,insert_quote_packet
    budget,_,sessions,owner,_=trial;snapshot=uuid4();await insert_quote_packet(sessions,snapshot)
    adapter=GeminiTrialCall(budget,api_key='synthetic-not-a-key',transport=httpx.MockTransport(lambda _:pytest.fail('must not send')))
    service=TrialExplanationRuntime(sessions,quote_master(),model=adapter,allow_fixtures=True)
    body=ChatRequest(conversation_id=await _conversation(sessions),expected_context_revision=0,query=query,
                     page_context={'entity_id':'CN/SZSE/300166','snapshot_id':snapshot,'explicitly_attached':True})
    run=await service.accept(owner,uuid4(),body)
    if clarify:
        assert await service.process(run)
        assert (await service.status(owner,run))['answer_completeness']=='needs_clarification'
    else:
        with pytest.raises(RuntimeFailure,match='TRIAL_WHOLE_QUOTE_REQUEST_REQUIRED'):await service.process(run)
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.trial_calls'))==0
