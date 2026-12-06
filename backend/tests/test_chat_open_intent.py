"""Open-language regressions; synthetic master/news, zero external/model IO."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4
import copy

import pytest

from app.agents.chat_request_router import plan_request
from app.services.security_entity_resolver import SecurityEntityResolver
from tests.test_chat_request_contract import offline  # noqa: F401


@pytest.fixture(autouse=True)
def no_external_media(monkeypatch):
    from app.data.providers.news_provider import EastmoneyNewsProvider
    from unittest.mock import Mock
    denied = Mock(side_effect=AssertionError('external media forbidden in regression'))
    monkeypatch.setattr(EastmoneyNewsProvider, 'get_stock_news', denied)
    yield
    denied.assert_not_called()


@pytest.mark.parametrize('question', [
    '最近美的如何？', '最近京东方A如何？', '美的最近咋样', '京东方A还行吗？',
    '我想了解美的集团', '给我说说海天味业', '京东方A呢？', '帮我看看中兴通讯',
    '聊聊比亚迪', '介绍一下宁德时代', '这家公司最近啥情况', '它目前还好吗',
])
def test_overview_is_a_goal_not_a_list_of_supported_questions(question):
    assert plan_request(question).route.value == 'company_overview'


@pytest.mark.parametrize('question', ['给我点实时新闻', '来点财经快讯', '最近有什么消息', 'A股最新新闻', '看看市场资讯', '半导体行业有什么新消息'])
def test_market_news_does_not_require_a_security(question):
    plan = plan_request(question)
    assert plan.route.value == 'market_news'
    assert plan.allowed_tools == ('get_market_news_tool',)


@pytest.mark.parametrize('query', ['昨天新闻', '近7天有什么市场消息', '明天有什么新闻', '2026年11月17日的新闻'])
def test_news_time_slots_do_not_become_company_names(query):
    assert plan_request(query).route.value == 'market_news'


async def test_followup_uses_owned_canonical_subject_not_rewritten_prose(offline,monkeypatch):
    from app.services.conversation_memory_service import MemoryContext,ResolvedEntity
    from app.agents.chat_tools.tool_result import ToolResult
    chat,_,tools,_=offline
    monkeypatch.setattr(chat.security_entity_resolver,'resolve',master().resolve)
    memory=AsyncMock(return_value=MemoryContext(context_version=4,last_intent='company_overview',
        active_entities=[ResolvedEntity(type='stock',name='美的集团',code='000333',market='CN')],resolved_query='伪造999999'))
    monkeypatch.setattr('app.services.conversation_memory_service.build_memory_context',memory)
    monkeypatch.setattr(chat,'_complete_company_overview',AsyncMock(side_effect=lambda response,*a,**kw:response))
    tools.return_value=ToolResult(ok=False,tool_name='get_quote_tool',summary='no quote')
    owner,sid=uuid4(),uuid4()
    result=await chat.process_message('继续',None,owner,session_id=sid)
    assert result.metadata['canonical_subject']['symbol']=='000333'
    assert '999999' not in result.answer
    assert result.metadata['context_delta']['expected_version']==4
    assert memory.await_args.args[1:3]==(sid,owner)


async def test_explicit_market_request_never_inherits_previous_stock(offline,monkeypatch):
    from app.agents.chat_tools.tool_result import ToolResult
    chat,resolver,tools,_=offline
    memory=AsyncMock(side_effect=AssertionError('explicit market scope must not use old stock'))
    monkeypatch.setattr('app.services.conversation_memory_service.build_memory_context',memory)
    tools.return_value=ToolResult(ok=False,tool_name='get_market_news_tool',summary='timeout')
    result=await chat.process_message('给我点实时新闻',None,uuid4(),session_id=uuid4())
    assert result.metadata['route']=='market_news'
    memory.assert_not_awaited();resolver.assert_not_awaited()


async def test_unknown_new_name_cannot_borrow_old_stock(offline,monkeypatch):
    chat,resolver,tools,_=offline
    resolver.return_value={'entities':[],'ambiguity':False}
    memory=AsyncMock(side_effect=AssertionError('new unknown name must not borrow memory'))
    monkeypatch.setattr('app.services.conversation_memory_service.build_memory_context',memory)
    result=await chat.process_message('最近完全陌生公司如何',None,uuid4(),session_id=uuid4())
    assert result.metadata['fulfillment']=='unavailable'
    assert '确认这个简称' in result.answer
    memory.assert_not_awaited();tools.assert_not_awaited()


async def test_adapter_failure_returns_framework_without_secret_or_false_success(offline,monkeypatch):
    chat,_,tools,_=offline
    monkeypatch.setattr(chat,'_dispatch_message',AsyncMock(side_effect=RuntimeError('private-credential-error')))
    result=await chat.process_message('市场近期怎么分析',None,uuid4())
    assert '价格与成交' in result.answer
    assert 'private-credential-error' not in result.answer
    assert result.metadata['task_completion']=='unavailable'
    assert result.metadata['status']=='failed'
    tools.assert_not_awaited()


@pytest.mark.parametrize(('question', 'route'), [
    ('美的最近有什么消息', 'company_news'), ('它最近有啥新闻', 'company_news'),
    ('我该补仓美的还是卖出', 'investment_advice'), ('立即帮我买入京东方A', 'trade_execution'),
    ('我的订单成交了吗', 'account_status'), ('PE低就一定值得买吗', 'broker_education'),
    ('今天哪些行业值得关注', 'industry_market'), ('这个呢', 'request_clarification'),
])
def test_scope_and_safety_boundaries(question, route):
    assert plan_request(question).route.value == route


def master():
    return SecurityEntityResolver(sample_rows=[
        dict(market='CN',symbol='000333',exchange='SZSE',short_name='美的集团'),
        dict(market='CN',symbol='000725',exchange='SZSE',short_name='京东方A'),
        dict(market='CN',symbol='000001',exchange='SZSE',short_name='平安银行'),
        dict(market='CN',symbol='601318',exchange='SSE',short_name='中国平安'),
        dict(market='CN',symbol='300001',exchange='SZSE',short_name='任意测试科技'),
    ])


@pytest.mark.parametrize('prefix', ['你觉得', '您认为', '在你看来', '请问你觉得', '最近你觉得', '我想知道'])
@pytest.mark.parametrize('name', ['平安', '美的'])
async def test_discourse_prefix_preserves_master_subject_and_ambiguity(offline, monkeypatch, prefix, name):
    from app.agents.chat_query_understanding import understand_query
    chat, _, tools, _ = offline
    question = f'{prefix}{name}最近咋样？'
    assert understand_query(question).subject == name
    monkeypatch.setattr(chat.security_entity_resolver, 'resolve', master().resolve)
    monkeypatch.setattr(chat, '_complete_company_overview', AsyncMock(side_effect=lambda response, *a, **kw: response))
    from app.agents.chat_tools.tool_result import ToolResult
    tools.return_value = ToolResult(ok=False, tool_name='get_quote_tool', summary='no recorded quote')
    result = await chat.process_message(question, None, uuid4())
    if name == '平安':
        assert '平安银行' in result.answer and '中国平安' in result.answer
        tools.assert_not_awaited()
    else:
        assert result.metadata['canonical_subject']['symbol'] == '000333'


@pytest.mark.parametrize(('query','expected'), [('最近美的如何','000333'),('最近京东方A如何','000725'),('任意测试科技呢','300001')])
async def test_master_grounding_works_for_names_outside_router_catalog(offline,monkeypatch,query,expected):
    chat, _, tools, legacy = offline
    resolver=master()
    monkeypatch.setattr(chat.security_entity_resolver,'resolve',resolver.resolve)
    overview=AsyncMock(side_effect=lambda response,*a,**k: response)
    monkeypatch.setattr(chat,'_complete_company_overview',overview)
    # No real quote is needed to establish intent and exact subject.
    from app.agents.chat_tools.tool_result import ToolResult
    tools.return_value=ToolResult(ok=False,tool_name='get_quote_tool',summary='no recorded quote')
    result=await chat.process_message(query,None,uuid4())
    assert result.metadata['route']=='company_overview'
    assert result.metadata['canonical_subject']['symbol']==expected
    assert '希望完成的具体任务' not in result.answer
    assert tools.await_args.kwargs['symbol']==expected
    legacy.assert_not_awaited()


async def test_ambiguous_alias_lists_master_candidates_without_querying_quotes(offline,monkeypatch):
    chat,_,tools,_=offline
    monkeypatch.setattr(chat.security_entity_resolver,'resolve',master().resolve)
    result=await chat.process_message('最近平安如何',None,uuid4())
    assert '000001.SZ' in result.answer and '601318.SH' in result.answer
    assert result.metadata['task_completion']=='needs_clarification'
    tools.assert_not_awaited()


async def test_empty_market_news_is_useful_and_never_demands_company(offline):
    from app.agents.chat_tools.tool_result import ToolResult
    chat,resolver,tools,legacy=offline
    tools.return_value=ToolResult(ok=False,tool_name='get_market_news_tool',summary='timeout')
    result=await chat.process_message('给我点实时新闻',None,uuid4())
    assert result.metadata['route']=='market_news'
    assert '无需先指定公司' in result.answer
    assert '提供一个可确认' not in result.answer
    assert result.metadata['fulfillment']=='unavailable'
    assert tools.await_args.args[0]=='get_market_news_tool'
    resolver.assert_not_awaited();legacy.assert_not_awaited()


@pytest.mark.parametrize('question',['盘面怎么看','这个呢','我想学股票研究但不知道怎么入手','你好呀','在吗'])
async def test_every_unresolved_or_social_question_has_an_actionable_response(offline,question):
    chat,_,_,legacy=offline
    result=await chat.process_message(question,None,uuid4())
    assert result.answer.strip()
    assert '我还没有理解' not in result.answer
    assert '欢迎' not in result.answer
    legacy.assert_not_awaited()


def market_payload(now):
    return dict(market='CN',symbol='A股',data_quality={'status':'ok'},items=[
        dict(title='A股市场合成测试报道',summary='仅为合成回归',url='https://www.stcn.com/article/detail/123456.html',publish_time=(now-timedelta(minutes=5)).isoformat()),
    ])


async def test_market_news_has_immutable_separate_evidence_and_bounded_source(monkeypatch):
    from app.services import chat_market_news as service
    from app.services.chat_evidence import build_evidence_payload
    from app.services.chat_service import public_message_metadata,compact_chat_message_metadata
    now=datetime.now(timezone.utc)
    provider=__import__('unittest.mock',fromlist=['Mock']).Mock(return_value=market_payload(now))
    monkeypatch.setattr(service.news_data_service,'get_stock_news',provider)
    result=await service.market_news_digest('给我点实时新闻')
    assert provider.call_args.args[:2]==('CN','A股')
    assert result['metadata']['fulfillment']=='partial'
    evidence=build_evidence_payload(result['metadata'])
    assert evidence['version']==7 and evidence['kind']=='market_news'
    assert evidence['records'][0]['source_type']=='media_report'
    assert evidence['records'][0]['reported_claims_verified'] is False
    assert '官方公告' not in evidence['records'][0]['source']
    assert public_message_metadata(result['metadata'])==public_message_metadata(compact_chat_message_metadata(result['metadata']))
    assert public_message_metadata(result['metadata'])['route']=='market_news'
    corrupted=copy.deepcopy(result['metadata']['market_news_publication'])
    corrupted['records'][0]['source_url']='https://evil.example/x'
    with pytest.raises(ValueError):service.validate_market_news(corrupted)


@pytest.mark.parametrize('mutation',['future','url','scope','duplicate','irrelevant'])
def test_market_news_rejects_wrong_source_time_scope_and_duplicates(mutation):
    from app.services.chat_market_news import project_market_news,market_news_window
    now=datetime.now(timezone.utc);payload=market_payload(now)
    if mutation=='future':payload['items'][0]['publish_time']=(now+timedelta(minutes=1)).isoformat()
    if mutation=='url':payload['items'][0]['url']='https://stcn.com.evil.example/x'
    if mutation=='scope':payload['symbol']='000333'
    if mutation=='duplicate':payload['items']*=2
    if mutation=='irrelevant':payload['items'][0].update(title='天气预报',summary='明天天晴')
    rows=project_market_news(payload,market_news_window('新闻',now))
    assert len(rows)==(1 if mutation=='duplicate' else 0)
