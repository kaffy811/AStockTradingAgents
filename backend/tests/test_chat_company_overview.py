from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4
import pytest
from app.agents import chat_orchestrator as chat
from app.services.security_entity_resolver import SecurityEntityResolver
from app.agents.chat_tools.tool_result import ToolResult

@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(chat.settings,'enable_report_qa',False)
    monkeypatch.setattr(chat,'security_entity_resolver',SecurityEntityResolver(sample_rows=[
        {'market':'CN','symbol':'301396','short_name':'宏景科技','exchange':'SZSE'},
        {'market':'CN','symbol':'000001','short_name':'平安银行','exchange':'SZSE'}]))
    import app.agents.chat_request_runtime as runtime
    monkeypatch.setattr(runtime,'security_entity_resolver',chat.security_entity_resolver)
    monkeypatch.setattr(chat,'_write_memory_from_result',AsyncMock())
    forbidden=AsyncMock(side_effect=AssertionError('must not enter generic skill/model/report path'))
    monkeypatch.setattr(chat._skill_registry,'run',forbidden)
    monkeypatch.setattr('app.llm.factory.get_llm_client',Mock(side_effect=AssertionError('no paid model')))
    return forbidden

@pytest.mark.parametrize('question',['最近宏景科技怎么样','最近平安银行怎么样？？'])
async def test_screenshot_questions_never_return_greeting_menu(monkeypatch,offline,question):
    from app.services.conversation_memory_service import MemoryContext
    monkeypatch.setattr('app.services.conversation_memory_service.build_memory_context',AsyncMock(return_value=MemoryContext(resolved_query=question)))
    async def tools(tool_name,db,**kwargs):
        sym=kwargs['symbol'];code=kwargs['ts_code']
        if tool_name=='get_quote_tool':
            return ToolResult(ok=True,tool_name=tool_name,summary='verified quote',data={'market':'CN','symbol':sym,'ts_code':code,'price':'12.34','currency':'CNY','provider':'fixture_quote','change_pct':'+1.00%','as_of':datetime.now(timezone.utc).isoformat()})
        return ToolResult(ok=True,tool_name=tool_name,summary='verified interval',data={'market':'CN','symbol':sym,'ts_code':code,'provider':'fixture_kline','bars_count':20,'period_change_pct':2.5,'as_of':'2026-11-13T07:00:00+00:00','close_interval':{'start_at':'2026-10-19T07:00:00+00:00','end_at':'2026-11-13T07:00:00+00:00','start_close':'100','end_close':'102.50'}})
    calls=AsyncMock(side_effect=tools);monkeypatch.setattr(chat._registry,'call',calls)
    monkeypatch.setattr(chat,'_handle_news',AsyncMock(return_value=chat.OrchestratorResult(answer='已检索消息样本',metadata={'route':'company_news','response_kind':'news','fulfillment':'partial','reason_code':'COMPANY_NEWS_SCOPE_LIMITED','as_of':datetime.now(timezone.utc).isoformat(),'coverage':'company_news_mixed'})))
    result=await chat.process_message(question,None,uuid4(),session_id=uuid4())
    assert result.metadata['route']=='company_overview'
    assert result.metadata['fulfillment']=='partial'
    assert '12.34' in result.answer and '已检索消息样本' in result.answer
    assert '可以帮你完成以下研究任务' not in result.answer
    assert '最近已披露财务指标' not in result.answer
    assert {call.args[0] for call in calls.await_args_list}=={'get_quote_tool','get_kline_summary_tool'}
    offline.assert_not_awaited()

@pytest.mark.parametrize('question',['最近宏景科技怎么样','最近平安银行怎么样？？','它最近怎么样','301396表现如何'])
def test_overview_is_a_contract_not_a_company_name_list(question):
    from app.agents.chat_request_router import plan_request
    plan=plan_request(question)
    assert plan.route.value=='company_overview'
    assert plan.allowed_tools==('get_quote_tool','get_kline_summary_tool','get_latest_news_tool')

async def test_unknown_company_asks_for_identity_without_tools(monkeypatch,offline):
    tools=AsyncMock(side_effect=AssertionError('no unknown-company tools'));monkeypatch.setattr(chat._registry,'call',tools)
    result=await chat.process_message('最近不存在的样本公司怎么样',None,uuid4())
    assert result.metadata['status']=='clarification_required'
    assert '可以帮你完成以下研究任务' not in result.answer
    tools.assert_not_awaited()

