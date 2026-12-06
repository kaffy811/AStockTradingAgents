"""Synthetic observed batches verify routing and aggregation, not today's market."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
from uuid import uuid4
import pytest
from app.services.industry_market_brief import project_industry_market,render_industry_market,validate_publication
from app.services.shared_daily import industry_manifest,batch_hash
from app.services.chat_industry_ranking import MARKET_ZONE
from app.agents.chat_request_router import plan_request
from app.agents import chat_orchestrator as chat
from app.agents.chat_tools.tool_result import ToolResult

NOW=datetime(2026,11,16,10,tzinfo=timezone.utc)
def fixture(day=None):
    day=day or NOW.astimezone(MARKET_ZONE).date()
    quotes={
      '000001.SZ':{'open':10.,'high':12.,'low':9.,'close':11.,'pre_close':10.,'change':1.,'pct_chg':10.,'vol':100.,'amount':1000.},
      '600519.SH':{'open':10.,'high':12.,'low':9.,'close':10.5,'pre_close':10.,'change':.5,'pct_chg':5.,'vol':100.,'amount':2000.}}
    coverage=industry_manifest({'801780':{'000001.SZ':'银行样本'},'801120':{'600519.SH':'食品样本'}},quotes,set(),
                               {code:'not_loaded' for code in __import__('app.services.shared_daily',fromlist=['PILOT_INDUSTRIES']).PILOT_INDUSTRIES if code not in {'801780','801120'}})
    batch=SimpleNamespace(id=uuid4(),state='published',trade_date=day,fetched_at=NOW-timedelta(minutes=5),published_at=NOW-timedelta(minutes=4),coverage=coverage,input_hash=batch_hash(day,quotes,coverage))
    return batch,quotes

@pytest.mark.parametrize('question',['今天哪些行业值得关注','哪些行业值得研究','当前行业热度排行','板块涨幅排名','看看各行业强弱'])
def test_market_questions_are_not_news(question):
    plan=plan_request(question)
    assert plan.route.value=='industry_market'
    assert plan.allowed_tools==('get_industry_market_tool',)

@pytest.mark.parametrize('question',['哪些行业有重要新闻','哪些行业受益于AI','半导体行业热门股','对比银行和医药行业涨幅','今天行业热点有什么政策影响'])
def test_news_causality_and_stock_queries_do_not_bypass_their_source_gate(question):
    assert plan_request(question).route.value!='industry_market'


def test_same_batch_full_samples_have_actual_dates_and_no_cross_sector_hot_score():
    batch,quotes=fixture(); result=project_industry_market(batch,quotes,NOW)
    assert [r['name'] for r in result['records']]==['银行','食品饮料']
    assert result['records'][0]['avg_change_pct']==10.
    assert result['records'][0]['amount_cny']==1000000.
    assert result['records'][0]['sample_count']==1
    assert result['fulfillment']=='partial'
    assert validate_publication({'scope':result['scope'],'records':result['records']})['scope']['is_official_industry_index'] is False
    text=render_industry_market(result)
    assert '样本平均涨跌幅' in text and '不是全市场行业指数排名' in text
    assert '已批准' not in text and '2026-11-16' in text
    assert '|---|---:' in text and '|---|---:\n\n' not in text


def test_previous_day_is_useful_but_never_called_today():
    batch,quotes=fixture(NOW.astimezone(MARKET_ZONE).date()-timedelta(days=1))
    result=project_industry_market(batch,quotes,NOW)
    assert result['reason_code']=='INDUSTRY_MARKET_LATEST_ONLY'
    assert '不代表今天' in render_industry_market(result)

@pytest.mark.parametrize('kind',['hash','future','stale','overlap','mixed_level','bad_return','bad_coverage'])
def test_bad_batches_or_affected_groups_cannot_publish(kind):
    batch,quotes=fixture()
    if kind=='hash': batch.input_hash='f'*64
    if kind=='future': batch.published_at=NOW+timedelta(hours=1)
    if kind=='stale': batch.trade_date-=timedelta(days=8)
    if kind=='overlap':
        batch.coverage['801120']=deepcopy(batch.coverage['801780']);batch.coverage['801120']['industry_name']='食品饮料'
    if kind=='mixed_level':
        batch.coverage['801780']['industry_level']=2
    if kind=='bad_return': quotes['000001.SZ']['pct_chg']=999.
    if kind=='bad_coverage': batch.coverage['801780']['eligible_count']=0
    if kind not in {'hash','future','stale'}: batch.input_hash=batch_hash(batch.trade_date,quotes,batch.coverage)
    result=project_industry_market(batch,quotes,NOW)
    if kind in {'mixed_level','bad_return','bad_coverage'}:
        assert all(row['name']!='银行' for row in result['records'])
    else: assert result['records']==[]


async def test_screenshot_dispatch_uses_market_tool_not_news_models_or_company_resolver(monkeypatch):
    batch,quotes=fixture();data=project_industry_market(batch,quotes,NOW)
    tools=AsyncMock(return_value=ToolResult(ok=True,tool_name='get_industry_market_tool',summary='sample batch',data=data))
    monkeypatch.setattr(chat._registry,'call',tools)
    forbidden=AsyncMock(side_effect=AssertionError('wrong downstream route'))
    monkeypatch.setattr(chat.security_entity_resolver,'resolve',forbidden)
    monkeypatch.setattr(chat._skill_registry,'run',forbidden)
    monkeypatch.setattr(chat,'_write_memory_from_result',AsyncMock())
    monkeypatch.setattr('app.llm.factory.get_llm_client',Mock(side_effect=AssertionError('no model')))
    result=await chat.process_message('今天哪些行业值得关注',None,uuid4())
    assert result.metadata['route']=='industry_market' and result.metadata['fulfillment']=='partial'
    assert '食品饮料' in result.answer and '没有已批准的行业' not in result.answer
    tools.assert_awaited_once();forbidden.assert_not_awaited()
    from app.services.chat_evidence import build_evidence_payload
    evidence=build_evidence_payload(result.metadata)
    assert evidence['version']==5 and evidence['kind']=='industry_market'
    assert evidence['source_count']==2


async def test_failed_market_query_does_not_masquerade_as_missing_news(monkeypatch):
    monkeypatch.setattr(chat._registry,'call',AsyncMock(return_value=ToolResult(ok=False,tool_name='get_industry_market_tool',summary='failed')))
    monkeypatch.setattr(chat,'_write_memory_from_result',AsyncMock())
    result=await chat.process_message('今天哪些行业值得关注',None,uuid4())
    assert result.metadata['reason_code']=='INDUSTRY_MARKET_QUERY_FAILED'
    assert result.metadata['fulfillment']=='unavailable'
    assert '价格强弱' in result.answer and '行业新闻来源' not in result.answer

from tests.test_chat_round2_turns import turn_app,turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401

@pytest.mark.parametrize('protocol',['messages','messages/stream'])
async def test_real_batch_query_commit_and_cross_protocol_evidence(turn_env,monkeypatch,protocol):
    from app.models.shared_daily import SharedDailyBatch,SharedDailyQuote
    from app.services import industry_market_brief as service
    sessions,_,owner,outsider,sid=turn_env
    batch,quotes=fixture()
    async with sessions.begin() as db:
        connection=await db.connection()
        for model in (SharedDailyBatch,SharedDailyQuote): await connection.run_sync(model.__table__.create)
        db.add(SharedDailyBatch(id=batch.id,state='published',trade_date=batch.trade_date,coverage=batch.coverage,input_hash=batch.input_hash,
            fetched_at=batch.fetched_at,published_at=batch.published_at))
        await db.flush()
        db.add_all([SharedDailyQuote(batch_id=batch.id,ts_code=code,values=values) for code,values in quotes.items()])
    reader=AsyncMock(wraps=service.read_industry_market);monkeypatch.setattr(service,'read_industry_market',reader)
    model=Mock(side_effect=AssertionError('industry snapshots must not invoke a model'))
    monkeypatch.setattr('app.llm.factory.get_llm_client',model)
    route=f'/api/v1/chat/sessions/{sid}';body={'content':'今天哪些行业值得关注','client_turn_id':str(uuid4())}
    async with turn_app(sessions,owner) as api,turn_app(sessions,outsider) as foreign:
        first=await api.post(f'{route}/{protocol}',json=body)
        assert first.status_code==200
        reply=(await api.post(f'{route}/messages',json=body)).json()
        assert reply['metadata']['response_kind']=='industry_market'
        assert reply['metadata']['route']=='industry_market' and reply['metadata']['fulfillment']=='partial'
        assert reply['metadata']['as_of'] and '食品饮料' in reply['answer']
        assert '没有已批准的行业' not in reply['answer']
        history=(await api.get(route)).json()['messages'][-1]
        assert history['metadata']==reply['metadata']
        path=f"{route}/messages/{reply['assistant_message_id']}/evidence"
        payload=(await api.get(path)).json()['payload']
        assert payload['version']==5 and payload['kind']=='industry_market'
        assert payload['scope']['input_hash']==batch.input_hash
        assert payload['records'][0]['name']=='银行'
        assert payload['source_count']==2
        assert (await foreign.get(path)).status_code==404
    reader.assert_awaited_once();model.assert_not_called()
