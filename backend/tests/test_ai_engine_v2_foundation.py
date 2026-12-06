"""Offline blocking cases: synthetic data, no model/network/production DB."""
import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI, HTTPException
import httpx
import pandas as pd
from pydantic import ValidationError
import pytest

from tests.ai_v2_fixtures import enrich_context,quote_envelope
from app.ai_engine_v2.api import build_router
from app.ai_engine_v2.claims import EvidenceContext
from app.ai_engine_v2.claim_guard import TEMPLATES
from app.ai_engine_v2.contracts import ChatRequest, EvidenceRequest, CoverageRatio
from app.ai_engine_v2.evidence import PublishedBundle, assemble_evidence
from app.ai_engine_v2.factors import align_bars, compute_factor, positive_pe, large_order_net_cny
from app.ai_engine_v2.model_service import explain
from app.ai_engine_v2.modules import read_modules
from app.ai_engine_v2.renderer import TrustedFacts, render_and_guardrail
from app.ai_engine_v2.router import ConversationState, MasterEntity, MasterIndex, l1_route
from app.ai_engine_v2.screener import Filter, ScreenDSL, execute_screen, simulate_risk
from app.ai_engine_v2.streaming import CommittedEvent, SafeCandidateBuffer, delivered_events

ROOT = Path(__file__).resolve().parents[2] / 'docs' / 'ai-engine-v2'
NOW = datetime(2026, 11, 24, 10, tzinfo=timezone.utc)


def fixture():
    context = enrich_context(json.loads((ROOT/'examples/stock_conflict.context.json').read_text()))
    # Only this isolated fixture may flip its synthetic marker. HTTP runtime
    # never has such an option and is deliberately not mounted in production.
    context['fixture_only'] = False
    answer = json.loads((ROOT/'examples/stock_conflict.output.json').read_text())
    return TrustedFacts(EvidenceContext.model_validate(context), dict(TEMPLATES)), answer


@pytest.mark.parametrize('bare', ['股价888.88元', '涨幅２％', '收益二十元', '胜率99%', '收益Ⅳ倍'])
def test_bare_financial_numbers_never_publish(bare):
    trusted, answer = fixture()
    answer['blocks'][0]['text'] = bare
    rendered = render_and_guardrail(answer, trusted)
    assert rendered.fallback and all(bare not in b['text'] for b in rendered.blocks)


def test_unknown_ref_and_unreviewed_causal_claim_rejected():
    trusted, answer = fixture()
    answer['blocks'][0]['text'] = '{{ref:not_real}}'
    assert render_and_guardrail(answer, trusted).fallback
    trusted, answer = fixture()
    answer['blocks'][0]['text'] = '真实资金证明公司盈利已经改善。'
    assert render_and_guardrail(answer, trusted).fallback


def test_correct_proposal_and_duplicate_json_key():
    trusted, answer = fixture()
    rendered = render_and_guardrail(answer, trusted)
    assert not rendered.fallback and all('{{' not in b['text'] for b in rendered.blocks)
    assert render_and_guardrail(b'{"context_id":"x","context_id":"y"}',trusted).fallback


def test_untrusted_frontend_factor_json_not_admitted():
    with pytest.raises(ValidationError):
        EvidenceRequest(entity_id='CN/SSE/600519', snapshot_id=uuid4(), factors={'close': '888.88'})
    with pytest.raises(ValidationError):
        ChatRequest(conversation_id=uuid4(), expected_context_revision=0,query='报价',
                    page_context={'entity_id':'CN/SSE/600519','factor_json':{'close':'888.88'}})


def master():
    def entity(code,name,aliases):
        return MasterEntity(code,name,'instrument',aliases,NOW-timedelta(days=10),NOW+timedelta(days=10))
    return MasterIndex((entity('CN/SZSE/000001','平安银行',('平安','000001','000001.SZ')),
                        entity('CN/SSE/601318','中国平安',('平安','601318','601318.SH')),
                        entity('CN/SSE/688146','中船特气',('中船','688146')),
                        entity('CN/SSE/600150','中国船舶',('中船','600150'))),version='synthetic-v1')


@pytest.mark.parametrize('query', ['平安怎么样','中船最新消息'])
def test_ambiguous_security_clears_old_context(query):
    state=ConversationState(active_symbol='CN/SZSE/000001',expires_at=NOW+timedelta(minutes=5))
    plan=l1_route(query,master(),state,now=NOW)
    assert plan.decision=='clarification_needed' and len(plan.candidates)==2 and plan.active_symbol is None


