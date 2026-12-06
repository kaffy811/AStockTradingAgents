"""R01-R04 adversarial regressions; real commit replay is in PG tests."""
import json
from pathlib import Path
from datetime import datetime,timedelta,timezone

import pytest
from pydantic import ValidationError

from tests.ai_v2_fixtures import enrich_context
from tests.test_ai_engine_v2_foundation import fixture,master
from app.ai_engine_v2.claims import EvidenceContext,Horizon
from app.ai_engine_v2.claim_guard import TEMPLATES
from app.ai_engine_v2.renderer import TrustedFacts,render_and_guardrail
from app.ai_engine_v2.router import ConversationState,l1_route

NOW=datetime(2026,11,24,10,tzinfo=timezone.utc)


@pytest.mark.parametrize('subject',['平安银行','它'])
@pytest.mark.parametrize('suffix,intent,subtype,cap',[
 ('的消息','STOCK_DIAGNOSIS','news','official_events'),
 ('多少钱','STOCK_DIAGNOSIS','quote','quotes'),
 ('风险预算测算','PLAN_SIMULATION','simulate','plan_simulation')])
def test_r01_intent_independent_of_resolved_entity(subject,suffix,intent,subtype,cap):
 state=ConversationState(active_symbol='CN/SZSE/000001',expires_at=NOW+timedelta(minutes=5))
 plan=l1_route(subject+suffix,master(),state,now=NOW)
 assert (plan.tasks[0].intent,plan.tasks[0].subtype)==(intent,subtype)
 assert cap in plan.tasks[0].required_capabilities
 assert plan.tasks[0].targets[0].id=='CN/SZSE/000001'


@pytest.mark.parametrize('basis,token,metric',[
 ('trading_sessions','交易日','return_20d'),('calendar_days','自然日','return_calendar_20d')])
@pytest.mark.parametrize('direction,word',[('asc','跌幅'),('desc','涨幅')])
@pytest.mark.parametrize('top',[3,10])
def test_r02_exact_rank_slots(basis,token,metric,direction,word,top):
 p=l1_route(f'近20{token}{word}排名前{top}名',master(),ConversationState(),now=NOW)
 task=p.tasks[0]
 assert p.decision=='execute'
 assert (task.horizon.basis,task.horizon.count,task.metric_id,task.direction,task.top_k)==(basis,20,metric,direction,top)


def test_r02_explicit_range_and_expired_followup():
 p=l1_route('2026-10-01至2026-11-20跌幅排名前3名',master(),ConversationState(),now=NOW)
 assert (p.tasks[0].horizon.start,p.tasks[0].horizon.end,p.tasks[0].direction)==('2026-10-01','2026-11-20','asc')
 state=ConversationState(last_intent='RANKING_QUERY',horizon_count=20,expires_at=NOW-timedelta(seconds=1))
 p=l1_route('行业呢',master(),state,now=NOW)
 assert p.tasks[0].horizon.count is None
 for text in ['近二十自然日涨幅排名','20自然日涨幅排名前999名','2026-12-31至2026-01-01排名']:
  assert l1_route(text,master(),ConversationState(),now=NOW).decision=='clarification_needed'


@pytest.mark.parametrize('change',[{'basis':'calendar_days','count':None,'start':None,'end':None},
 {'basis':'explicit_range','count':None,'start':'2026-01-02','end':'2026-01-01'},
 {'basis':'explicit_range','count':None,'start':'2026-02-30','end':'2026-03-01'}])
def test_r02_invalid_horizon_rejected(change):
 with pytest.raises(ValueError):Horizon.model_validate(change)


@pytest.mark.parametrize('field', ['trade_date','window_start','window_end','adjustment_anchor','input_available'])
def test_r03_future_evidence_cannot_reach_the_renderer(field):
 trusted,answer=fixture();c=trusted.context.model_dump()
 if field=='trade_date':c['evidence'][0]['time'][field]='2027-01-05'
 elif field=='input_available':c['input_snapshots'][0]['available_at']='2027-01-05T00:00:00Z'
 else:c['evidence'][0]['methodology'][field]='2027-01-05'
 try:context=EvidenceContext.model_validate(c)
 except ValueError:return
 result=render_and_guardrail(answer,TrustedFacts(context,trusted.templates))
 assert result.fallback and result.reason_code=='EVIDENCE_REJECTED'
 assert all('21.40' not in b['text'] for b in result.blocks)


