"""Disabled generation is a terminal capability result, never a paid retry."""
from unittest.mock import AsyncMock
import httpx
import pytest
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.analysis_access import analysis_availability
from app.core.report_qa_access import ReportResearchGateMiddleware

@pytest.fixture(autouse=True)
def closed(monkeypatch):
    monkeypatch.setattr(settings, 'ai_enabled', False)
    monkeypatch.setattr(settings, 'stock_analysis_enabled', False)
    monkeypatch.setattr(settings, 'enable_report_qa', False)
    monkeypatch.setattr(settings, 'full_analysis_beta_enabled', False)
    monkeypatch.setattr(settings, 'llm_provider', 'gemini')
    monkeypatch.setattr(settings, 'gemini_api_key', '')

@pytest.mark.parametrize('route', ['runs','comprehensive-v2','comprehensive','technical','market','fundamental','peer-comparison','news'])
@pytest.mark.parametrize('suffix', ['', '/'])
async def test_paused_creation_rejected_before_sdk_auth_db_or_registry(route, suffix):
    downstream=AsyncMock(side_effect=AssertionError('closed creation must not execute'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(downstream)),base_url='http://test') as client:
        response=await client.post('/api/v1/analysis/'+route+suffix, content='malformed input')
    assert response.status_code==503
    assert response.json()['error_code']=='ANALYSIS_GENERATION_DISABLED'
    assert response.json()['retryable'] is False
    assert '暂停' in response.json()['message']
    assert response.headers['cache-control']=='no-store'
    downstream.assert_not_awaited()

@pytest.mark.parametrize('method,path', [('GET','/api/v1/analysis/runs/existing'),('GET','/api/v1/analysis/runs/existing/events'),('POST','/api/v1/analysis/runs/existing/cancel'),('GET','/api/v1/reports'),('POST','/api/v1/chat/sessions')])
async def test_pause_does_not_block_existing_history_status_cancellation_or_chat(method,path):
    reached=[]
    async def app(scope,receive,send):
        reached.append(path)
        await JSONResponse({'ok':True})(scope,receive,send)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(app)),base_url='http://test') as client:
        response=await client.request(method,path)
    assert response.status_code==200 and reached==[path]

async def test_public_capabilities_explain_pause_without_exposing_credentials():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(AsyncMock())),base_url='http://test') as client:
        response=await client.get('/api/v1/research/capabilities')
    assert response.json()['analysis_generation']['enabled'] is False
    assert response.json()['analysis_generation']['retryable'] is False
    assert response.json()['report_qa_enabled'] is False
    assert response.json()['full_report_analysis_enabled'] is False
    assert 'no-store' in response.headers['cache-control']
    assert 'api_key' not in response.text.lower()

def test_enabled_flag_does_not_bypass_missing_selected_model(monkeypatch):
    monkeypatch.setattr(settings,'ai_enabled',True)
    monkeypatch.setattr(settings,'deepseek_api_key','fixture-unused')
    assert analysis_availability()['reason_code']=='ANALYSIS_MODEL_UNAVAILABLE'
    monkeypatch.setattr(settings,'gemini_api_key','   ')
    assert analysis_availability()['enabled'] is False

async def test_configured_generation_still_reaches_authenticated_application(monkeypatch):
    monkeypatch.setattr(settings,'ai_enabled',True)
    monkeypatch.setattr(settings,'gemini_api_key','fixture-not-a-real-key')
    downstream=AsyncMock()
    async def auth(scope,receive,send):
        await downstream()
        await JSONResponse({'error_code':'AUTH_REQUIRED'},status_code=401)(scope,receive,send)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ReportResearchGateMiddleware(auth)),base_url='http://test') as client:
        response=await client.post('/api/v1/analysis/runs')
    assert response.status_code==401
    downstream.assert_awaited_once()
    assert analysis_availability()['enabled'] is True


def test_stock_scope_requires_its_own_key_and_does_not_open_global_ai(monkeypatch):
    monkeypatch.setattr(settings, 'stock_analysis_enabled', True)
    monkeypatch.setattr(settings, 'stock_analysis_gemini_api_key', '')
    monkeypatch.setattr(settings, 'gemini_api_key', 'unrelated-global-key')
    assert analysis_availability()['enabled'] is False
    monkeypatch.setattr(settings, 'gemini_api_key', '')
    monkeypatch.setattr(settings, 'stock_analysis_gemini_api_key', 'stock-fixture')
    assert analysis_availability()['enabled'] is True
    assert settings.ai_enabled is False
    assert settings.enable_report_qa is False
    assert settings.full_analysis_beta_enabled is False

async def test_stock_scope_keeps_report_routes_closed(monkeypatch):
    monkeypatch.setattr(settings, 'stock_analysis_enabled', True)
    monkeypatch.setattr(settings, 'stock_analysis_gemini_api_key', 'stock-fixture')
    app=ReportResearchGateMiddleware(AsyncMock())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        for path in ['/api/v1/full-reports', '/api/v1/stock/000333/report-chat/status']:
            assert (await client.get(path)).status_code==503
