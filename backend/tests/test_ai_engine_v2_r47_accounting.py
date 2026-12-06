"""R47-01: actual restricted PostgreSQL login; synthetic source/HTTP only."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ai_engine_v2.trial_budget import TrialError, canonical
from app.ai_engine_v2.api import RuntimeFailure
from tests.test_ai_engine_v2_private_model import private_case, r2, database, register
from tests.test_ai_engine_v2_gemini_trial import response_body


@asynccontextmanager
async def corrupted(c: dict, table: str, changes: dict) -> AsyncIterator[None]:
    """Test installer bypass ONLY; restore bytes before leaving the test.

    No runtime permission is expanded. Triggers are enabled again before replay
    so the read layer must independently detect already-corrupted storage.
    """
    assert table in {'model_call_reservations','trial_calls'}
    sqltable='ai_v2.'+table
    async with c['original']() as db:
        original=dict((await db.execute(text('SELECT * FROM '+sqltable))).mappings().one())
    async def update(values: dict) -> None:
        assert set(values) <= {'actual_tokens','status','usage','request_hash'}
        clauses=[];parameters={}
        for key,value in values.items():
            clauses.append(key+'=CAST(:'+key+' AS jsonb)' if key=='usage' else key+'=:'+key)
            parameters[key]=canonical(value) if key=='usage' and value is not None else value
        async with c['original'].begin() as db:
            await db.execute(text('ALTER TABLE '+sqltable+' DISABLE TRIGGER USER'))
            await db.execute(text('UPDATE '+sqltable+' SET '+','.join(clauses)),parameters)
            await db.execute(text('ALTER TABLE '+sqltable+' ENABLE TRIGGER USER'))
    try:
        await update(changes)
        yield
    finally:
        await update({key:original[key] for key in changes})


async def assert_three_outputs_rejected(c: dict, run) -> None:
    emitted=[]
    with pytest.raises(RuntimeFailure) as failure:
        async for event in c['slice'].runtime.events(c['owner'],run,0):
            emitted.append(event)
    assert getattr(failure.value,'code',None)=='TRIAL_ACCOUNTING_INTEGRITY_FAILURE'
    assert emitted==[]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=c['slice'].app),
            base_url='http://private-r47.invalid',headers={'Authorization':'Bearer synthetic-owner'}) as client:
        for suffix in ('','/evidence','/events'):
            response=await client.get('/api/v2/chat/runs/'+str(run)+suffix)
            assert response.status_code==503
            assert response.json()['detail']['error_code']=='TRIAL_ACCOUNTING_INTEGRITY_FAILURE'
            assert 'answer_committed' not in response.text
    assert len(c['calls'])==2


@pytest.mark.parametrize('value',[0,None,121])
async def test_restricted_role_cannot_rewrite_settled_actual_tokens(private_case,value):
    c=private_case;run=await register(c);assert await c['slice'].runtime.process(run)
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==120
    with pytest.raises(DBAPIError,match='TARGET_MODEL_LINK_TERMINAL'):
        async with c['sessions'].begin() as db:
            await db.execute(text('UPDATE ai_v2.model_call_reservations SET actual_tokens=:value'),{'value':value})
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==120
    assert (await c['slice'].runtime.status(c['owner'],run))['model_status']=='enabled'
    assert await register(c)==run and not await c['slice'].runtime.process(run)
    assert len(c['calls'])==2


@pytest.mark.parametrize('value',[0,None,121])
async def test_injected_settled_usage_mismatch_rejected_by_all_outputs(private_case,value):
    c=private_case;run=await register(c);assert await c['slice'].runtime.process(run)
    async with corrupted(c,'model_call_reservations',{'actual_tokens':value}):
        await assert_three_outputs_rejected(c,run)
    assert (await c['slice'].runtime.status(c['owner'],run))['model_status']=='enabled'


@pytest.mark.parametrize('defect',['missing','provider_total','price'])
async def test_settled_accounting_must_match_provider_receipt(private_case,defect):
    c=private_case;run=await register(c);assert await c['slice'].runtime.process(run)
    async with c['sessions']() as db:
        usage=json.loads(json.dumps(await db.scalar(text('SELECT usage FROM ai_v2.trial_calls'))))
    if defect=='missing':usage=None
    elif defect=='provider_total':usage['provider_usage']['totalTokenCount']=0
    else:usage['accounting_ceiling_fen']=0
    async with corrupted(c,'trial_calls',{'usage':usage}):
        await assert_three_outputs_rejected(c,run)
    assert (await c['slice'].runtime.status(c['owner'],run))['model_status']=='enabled'


@pytest.mark.parametrize('mode',['valid','402'])
async def test_terminal_state_is_frozen_and_unknown_remains_null(private_case,mode):
    c=private_case;c['state']['mode']=mode;run=await register(c)
    assert await c['slice'].runtime.process(run)
    for state in ('reserved','dispatched','settled','unknown_hold'):
        with pytest.raises(DBAPIError,match='TARGET_MODEL_LINK_TERMINAL'):
            async with c['sessions'].begin() as db:
                await db.execute(text('UPDATE ai_v2.model_call_reservations SET status=:state'),{'state':state})
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==(120 if mode=='valid' else None)
    if mode=='402':
        async with corrupted(c,'model_call_reservations',{'actual_tokens':0}):
            await assert_three_outputs_rejected(c,run)
    # A policy stop affects dispatch, never historical read availability.
    async with c['sessions'].begin() as db:
        await db.execute(text("UPDATE ai_v2.trial_policies SET halted=true,halt_reason='R47_REGRESSION_STOP'"))
    status=await c['slice'].runtime.status(c['owner'],run)
    assert status['model_status']==('enabled' if mode=='valid' else 'provider_error')
    assert await c['slice'].runtime.evidence(c['owner'],run)
    events=[e async for e in c['slice'].runtime.events(c['owner'],run,0)]
    assert any(e.event=='answer_committed' for e in events)
    assert len(c['calls'])==2


async def test_only_normal_transition_and_positive_receipt_link_can_settle(private_case):
    c=private_case;run=await register(c);budget=c['budget']
    reservation=await budget.reserve(c['owner'],run,c['wire'],2048)
    for statement in ("SET actual_tokens=0", "SET status='settled',actual_tokens=120", "SET status='dispatched'"):
        with pytest.raises(DBAPIError):
            async with c['sessions'].begin() as db:
                await db.execute(text('UPDATE ai_v2.model_call_reservations '+statement))
    await budget.advance(reservation['call_id'],'counting')
    await budget.advance(reservation['call_id'],'dispatched',counted_input=120)
    await budget.settle(reservation['call_id'],response_body())
    async with c['sessions']() as db:
        assert await db.scalar(text('SELECT actual_tokens FROM ai_v2.model_call_reservations'))==120
    assert c['calls']==[]


async def test_missing_link_rolls_back_settlement_instead_of_silent_success(private_case):
    c=private_case;run=await register(c);budget=c['budget']
    reservation=await budget.reserve(c['owner'],run,c['wire'],2048)
    await budget.advance(reservation['call_id'],'counting')
    await budget.advance(reservation['call_id'],'dispatched',counted_input=120)
    async with c['original'].begin() as db:
        await db.execute(text('ALTER TABLE ai_v2.model_call_reservations DISABLE TRIGGER USER'))
        await db.execute(text('DELETE FROM ai_v2.model_call_reservations'))
        await db.execute(text('ALTER TABLE ai_v2.model_call_reservations ENABLE TRIGGER USER'))
    with pytest.raises(TrialError,match='TRIAL_USAGE_LINK_SETTLEMENT_REJECTED'):
        await budget.settle(reservation['call_id'],response_body())
    async with c['sessions']() as db:
        row=(await db.execute(text('SELECT status,raw_response,usage FROM ai_v2.trial_calls'))).one()
        assert tuple(row)==('dispatched',None,None)
        assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==1
    assert c['calls']==[]


async def test_uninstalled_or_disabled_link_guard_stops_before_reserve(private_case):
    c=private_case;run=await register(c)
    async with c['original'].begin() as db:
        await db.execute(text('ALTER TABLE ai_v2.model_call_reservations DISABLE TRIGGER target_model_link_fence'))
    try:
        with pytest.raises(TrialError,match='TARGET_USAGE_LINK_PROTECTION_REQUIRED'):
            await c['budget'].reserve(c['owner'],run,c['wire'],2048)
        async with c['sessions']() as db:
            assert await db.scalar(text("SELECT calls FROM ai_v2.trial_usage WHERE bucket='global'"))==0
        assert c['calls']==[]
    finally:
        async with c['original'].begin() as db:
            await db.execute(text('ALTER TABLE ai_v2.model_call_reservations ENABLE TRIGGER target_model_link_fence'))
