from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.company_announcement import CompanyAnnouncement
from app.models.company_v2_report_rag import ReportRagChunk, ReportRagDocument
from app.models.report_chunk import ReportChunk
from app.models.report_document import ReportDocument
from app.models.stock_master import StockMaster
from app.models.watchlist_item import WatchlistItem


@pytest.fixture
async def recovery_db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        for model in (StockMaster, CompanyAnnouncement, ReportDocument, ReportRagDocument, ReportRagChunk, ReportChunk, WatchlistItem):
            await connection.run_sync(model.__table__.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        yield db
    await engine.dispose()


@pytest.mark.asyncio
async def test_suggestions_use_recent_disclosures_and_only_the_requesting_users_stocks(recovery_db):
    from app.services.chat_suggestions import get_chat_suggestions

    now = datetime.now(timezone.utc)
    yesterday = now - timedelta(days=1)
    user_id = uuid4()
    recovery_db.add_all([
        StockMaster(market="CN", symbol="300666", name="江丰电子", source="test"),
        CompanyAnnouncement(ts_code="300666.SZ", announcement_id="12345678", title="关于回购股份的公告",
                            disclosure_date=yesterday.date(), created_at=yesterday,
                            source_url="https://static.cninfo.com.cn/finalpage/2025-01-01/12345678.PDF"),
        CompanyAnnouncement(ts_code="300666.SZ", announcement_id="12345679", title="过期公告",
                            disclosure_date=(now - timedelta(days=30)).date(), created_at=yesterday,
                            source_url="https://static.cninfo.com.cn/old.pdf"),
        CompanyAnnouncement(ts_code="300666.SZ", announcement_id="12345680", title="未披露公告",
                            disclosure_date=(now + timedelta(days=1)).date(), created_at=now,
                            source_url="https://static.cninfo.com.cn/future.pdf"),
        WatchlistItem(user_id=user_id, market="CN", symbol="300666", name="江丰电子"),
        WatchlistItem(user_id=uuid4(), market="CN", symbol="600519", name="另一用户的股票"),
    ])
    await recovery_db.commit()
    result = await get_chat_suggestions(recovery_db, user_id)
    assert {item["kind"] for item in result["items"]} == {"announcement", "watchlist", "education"}
    assert len(result["items"]) == 4
    assert all(item["symbol"] == "300666" for item in result["items"] if item["kind"] != "education")
    prompts = " ".join(item["prompt"] for item in result["items"])
    assert "回购" in prompts
    assert "过期公告" not in prompts and "未披露公告" not in prompts and "超预期" not in prompts


@pytest.mark.asyncio
async def test_prepare_downloads_parses_and_indexes_a_previously_unprepared_filing(recovery_db, tmp_path, monkeypatch):
    from app.core.config import settings
    from app.routers.company_v2_report_rag import prepare_company_report
    from app.services.company_v2_report_pdf_service import company_v2_report_pdf_service
    from app.services.company_v2_report_rag_index_service import CompanyV2ReportRagRepository, company_v2_report_rag_index_service

    monkeypatch.setenv("REPORT_PDF_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "enable_report_pdf", True)
    monkeypatch.setattr(settings, "enable_report_rag", True)
    repo = CompanyV2ReportRagRepository()
    monkeypatch.setattr(company_v2_report_rag_index_service, "repository", repo)
    report = ReportDocument(id=301, ts_code="300666.SZ", title="2025年年度报告", report_year=2025,
                            report_type="annual", period_end="2025-12-31", disclosure_date="2026-04-01",
                            pdf_url="https://static.cninfo.com.cn/finalpage/2026-04-01/12345678.PDF")
    recovery_db.add(report)
    await recovery_db.commit()
    writer = PdfWriter()
    page = writer.add_blank_page(600, 800)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 10 750 Td (' + b'Annual report. Revenue 123 CNY. ' * 25 + b') Tj ET')
    page[NameObject('/Contents')] = stream
    output = io.BytesIO()
    writer.write(output)
    original = tmp_path / 'report.pdf'

    async def download(report_id, db):
        original.write_bytes(output.getvalue())
        report.local_path = str(original)
        report.file_sha256 = hashlib.sha256(original.read_bytes()).hexdigest()
        report.download_status = 'downloaded'
        await db.commit()
        return {"ok": True}

    monkeypatch.setattr(company_v2_report_pdf_service, "download_report", download)
    response = await prepare_company_report("CN", "300666", report.id, recovery_db)
    assert response.status_code == 200 and json.loads(response.body)["status"] == "ready"
    assert report.parsed and report.chunk_count > 0
    assert original.with_suffix('.pages.json').exists()
    assert repo.get_document(report.id).chunks[0].page_start == 1


def test_placeholder_filing_urls_are_not_official_evidence():
    from app.services.report_fact_publication import official_report_url
    assert official_report_url('https://static.cninfo.com.cn/finalpage/abc/def/NNN3006662022annual.pdf') is None


@pytest.mark.asyncio
async def test_force_refresh_reaches_the_financial_provider(monkeypatch):
    from app.datasource.baostock_client import baostock_client
    from app.datasource.history_financial_provider import fetch_all_modules_history

    fetch = AsyncMock(return_value={})
    monkeypatch.setattr(baostock_client, "get_financial_history_bulk", fetch)
    await fetch_all_modules_history("300666.SZ", start_year=2022, force_refresh=True)
    assert fetch.await_args.kwargs["force_refresh"] is True

@pytest.mark.parametrize('title,kind', [('2026年三季度报告', 'q3'), ('2026年一季度报告', 'q1'),
                                      ('2026年三季度报告披露提示性公告', None)])
def test_common_filing_titles_and_disclosure_notices(title, kind):
    from app.datasource.cninfo_provider import classify_report_type
    assert classify_report_type(title) == kind


@pytest.mark.asyncio
async def test_report_discovery_batches_years_and_keeps_only_the_selected_stock(monkeypatch):
    from app.datasource import cninfo_provider as provider
    search = AsyncMock(return_value=[
        {'secCode': '300666', 'announcementTitle': '2026年三季度报告', 'adjunctType': 'PDF',
         'adjunctUrl': 'finalpage/2026-10-29/12345678.PDF'},
        {'secCode': '002428', 'announcementTitle': '2026年三季度报告', 'adjunctType': 'PDF',
         'adjunctUrl': 'finalpage/2026-10-21/12345679.PDF'},
        {'secCode': '300666', 'announcementTitle': '2026年三季度报告披露提示性公告',
         'adjunctType': 'PDF', 'adjunctUrl': 'finalpage/2026-10-29/12345680.PDF'},
    ])
    monkeypatch.setattr(provider, 'search_announcements', search)
    reports = await provider.discover_reports('300666', start_year=2016, end_year=2026, report_types=['q3'])
    assert len(reports) == 1 and reports[0]['pdf_url'].endswith('/12345678.PDF')
    assert search.await_count == 1
    assert search.await_args.kwargs['start_date'] == '2016-01-01'


@pytest.mark.asyncio
async def test_discovery_reports_source_failures_instead_of_claiming_no_reports(monkeypatch):
    from app.services import cninfo_report_discovery_agent as module
    monkeypatch.setattr(module, 'resolve_cninfo_stock', AsyncMock(return_value={'symbol': '300666', 'org_id': 'id'}))
    monkeypatch.setattr(module, 'discover_reports', AsyncMock(side_effect=RuntimeError('PROVIDER_HTTP_ERROR')))
    result = await module.CninfoReportDiscoveryAgent().discover('CN', '300666')
    assert not result['ok'] and result['error_code'] == 'REPORT_SOURCE_UNAVAILABLE'


@pytest.mark.asyncio
async def test_org_directory_uses_an_exact_security_code_match(monkeypatch):
    from app.services.cninfo_org_resolver import _query_cninfo
    from app.services import cninfo_announcement_sync as sync
    monkeypatch.setattr(sync, '_request_json', AsyncMock(return_value={'stockList': [
        {'code': '300665', 'orgId': 'wrong'}, {'code': '300666', 'orgId': 'correct'},
    ]}))
    assert await _query_cninfo('300666') == 'correct'
    assert await _query_cninfo('300667') is None


@pytest.mark.asyncio
async def test_prepare_rejects_a_report_for_another_stock(recovery_db):
    from fastapi import HTTPException
    from app.routers.company_v2_report_rag import prepare_company_report
    recovery_db.add(ReportDocument(id=302, ts_code='002428.SZ', title='2025年年度报告', report_year=2025,
                                  report_type='annual', disclosure_date='2026-04-01'))
    await recovery_db.commit()
    with pytest.raises(HTTPException) as exc:
        await prepare_company_report('CN', '300666', 302, recovery_db)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_prepare_stops_when_the_original_pdf_cannot_be_downloaded(recovery_db, monkeypatch):
    from app.core.config import settings
    from app.routers.company_v2_report_rag import prepare_company_report
    from app.services.company_v2_report_pdf_service import company_v2_report_pdf_service
    from app.services.company_v2_pdf_text_parser import company_v2_pdf_text_parser
    monkeypatch.setattr(settings, 'enable_report_pdf', True)
    monkeypatch.setattr(settings, 'enable_report_rag', True)
    recovery_db.add(ReportDocument(id=303, ts_code='300666.SZ', title='2025年年度报告', report_year=2025,
                                  report_type='annual', period_end='2025-12-31', disclosure_date='2026-04-01',
                                  pdf_url='https://static.cninfo.com.cn/finalpage/2026-04-01/12345678.PDF'))
    await recovery_db.commit()
    monkeypatch.setattr(company_v2_report_pdf_service, 'download_report', AsyncMock(return_value={'ok': False}))
    parser = AsyncMock()
    monkeypatch.setattr(company_v2_pdf_text_parser, 'parse_report', parser)
    response = await prepare_company_report('CN', '300666', 303, recovery_db)
    assert response.status_code == 502
    parser.assert_not_awaited()

@pytest.mark.asyncio
async def test_discovery_sends_https_and_the_exact_code_org_pair(monkeypatch):
    import httpx
    from app.datasource import cninfo_provider as provider
    requests = []
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, data):
            requests.append((url, data))
            return httpx.Response(200, request=httpx.Request('POST', url), json={'announcements': []})
    monkeypatch.setattr(provider.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(provider, '_RATE_LIMIT_SECONDS', 0)
    result = await provider.search_announcements_with_diagnostics('300666', org_id='9900031914')
    assert result['diagnostics']['status'] == 'empty'
    assert requests[0][0].startswith('https://www.cninfo.com.cn/')
    assert requests[0][1]['stock'] == '300666,9900031914'


@pytest.mark.asyncio
async def test_prepare_requires_a_signed_in_user(recovery_db):
    import httpx
    from fastapi import FastAPI
    from app.core.database import get_db
    from app.routers.company_v2_report_rag import router
    app = FastAPI()
    app.include_router(router)
    async def database(): yield recovery_db
    app.dependency_overrides[get_db] = database
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local.test') as client:
        response = await client.post('/api/v2/company/CN/300666/reports/301/prepare')
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_prepare_fails_closed_before_download_when_shared_budget_is_unavailable(recovery_db, monkeypatch):
    import httpx
    from fastapi import FastAPI
    from types import SimpleNamespace
    from app.core.config import settings
    from app.core.database import get_db
    from app.dependencies import get_current_user
    from app.routers.company_v2_report_rag import router
    from app.services import rate_limit_service
    from app.services.company_v2_report_pdf_service import company_v2_report_pdf_service

    monkeypatch.setattr(settings, 'enable_report_chat_rate_limit', True)
    monkeypatch.setattr(rate_limit_service, '_get_redis', AsyncMock(return_value=None))
    download = AsyncMock()
    monkeypatch.setattr(company_v2_report_pdf_service, 'download_report', download)
    app = FastAPI()
    app.include_router(router)
    async def database(): yield recovery_db
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local.test') as client:
        response = await client.post('/api/v2/company/CN/300666/reports/301/prepare')
    assert response.status_code == 503 and response.headers['Retry-After']
    download.assert_not_awaited()