def test_r03_reversed_invalid_mismatched_windows_and_historical_positive():
 path=Path(__file__).resolve().parents[2]/'docs/ai-engine-v2/examples'
 raw=enrich_context(json.loads((path/'industry_followup.context.json').read_text()));raw['fixture_only']=False
 answer=json.loads((path/'industry_followup.output.json').read_text())
 assert not render_and_guardrail(answer,TrustedFacts(EvidenceContext.model_validate(raw),dict(TEMPLATES))).fallback
 for bad_start,bad_end in [('2026-11-24','2026-10-27'),('2026-02-30','2026-11-24'),('2026-10-28','2026-11-24')]:
  c=json.loads(json.dumps(raw));f=next(e for e in c['evidence'] if e['evidence_id']=='return_a');f['methodology'].update(window_start=bad_start,window_end=bad_end)
  try:context=EvidenceContext.model_validate(c)
  except ValueError:continue
  assert render_and_guardrail(answer,TrustedFacts(context,dict(TEMPLATES))).fallback


def test_r03_future_scheduled_official_event_is_distinct_from_market_observation():
 from app.ai_engine_v2.point_in_time import validate_fact_time
 trusted,_=fixture();f=trusted.context.evidence[0].model_dump()
 f.update(kind='official_event',unit='text',value=None,format_id='plain_text',text_value='已公告的未来会议',planned_event_date='2027-01-05')
 event=type(trusted.context.evidence[0]).model_validate(f)
 validate_fact_time(event,NOW,input_times={'fixture_raw_snapshot':'2026-11-24T08:00:00Z'})


@pytest.mark.parametrize('field',['trade_date','window_end'])
async def test_r03_admission_rejects_future_dates_before_retrieval(field):
 from unittest.mock import AsyncMock
 from uuid import uuid4
 from app.ai_engine_v2.evidence import assemble_evidence,PublishedBundle
 from app.ai_engine_v2.contracts import EvidenceRequest
 trusted,_=fixture();c=trusted.context.model_dump()
 target=c['evidence'][0]
 if field=='trade_date':target['time'][field]='2027-01-05'
 else:target['methodology'][field]='2027-01-05'
 context=EvidenceContext.model_validate(c);owner,snapshot=uuid4(),uuid4()
 repository=AsyncMock();repository.load_published.return_value=PublishedBundle(snapshot,target['subject_id'],context,trusted.templates,True,owner)
 retriever=AsyncMock()
 with pytest.raises(ValueError,match='EVIDENCE_SCOPE_OR_TIME_INVALID'):
  await assemble_evidence(EvidenceRequest(entity_id=target['subject_id'],snapshot_id=snapshot),owner_id=owner,
    as_of=datetime.fromisoformat(context.as_of.replace('Z','+00:00')),capabilities=frozenset(context.enabled_capabilities),repository=repository,retriever=retriever)
 retriever.search.assert_not_awaited()


def test_r03_calendar_and_trading_windows_cannot_borrow_each_others_return():
 root=Path(__file__).resolve().parents[2]/'docs/ai-engine-v2/examples'
 raw=enrich_context(json.loads((root/'industry_followup.context.json').read_text()));raw['fixture_only']=False
 raw['plan']['tasks'][0]['metric_id']='return_calendar_20d';raw['plan']['tasks'][0]['horizon']['basis']='calendar_days'
 answer=json.loads((root/'industry_followup.output.json').read_text())
 assert render_and_guardrail(answer,TrustedFacts(EvidenceContext.model_validate(raw),dict(TEMPLATES))).fallback


async def test_r04_event_from_another_run_never_reaches_the_subscriber():
 from uuid import uuid4
 from app.ai_engine_v2.streaming import CommittedEvent,delivered_events
 expected,other=str(uuid4()),str(uuid4())
 async def wrong_run():yield CommittedEvent(other,1,'status',{'phase':'running'})
 with pytest.raises(ValueError,match='EVENT_RUN_MISMATCH'):
  [event async for event in delivered_events(wrong_run(),after_seq=0,expected_run_id=expected)]