@pytest.mark.parametrize('query', ['今天热门板块','20天涨幅排名','给我点实时新闻','PE低就值得买吗？'])
def test_scope_switch_never_inherits_previous_stock(query):
    plan=l1_route(query,master(),ConversationState(active_symbol='CN/SZSE/000001',expires_at=NOW+timedelta(minutes=5)),now=NOW)
    assert plan.active_symbol is None and plan.decision=='execute'
    assert plan.tasks[0].intent!='STOCK_DIAGNOSIS'


def test_exact_name_suffix_conflict_and_cross_company():
    assert l1_route('平安银行怎么样',master(),ConversationState(),now=NOW).active_symbol=='CN/SZSE/000001'
    assert l1_route('000001.SH价格',master(),ConversationState(),now=NOW).decision=='clarification_needed'
    assert l1_route('平安银行和中国平安比较',master(),ConversationState(),now=NOW).active_symbol is None


async def test_quote_and_news_survive_missing_daily_module():
    results=await read_modules({'quote':AsyncMock(return_value={'close':'10'}),
                               'news':AsyncMock(return_value=['verified']),
                               'daily':AsyncMock(side_effect=TimeoutError())})
    assert [x.completeness for x in results]==['complete','complete','unavailable']
    assert results[2].execution_status=='failed' and results[0].data=={'close':'10'}


@pytest.mark.parametrize('failure', ['402','timeout'])
async def test_payment_required_and_timeout_fallback_once(failure):
    trusted,_=fixture()
    class PaymentError(Exception):status_code=402
    model=AsyncMock()
    model.generate_once.side_effect=PaymentError() if failure=='402' else TimeoutError()
    result=await explain(trusted,owner_id=uuid4(),run_id=uuid4(),model=model)
    assert result.answer.fallback and result.model_status=='provider_error'
    model.generate_once.assert_awaited_once()
    assert all('{{' not in b['text'] for b in result.answer.blocks)


async def test_fixture_cannot_leak_to_a_model_call():
    trusted,_=fixture();context=trusted.context.model_copy(update={'fixture_only':True});model=AsyncMock()
    result=await explain(TrustedFacts(context,trusted.templates),owner_id=uuid4(),run_id=uuid4(),model=model)
    assert result.answer.reason_code=='EVIDENCE_REJECTED'
    model.generate_once.assert_not_awaited()


def test_all_fragment_boundaries_release_no_model_tokens():
    trusted,answer=fixture();raw=json.dumps(answer,ensure_ascii=False).encode()
    for split in range(len(raw)+1):
        buffer=SafeCandidateBuffer()
        assert buffer.feed(raw[:split])==() and buffer.feed(raw[split:])==()
        rendered=buffer.finish(trusted)
        assert not rendered.fallback and all('{{ref:' not in b['text'] for b in rendered.blocks)


def bars():
    dates=pd.bdate_range('2026-10-01',periods=22)
    frame=pd.DataFrame({'trade_date':dates,'open':10.,'high':12.,'low':9.,'close':11.,'volume':100.,
                        'available_time':'2026-11-20T08:00:00Z','adjustment_version':'test-action-1','row_status':'complete'})
    return pd.DataFrame({'trade_date':dates}),frame


def test_calendar_alignment_never_compresses_missing_bar():
    calendar,frame=bars();frame=frame.drop(index=[10]);frame.loc[21,'close']=None
    aligned=align_bars(calendar,frame,as_of=pd.Timestamp(NOW),adjustment_version='test-action-1')
    assert len(aligned)==22
    assert compute_factor(aligned,kind='return',sessions=20).value is None
    assert compute_factor(aligned,kind='ma',sessions=20).value is None
    assert not aligned.iloc[-1].valid_row


@pytest.mark.parametrize('bad', ['duplicate','future','adjustment','negative'])
def test_dirty_rows_fail_or_null(bad):
    calendar,frame=bars()
    if bad=='duplicate':frame=pd.concat([frame,frame.iloc[:1]])
    if bad=='future':frame.loc[0,'available_time']='2027-01-01T00:00:00Z'
    if bad=='adjustment':frame.loc[0,'adjustment_version']='wrong'
    if bad=='negative':
        frame.loc[21,'close']=-1
        result=align_bars(calendar,frame,as_of=pd.Timestamp(NOW),adjustment_version='test-action-1')
        assert compute_factor(result,kind='return',sessions=20).value is None
        return
    with pytest.raises(ValueError):align_bars(calendar,frame,as_of=pd.Timestamp(NOW),adjustment_version='test-action-1')


def test_pe_no_fill_exact_coverage_and_distinct_moneyflow():
    assert all(positive_pe(x) is None for x in [None,0,-2,'NaN','Infinity',True])
    assert not CoverageRatio(valid=8996,eligible=10000,scope_label='行业成员').admits(90)
    assert large_order_net_cny(buy_lg=Decimal(3),sell_lg=Decimal(1),buy_elg=Decimal(4),sell_elg=Decimal(1))==50000


