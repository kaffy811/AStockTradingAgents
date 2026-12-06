"""Zero-paid-call emergency quarantine; normal news/quotes/PDF remain routable."""
from unittest.mock import AsyncMock
from uuid import uuid4
import httpx
import pytest
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.report_qa_access import ReportResearchGateMiddleware, CODE, is_report_qa_request

@pytest.fixture(autouse=True)
def off(monkeypatch):
    monkeypatch.setattr(settings, 'enable_report_qa', False)
    monkeypatch.setattr(settings, 'full_analysis_beta_enabled', False)

CLOSED = ['/api/v1/stock/600519/report-chat', '/api/v1/stock/600519/report-chat/status',
 '/api/v1/stocks/CN/600519/reports/1/chunk', '/api/v1/stocks/CN/600519/reports/1/embed',
 '/api/v1/stocks/CN/600519/reports/rag/query', '/api/v1/stocks/CN/600519/reports/1/rag/build',
 '/api/v1/stocks/CN/600519/reports/1/parse', '/api/v2/company/CN/600519/reports/1/rag/status',
 '/api/v2/company/CN/600519/reports/1/rag/query', '/api/v2/company/CN/600519/reports/1/prepare',
 '/api/v2/company/CN/600519/reports/1/prepare-step', '/api/v2/company/CN/600519/reports/rag/compare',
 '/api/v2/company/CN/600519/financial-fusion/jobs', '/api/v2/company/CN/600519/reports/1/financial-fusion/run',
 '/api/v2/company/CN/600519/reports/1/ai-verify', '/api/v1/full-analysis-beta',
 '/api/v1/full-reports/jobs', '/api/v1/internal/full-analyses/catalog']

@pytest.mark.parametrize('path', CLOSED)
async def test_disabled_apis_never_reach_application(path):
    downstream = AsyncMock(side_effect=AssertionError('no auth, DB, index, cache, SDK or tools'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(downstream)), base_url='http://test') as c:
        response = await c.post(path, content='not even valid JSON')
    assert response.status_code == 503 and response.json()['error_code'] == CODE
    assert response.headers['cache-control'] == 'no-store'
    downstream.assert_not_awaited()

@pytest.mark.parametrize('path', ['/api/v1/chat/sessions', '/api/v1/stocks/CN/600519/quote',
 '/api/v2/company/CN/600519/reports', '/api/v2/company/CN/600519/reports/1/download',
 '/api/v1/stocks/CN/600519/reports/1/download', '/api/v1/stocks/CN/600519/reports/1/pdf/'+ 'a'*64+'.pdf'])
async def test_non_qa_paths_are_forwarded(path):
    reached=[]
    async def downstream(scope, receive, send):
        reached.append(scope['path']); await JSONResponse({'ok':True})(scope,receive,send)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(downstream)), base_url='http://test') as c:
        assert (await c.get(path)).status_code == 200
    assert reached == [path]

async def test_capabilities_are_authoritative_and_not_cached():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(AsyncMock())), base_url='http://test') as c:
        r=await c.get('/api/v1/research/capabilities')
    assert r.json()['report_qa_enabled'] is False and r.json()['full_report_analysis_enabled'] is False
    assert 'no-store' in r.headers['cache-control']

@pytest.mark.parametrize('question', ['600519 2026年三季报 EPS是多少','分析这份财报','解释最近报告','这份报告营业收入是多少',
 '前三季度经营现金流是多少','云南锗业基本每股收益是多少','宁德时代今年盈利没','compare financial statements', 'report_id=12 EPS','下载财报并告诉我今年盈利没','300666的PDF给我，同时说说今年赚钱没'])
async def test_main_chat_stops_before_dispatch_or_memory(question, monkeypatch):
    from app.agents import chat_orchestrator as orch
    dispatch=AsyncMock(side_effect=AssertionError('no planner, model or tool'))
    monkeypatch.setattr(orch,'_dispatch_message',dispatch)
    result=await orch.process_message(question,None,uuid4())
    assert result.metadata['error_code']==CODE and result.metadata['fulfillment']=='unavailable'
    dispatch.assert_not_awaited()

@pytest.mark.parametrize('question', ['PE是什么？','688146 最新消息','600519 最新行情','600519 2026年三季报 PDF原文在哪','给我300666的财报PDF原文链接'])
def test_non_report_queries_and_original_location_are_not_quarantined(question):
    assert not is_report_qa_request(question)

async def test_internal_entry_stops_before_quota_or_pdf(monkeypatch):
    from app.services import report_generation_budget as budget
    from app.agent.report_chat_copilot_agent import ReportChatCopilotAgent
    from app.services import company_financial_question_service as financial
    from app.services.security_entity_resolver import security_entity_resolver
    forbidden=AsyncMock(side_effect=AssertionError('no provider, PDF, index or quota'))
    monkeypatch.setattr(budget.limits,'check_rate_limit',forbidden)
    monkeypatch.setattr(ReportChatCopilotAgent,'_do_chat',forbidden)
    monkeypatch.setattr(security_entity_resolver,'resolve_one',forbidden)
    _, result=await budget.generate_report_answer(str(uuid4()),market='CN',symbol='600519',question='净利润',db=None)
    assert result['error_code']==CODE
    assert (await ReportChatCopilotAgent().chat('CN','600519','EPS',None))['error_code']==CODE
    assert (await financial.answer_company_financial_question('今年利润',None,uuid4()))['error_code']==CODE
    forbidden.assert_not_awaited()


from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_round2_turns import turn_env, turn_app  # noqa: F401

@pytest.mark.parametrize('protocol', ['messages', 'messages/stream'])
async def test_maintenance_roundtrip_has_one_terminal_contract(turn_env, monkeypatch, protocol):
    from app.agents import chat_orchestrator as orch
    from app.routers import chat
    sessions, _, owner, outsider, sid = turn_env
    forbidden=AsyncMock(side_effect=AssertionError('must stop before dispatch'))
    monkeypatch.setattr(orch,'_dispatch_message',forbidden)
    monkeypatch.setattr(chat,'process_message',orch.process_message)
    route=f'/api/v1/chat/sessions/{sid}';key=str(uuid4())
    async with turn_app(sessions,owner) as api:
        first=await api.post(f'{route}/{protocol}',json={'content':'600519 2026年三季报净利润是多少','client_turn_id':key})
        assert first.status_code==200
        result=(await api.get(f'{route}/turns/{key}')).json()['result']
        assert result['metadata']['error_code']==CODE and result['metadata']['reason_code']==CODE
        assert result['metadata']['fulfillment']=='unavailable' and '已下线' in result['answer']
        assert (await api.get(route)).json()['messages'][-1]['metadata']['reason_code']==CODE
    forbidden.assert_not_awaited()
