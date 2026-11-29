"""Fail-closed quarantine of financial report Q&A, independent of global AI."""
from __future__ import annotations
import re
import unicodedata
from fastapi.responses import JSONResponse
from app.core.config import settings

CODE = 'REPORT_QA_DISABLED'
MESSAGE = '问财报功能已下线核查，暂不提供财报问答或自动解读。仍可打开官方 PDF 原件核对。'

def report_qa_enabled() -> bool:
    return settings.enable_report_qa is True

def disabled_result() -> dict:
    return {'answer': MESSAGE, 'status': 'unavailable', 'fulfillment': 'unavailable',
            'error_code': CODE, 'reason_code': CODE, 'errors': [CODE], 'partial': True, 'report_facts': [],
            'source_chunks': [], 'claim_ids': []}

def is_report_qa_request(text: str) -> bool:
    text = unicodedata.normalize('NFKC', str(text or ''))
    from app.services.financial_concept_service import is_financial_education_question
    from app.services.company_financial_question_service import is_company_financial_question
    from app.services.research_availability import is_report_metric_query
    if is_financial_education_question(text):
        return False
    metric = re.search(r'营收|营业收入|净利润|现金流|每股收益|EPS|ROE|净资产收益率|指标|分析|解读|总结|比较|对比|解释|结论', text, re.I)
    # Mixed PDF-location + financial questions are Q&A, not a free locator.
    if is_report_metric_query(text) or is_company_financial_question(text):
        return True
    original_only = re.search(r'PDF|原文|原件|下载|打开|链接', text, re.I) and not metric
    if original_only:
        return False
    return bool(re.search(r'(?:分析|解读|总结|比较|对比|解释).{0,12}报告|财报|年报|半年报|季报|财务报表|报告.{0,10}(?:分析|解读|总结|问答)|(?:这|该|上份|所选).{0,3}报告|report[_ -]?id|financial\s+(?:report|statement)|earnings\s+report|\bEPS\b', text, re.I)
                or (metric is not None and "报告" in text) or is_report_metric_query(text) or is_company_financial_question(text))

def report_qa_api_path(path: str) -> bool:
    return bool(
        re.search(r'^/api/v1/stock/[^/]+/report-chat(?:/|$)', path)
        or re.search(r'^/api/v1/stocks/[^/]+/[^/]+/reports/(?:[^/]+/)?(?:rag|chunk|embed|parse)(?:/|$)', path)
        or re.search(r'^/api/v2/company/[^/]+/[^/]+/(?:financial-fusion|reports/(?:rag|[^/]+/(?:rag|prepare|prepare-step|prepare-status|financial-fusion|ai-verify|verify|verification|parse)))(?:/|$)', path)
    )

class ReportResearchGateMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            path = scope.get('path', '')
            # Gate creation only: retain authenticated history, status, SSE and
            # cancellation access for runs already created before a pause.
            if scope.get('method') == 'POST' and re.fullmatch(
                r'/api/v1/analysis/(?:technical|market|fundamental|peer-comparison|comprehensive|comprehensive-v2|runs|news)/?', path
            ):
                from app.core.analysis_access import analysis_availability
                availability = analysis_availability()
                if not availability['enabled']:
                    response = JSONResponse({
                        'error_code': availability['reason_code'],
                        'detail': availability['message'],
                        'message': availability['message'],
                        'status': 'unavailable', 'retryable': False,
                    }, status_code=503, headers={'Cache-Control': 'no-store'})
                    return await response(scope, receive, send)
            qa_closed = not report_qa_enabled() and report_qa_api_path(path)
            full_closed = (not settings.full_analysis_beta_enabled and
                bool(re.search(r'^/api/v1/(?:full-analysis-beta|full-reports|internal/full-analyses)(?:/|$)', path)))
            if qa_closed or full_closed:
                response = JSONResponse({'error_code': CODE, 'detail': MESSAGE, 'status': 'unavailable'},
                                        status_code=503, headers={'Cache-Control': 'no-store', 'Retry-After': '86400'})
                return await response(scope, receive, send)
            if path.rstrip('/') == '/api/v1/research/capabilities':
                from app.agents.chat_request_router import public_chat_capabilities
                from app.core.analysis_access import analysis_availability
                response = JSONResponse({'chat': public_chat_capabilities(), 'report_qa_enabled': report_qa_enabled(),
                    'analysis_generation': analysis_availability(),
                    'full_report_analysis_enabled': settings.full_analysis_beta_enabled and settings.full_analysis_paid_execution_enabled,
                    'report_qa_reason': None if report_qa_enabled() else CODE},
                    headers={'Cache-Control': 'no-store, no-cache, must-revalidate', 'Pragma': 'no-cache', 'Expires': '0'})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)