async def test_retrieval_uses_identical_filters_and_drops_forged_records():
    trusted,_=fixture();owner=uuid4();snapshot=uuid4();context=trusted.context
    scope_args=[]
    class Repo:
        async def load_published(self,scope):
            return PublishedBundle(snapshot,context.evidence[0].subject_id,context,trusted.templates,True,owner)
    class Retriever:
        async def search(self,scope,*,counter,limit):
            scope_args.append(scope)
            return (context.evidence[0].model_copy(update={'value':'888.88'}),)
    result=await assemble_evidence(EvidenceRequest(entity_id=context.evidence[0].subject_id,snapshot_id=snapshot),
        owner_id=owner,as_of=datetime.fromisoformat(context.as_of.replace('Z','+00:00')),
        capabilities=frozenset(context.enabled_capabilities),repository=Repo(),retriever=Retriever())
    assert scope_args[0]==scope_args[1] and result.support==() and result.counter==()


def test_screen_requires_confirmation_and_missing_pe_is_excluded():
    sid=uuid4();dsl=ScreenDSL(snapshot_id=sid,universe_version='v1',filters=(Filter(factor='pe_ttm',operator='lt',value='15'),))
    rows=[{'entity_id':'loss','pe_ttm':-5},{'entity_id':'missing','pe_ttm':None},{'entity_id':'profit','pe_ttm':10}]
    result=execute_screen(dsl,rows,published_snapshot=sid,universe_version='v1',confirmed=True)
    assert result['matches']==['profit'] and len(result['excluded'])==2
    with pytest.raises(ValueError,match='CONFIRMATION'):execute_screen(dsl,rows,published_snapshot=sid,universe_version='v1',confirmed=False)


def test_risk_budget_not_silently_increased_to_minimum_quantity():
    result=simulate_risk(capital=Decimal(1000),risk_fraction=Decimal('.001'),entry=Decimal(10),
       invalidation=Decimal(9),max_weight=Decimal('.1'),fixed_cost=Decimal(1),per_share_cost=Decimal('.1'),
       min_quantity=100,quantity_step=100,rule_version='synthetic-not-an-exchange-rule')
    assert result['quantity']==0 and not result['executable']


async def test_http_forgery_422_and_resume_never_starts_new_run():
    owner,run,session,key=uuid4(),uuid4(),uuid4(),uuid4();answer_id=str(uuid4())
    class Runtime:
        accept=AsyncMock(return_value=run)
        status=AsyncMock(return_value={'run_id':str(run),'last_seq':2,'answer_id':answer_id,'execution_status':'succeeded','answer_completeness':'answered','model_status':'disabled','result':quote_envelope(run,answer_id)})
        evidence=AsyncMock(return_value={'verified':True})
        async def events(self,owner,run_id,after_seq):
            yield CommittedEvent(str(run_id),1,'status',{'phase':'queued'})
            yield CommittedEvent(str(run_id),2,'done',{'answer_id':answer_id})
    runtime=Runtime()
    async def auth():return owner
    app=FastAPI();app.include_router(build_router(runtime,auth))
    body={'conversation_id':str(session),'expected_context_revision':0,'query':'行业排名','page_context':None}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        forged=await client.post('/api/v2/chat/stream',headers={'Idempotency-Key':str(key)},json={**body,'factors':{'close':999}})
        assert forged.status_code==422
        created=await client.post('/api/v2/chat/turns',headers={'Idempotency-Key':str(key)},json=body)
        assert created.status_code==202
        resumed=await client.get(f'/api/v2/chat/runs/{run}/events',headers={'Last-Event-ID':f'{run}:1'})
        assert resumed.status_code==200 and 'event: done' in resumed.text
        assert 'event: status' not in resumed.text
        assert (await client.get(f'/api/v2/chat/runs/{run}/events',headers={'Last-Event-ID':f'{uuid4()}:1'})).status_code==409
    runtime.accept.assert_awaited_once()


async def test_progress_eof_or_done_without_committed_answer_is_not_completion():
    async def progress():
        yield CommittedEvent('synthetic_run',1,'status',{'phase':'running'})
    assert 'event: done' not in ''.join([event async for event in delivered_events(progress(),after_seq=0)])
    async def invalid_done():
        yield CommittedEvent('synthetic_run',1,'done',{'answer_id':'not_committed'})
    with pytest.raises(ValueError,match='DONE_WITHOUT_COMMITTED_ANSWER'):
        [event async for event in delivered_events(invalid_done(),after_seq=0)]