async def test_all_sources_missing_is_unavailable_not_partial_or_success(monkeypatch,offline):
    monkeypatch.setattr(chat._registry,'call',AsyncMock(return_value=ToolResult(ok=False,tool_name='read',summary='unavailable')))
    monkeypatch.setattr(chat,'_handle_news',AsyncMock(side_effect=TimeoutError))
    result=await chat.process_message('最近平安银行怎么样',None,uuid4())
    assert result.metadata['fulfillment']=='unavailable'
    assert result.metadata['reason_code']=='COMPANY_OVERVIEW_UNAVAILABLE'
    assert '未取得' in result.answer and '可以帮你完成以下研究任务' not in result.answer

@pytest.mark.parametrize('question',['最近平安银行财报怎么样','分析宏景科技年报','最近平安银行赚钱没'])
async def test_report_quarantine_remains_before_overview(monkeypatch,offline,question):
    tools=AsyncMock(side_effect=AssertionError('report is closed'));monkeypatch.setattr(chat._registry,'call',tools)
    result=await chat.process_message(question,None,uuid4())
    assert result.metadata['reason_code']=='REPORT_QA_DISABLED'
    tools.assert_not_awaited()

async def test_unknown_request_is_not_a_successful_feature_menu(monkeypatch,offline):
    result=await chat._handle_default('未识别的请求',None,uuid4())
    assert result.metadata['status']=='clarification_required'
    assert result.metadata['fulfillment']=='unavailable'
    assert '生成研究报告' not in result.answer

from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401

@pytest.mark.parametrize('protocol',['messages','messages/stream'])
async def test_overview_commit_history_and_news_only_evidence(turn_env,offline,monkeypatch,protocol):
    sessions,_,owner,outsider,sid=turn_env
    async def tools(tool_name,db,**kwargs):
        return ToolResult(ok=tool_name=='get_quote_tool',tool_name=tool_name,summary='sample',data={
            'market':'CN','symbol':kwargs['symbol'],'ts_code':kwargs['ts_code'],'price':'12.34','currency':'CNY','provider':'fixture_quote',
            'as_of':datetime.now(timezone.utc).isoformat()} if tool_name=='get_quote_tool' else None)
    monkeypatch.setattr(chat._registry,'call',AsyncMock(side_effect=tools))
    row={'evidence_id':'sample-news','source_type':'media_report','source':'证券时报','source_url':'https://www.stcn.com/article/sample.html',
         'title':'宏景科技公司消息样本','ts_code':'301396.SZ','market':'CN','published_at':datetime.now(timezone.utc).isoformat(),
         'time_precision':'timestamp','relevance':'company_direct','reported_claims_verified':False}
    monkeypatch.setattr(chat,'_handle_news',AsyncMock(return_value=chat.OrchestratorResult(answer='公司消息样本',metadata={
        'route':'company_news','response_kind':'news','fulfillment':'partial','as_of':datetime.now(timezone.utc).isoformat(),
        'coverage':'company_news_mixed','checked_publication':{'kind':'company_news','scope':{'ts_code':'301396.SZ'},'records':[row],'source_count':1}})))
    url=f'/api/v1/chat/sessions/{sid}';body={'content':'最近宏景科技怎么样','client_turn_id':str(uuid4())}
    async with turn_app(sessions,owner) as api,turn_app(sessions,outsider) as foreign:
        result=await api.post(f'{url}/{protocol}',json=body)
        assert result.status_code==200
        reply=(await api.post(f'{url}/messages',json=body)).json()
        assert reply['metadata']['response_kind']=='company_overview'
        assert reply['metadata']['route']=='company_overview' and reply['metadata']['fulfillment']=='partial'
        assert '12.34' in reply['answer'] and '可以帮你完成以下研究任务' not in reply['answer']
        history=(await api.get(url)).json()['messages'][-1]
        assert history['metadata']==reply['metadata']
        evidence=f"{url}/messages/{reply['assistant_message_id']}/evidence"
        payload=(await api.get(evidence)).json()['payload']
        assert payload['version']==6 and payload['kind']=='market_bundle'
        assert payload['market'][0]['facts'][0]['field']=='price'
        assert payload['related_evidence']['version']==3 and payload['related_evidence']['kind']=='company_news'
        assert payload['related_evidence']['scope']['publication_role']=='news_only'
        assert (await foreign.get(evidence)).status_code==404
