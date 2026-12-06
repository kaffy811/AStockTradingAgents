from datetime import date, datetime, timedelta, timezone
import json

import pytest
from tests.test_chat_data_recovery import recovery_db  # noqa: F401

from app.services import a_share_market_store as store


def basic(code='920000.BJ'):
    return {'ts_code': code, 'symbol': code[:6], 'exchange': {'BJ': 'BSE', 'SH': 'SSE', 'SZ': 'SZSE'}[code[-2:]],
            'name': '测试公司', 'fullname': '测试股份有限公司', 'list_status': 'L', 'list_date': '20200101'}


@pytest.mark.parametrize('code', ['600519.SH', '000001.SZ', '300666.SZ', '688146.SH', '920000.BJ', '830799.BJ'])
def test_market_identity_consistent_across_company_history_and_report_paths(code):
    from app.routers.company_v2_debug import _ts_code as report_code
    from app.services.company_v2_history_service import _ts_code as history_code
    from app.services.company_v2_stock_basic_service import _to_ts_code as profile_code
    assert report_code(code[:6]) == history_code(code[:6]) == profile_code(code[:6]) == code
    assert code in store.validate_universe([basic(code)], today=date(2026, 11, 10))
    from app.data.providers.sina_provider import _to_sina_symbol
    from app.data.providers.tencent_provider import _to_cn_symbol
    expected = code[-2:].lower() + code[:6]
    assert _to_sina_symbol(code[:6]) == _to_cn_symbol(code[:6]) == expected


@pytest.mark.parametrize('patch', [
    {'ts_code': '920000.SH', 'exchange': 'SSE'}, {'list_date': '20990101'},
    {'list_status': 'D'}, {'symbol': '../tmp'}, {'name': ''},
])
def test_rejects_wrong_market_future_inactive_and_malformed_universe(patch):
    with pytest.raises(ValueError):
        store.validate_universe([{**basic(), **patch}], today=date(2026, 11, 10))


def test_duplicate_security_does_not_inflate_universe():
    with pytest.raises(ValueError, match='DUPLICATE'):
        store.validate_universe([basic(), basic()], today=date(2026, 11, 10))


def test_company_snapshot_is_identity_checked_and_keeps_observation_separate(tmp_path, monkeypatch):
    monkeypatch.setenv('A_SHARE_DATA_DIR', str(tmp_path))
    now = datetime.now(timezone.utc)
    store.write_snapshot('profiles', '920000.BJ', {'basic': basic(), 'company': {
        'ts_code': '920000.BJ', 'office': '已披露办公地址', 'main_business': '业务原文', 'chairman': '董事长原值',
    }}, source='tushare_stock_basic+stock_company', observed=now)
    profile = store.profile_for_page('920000')
    assert profile['exchange'] == '北交所' and profile['list_date'] == '2020-01-01'
    assert profile['source_metadata']['observed_at'] == now.isoformat()
    assert profile['source_metadata']['as_of_date'] is None
    assert profile['registered_address'] is None and not profile['field_availability']['registered_address']
    assert profile['main_business'] == '业务原文'
    assert profile['board_chairman'] == '董事长原值' and profile['chairman'] is None
    assert store.profile_for_page('600519') is None


@pytest.mark.asyncio
async def test_profile_api_does_not_label_fetch_time_as_company_effective_date(monkeypatch):
    from unittest.mock import AsyncMock
    from app.routers.company_v2_debug import get_company_profile
    from app.services import company_v2_stock_basic_service as service
    observed = '2026-11-11T04:00:00+00:00'
    monkeypatch.setattr(service, 'get_stock_basic', AsyncMock(return_value={
        'symbol': '920000', 'updated_at': observed,
        'source_metadata': {'observed_at': observed, 'as_of_date': None},
    }))
    response = await get_company_profile('CN', '920000', None)
    body = json.loads(response.body)
    assert body['as_of_date'] is None and body['observed_at'] == observed


def test_corrupt_or_expired_snapshots_are_not_published(tmp_path, monkeypatch):
    monkeypatch.setenv('A_SHARE_DATA_DIR', str(tmp_path))
    path = tmp_path / 'profiles' / '920000.BJ.json'
    store.write_snapshot('profiles', '920000.BJ', {'basic': basic(), 'company': {'ts_code': '920000.BJ'}},
                         source='tushare_stock_basic+stock_company', observed=datetime.now(timezone.utc))
    value = json.loads(path.read_text())
    value['data']['basic']['name'] = '篡改后的名称'
    path.write_text(json.dumps(value))
    assert store.read_snapshot('profiles', '920000.BJ') is None
    store.write_snapshot('profiles', '920000.BJ', {}, source='test',
                         observed=datetime.now(timezone.utc) - timedelta(days=4))
    assert store.read_snapshot('profiles', '920000.BJ') is None
    assert store.read_snapshot('profiles', '../secret') is None


@pytest.mark.parametrize('patch', [
    {'ts_code': '600519.SH'}, {'ann_date': '20990101'}, {'end_date': '20261231'},
    {'end_date': '20261340'}, {'ann_date': None},
])
def test_financial_records_reject_wrong_company_and_future_disclosures(patch):
    from scripts.sync_a_share_market import validate_financial_rows
    row = {'ts_code': '920000.BJ', 'ann_date': '20261029', 'end_date': '20260930', 'eps': -0.5}
    with pytest.raises((ValueError, TypeError)):
        validate_financial_rows([{**row, **patch}], '920000.BJ', '20261110')


def test_financials_preserve_negative_values_and_both_dates():
    from scripts.sync_a_share_market import validate_financial_rows
    row = {'ts_code': '920000.BJ', 'ann_date': '20261029', 'end_date': '20260930', 'eps': -0.5}
    assert validate_financial_rows([row], '920000.BJ', '20261110') == [row]


def test_financial_revision_choice_uses_source_update_flag_and_retains_originals():
    from scripts.sync_a_share_market import financial_versions
    old = {'ts_code': '000001.SZ', 'ann_date': '20261024', 'end_date': '20260930', 'eps': 1.90, 'update_flag': '0'}
    new = {**old, 'eps': 1.94, 'update_flag': '1'}
    chosen, revisions, conflicts = financial_versions([old, new, new])
    assert chosen == [new] and len(revisions) == 2 and not conflicts
    chosen, revisions, conflicts = financial_versions([new, {**new, 'eps': 1.95}])
    assert not chosen and conflicts == ['20260930:20261024'] and len(revisions) == 2


@pytest.mark.parametrize('title,kind', [
    ('2026年第三季度报告(更正后)', 'q3'), ('2025年年度报告（修订版）', 'annual'),
    ('2026年半年度报告', 'semi_annual'), ('2026年一季度报告全文', 'q1'),
    ('关于2025年年度报告网上说明会的公告', None), ('2026年三季度报告更正公告', None),
    ('2026年第三季度报告摘要', None), ('2026年三季度报告披露提示性公告', None),
])
def test_full_revised_reports_remain_eligible_but_not_correction_notices(title, kind):
    from app.services.report_document_classifier import formal_report_title, classify_report_document
    formal = formal_report_title(title)
    assert (formal[1] if formal else None) == kind
    if kind:
        assert classify_report_document(title).report_document_kind in ('annual_full', 'semi_annual_full', 'quarterly')


def announcement():
    stamp = int(datetime(2026, 10, 29, tzinfo=timezone.utc).timestamp() * 1000)
    return {'secCode': '920000', 'orgId': 'issuer001', 'announcementId': '12345678',
            'announcementTitle': '2026年第三季度报告(更正后)', 'announcementTime': stamp,
            'adjunctType': 'PDF', 'adjunctUrl': 'finalpage/2026-10-29/12345678.PDF'}


def test_official_report_feed_binds_company_org_notice_and_attachment():
    from scripts.sync_a_share_reports import admit_report
    result = admit_report(announcement(), {'920000.BJ': basic()}, {'920000': 'issuer001'},
                          date(2026, 10, 1), date(2026, 11, 10))
    assert result['ts_code'] == '920000.BJ' and result['report_type'] == 'q3'
    assert result['period_end'] == '2026-09-30' and result['disclosure_date'] == '2026-10-29'


@pytest.mark.parametrize('patch', [
    {'orgId': 'another_company'}, {'secCode': '600519'},
    {'adjunctUrl': 'finalpage/2026-10-29/99999999.PDF'},
    {'announcementTitle': '关于2026年三季度报告更正的公告'},
    {'announcementTitle': '2027年第三季度报告'},
    {'adjunctUrl': 'http://127.0.0.1/internal.PDF'},
])
def test_global_report_ingestion_rejects_bad_identity_notice_or_period(patch):
    from scripts.sync_a_share_reports import admit_report
    assert admit_report({**announcement(), **patch}, {'920000.BJ': basic()}, {'920000': 'issuer001'},
                        date(2026, 10, 1), date(2026, 11, 10)) is None


@pytest.mark.asyncio
async def test_global_report_upsert_preserves_index_and_original_revision(monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy import select, func
    from app.models.report_document import ReportDocument
    from scripts import sync_a_share_reports as collector
    engine = create_async_engine('sqlite+aiosqlite://')
    async with engine.begin() as conn:
        await conn.run_sync(ReportDocument.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(collector, 'AsyncSessionLocal', sessions)
    row = collector.admit_report(announcement(), {'920000.BJ': basic()}, {'920000': 'issuer001'},
                                 date(2026, 10, 1), date(2026, 11, 10))
    async with sessions.begin() as db:
        db.add(ReportDocument(**row, local_path='/registered/original.pdf', file_sha256='a' * 64,
                              parsed=True, chunk_count=18, rag_status='indexed'))
    await collector.persist_reports([row, row])
    async with sessions() as db:
        assert await db.scalar(select(func.count(ReportDocument.id))) == 1
        doc = await db.scalar(select(ReportDocument))
        assert doc.local_path == '/registered/original.pdf' and doc.file_sha256 == 'a' * 64
        assert doc.parsed and doc.chunk_count == 18 and doc.rag_status == 'indexed'
    await engine.dispose()


def test_wrapped_quarter_summary_keeps_cumulative_single_quarter_and_missing_cells_separate():
    from decimal import Decimal
    from app.services.report_fact_publication import _issuer_q3_summary
    text = '''（一） 主要会计数据和财务指标
                      本报告期          本报告期比上年同期          年初至报告期末         年初至报告期末比上
                                         增减                               年同期增减
营业收入（元）             1,727,936,664.21          44.42%   4,465,246,276.30           35.67%
基本每股收益（元/                     0.98            75.00%             2.96             96.03%
股）
经营活动产生的现金               --                --             879,894,438.54          137.75%
流量净额（元）
                     本报告期末              上年度末                本报告期末比上年度末增减
'''
    missing = []
    facts = _issuer_q3_summary(text, date(2026, 9, 30), '300666.SZ', 393, 2,
                              'https://static.cninfo.com.cn/finalpage/2026-10-29/1225637780.PDF',
                              'a' * 64, missing)
    values = {(f.metric, f.basis): f.value for f in facts}
    assert values['eps', 'cumulative'] == Decimal('2.96')
    assert values['eps', 'single_quarter'] == Decimal('0.98')
    assert values['revenue', 'cumulative'] == Decimal('4465246276.30')
    assert values['revenue', 'single_quarter'] == Decimal('1727936664.21')
    assert values['operating_cashflow', 'cumulative'] == Decimal('879894438.54')
    assert ('operating_cashflow', 'single_quarter') not in values
    assert len(missing) == 1 and missing[0].column_index == 1
    assert not _issuer_q3_summary(text.replace('年初至报告期末         年初至报告期末比上',
                                             '上年同期         年初至报告期末比上'),
                                  date(2026, 9, 30), '300666.SZ', 393, 2,
                                  'https://static.cninfo.com.cn/r.pdf', 'a' * 64, [])


@pytest.mark.asyncio
async def test_report_download_stops_before_network_when_storage_reserve_is_low(recovery_db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.models.report_document import ReportDocument
    from app.services import company_v2_report_pdf_service as pdf
    recovery_db.add(ReportDocument(id=901, ts_code='920000.BJ', report_year=2026, report_type='q3',
        pdf_url='https://static.cninfo.com.cn/finalpage/2026-10-29/12345678.PDF'))
    await recovery_db.commit()
    network = Mock()
    monkeypatch.setattr(pdf.httpx, 'AsyncClient', network)
    monkeypatch.setattr(pdf.shutil, 'disk_usage', lambda _: SimpleNamespace(free=1))
    result = await pdf.company_v2_report_pdf_service.download_report(901, recovery_db)
    assert result['error_code'] == 'PDF_STORAGE_LOW'
    network.assert_not_called()


@pytest.mark.asyncio
async def test_global_feed_splits_windows_before_the_upstream_page_ceiling(monkeypatch):
    from scripts import sync_a_share_reports as collector
    from unittest.mock import AsyncMock
    calls = []
    async def request(client, method, path, data):
        calls.append(data)
        left, right = data['seDate'].split('~')
        if left != right:
            return {'announcements': [{'announcementId': 'probe'}], 'totalAnnouncement': 3001, 'hasMore': True}
        return {'announcements': [{'announcementId': left}], 'totalAnnouncement': 1, 'hasMore': False}
    monkeypatch.setattr(collector, '_request_json', request)
    monkeypatch.setattr(collector.asyncio, 'sleep', AsyncMock())
    items = [item async for item in collector.fetch_report_pages(None, 'annual', date(2026, 4, 29), date(2026, 4, 30), 1000)]
    assert len(items) == 2 and len(calls) == 3
    assert {(left, right) for _, left, right, _ in items} == {
        (date(2026, 4, 29), date(2026, 4, 29)), (date(2026, 4, 30), date(2026, 4, 30)),
    }


@pytest.mark.asyncio
async def test_repeated_or_incomplete_official_pages_cannot_be_marked_complete(monkeypatch):
    from scripts import sync_a_share_reports as collector
    from unittest.mock import AsyncMock
    monkeypatch.setattr(collector.asyncio, 'sleep', AsyncMock())
    monkeypatch.setattr(collector, '_request_json', AsyncMock(return_value={
        'announcements': [{'announcementId': 'repeated'}], 'totalAnnouncement': 31, 'hasMore': True,
    }))
    with pytest.raises(ValueError, match='PAGINATION_STALLED'):
        _ = [item async for item in collector.fetch_report_pages(None, 'annual', date(2026, 4, 29), date(2026, 4, 30), 100)]


def official_company_record():
    return {'ORGNAME': '测试股份有限公司', 'ASECCODE': '300666', 'F004V': '正式披露的注册地址',
            'F005V': '正式披露的办公地址', 'F015V': '原始主营业务', 'F016V': '原始经营范围',
            'F017V': '原始公司简介', 'F011V': 'https://example.org', 'F003V': '公开代表'}


def test_company_supplement_is_code_bound_and_does_not_invent_effective_date():
    from app.services.cninfo_company_profile import decode_profile, supplement_profile
    observed = datetime.now(timezone.utc)
    details = decode_profile({'count': 1, 'records': [official_company_record()]}, '300666', observed)
    base = {'ts_code': '300666.SZ', 'field_availability': {'registered_address': False},
            'source_metadata': {'as_of_date': None, 'observed_at': '2026-11-01T00:00:00+00:00'}}
    result = supplement_profile(base, details)
    assert result['registered_address'] == '正式披露的注册地址'
    assert result['field_availability']['registered_address']
    assert result['source_metadata']['as_of_date'] is None
    assert result['source_metadata']['observed_at'] == base['source_metadata']['observed_at']
    assert result['source_metadata']['field_sources']['registered_address']['observed_at'] == observed.isoformat()
    assert not base['field_availability']['registered_address']
    assert supplement_profile(base, {**details, 'ts_code': '600519.SH'}) == base


@pytest.mark.parametrize('patch', [{'ASECCODE': '002428'}, {'ORGNAME': None}])
def test_company_supplement_rejects_wrong_security_or_unidentified_company(patch):
    from app.services.cninfo_company_profile import decode_profile
    with pytest.raises(ValueError, match='IDENTITY'):
        decode_profile({'count': 1, 'records': [{**official_company_record(), **patch}]},
                       '300666', datetime.now(timezone.utc))


@pytest.mark.asyncio
async def test_busy_company_supplement_keeps_queries_bounded(monkeypatch):
    import asyncio
    from app.services import cninfo_company_profile as cni
    from unittest.mock import AsyncMock
    monkeypatch.setattr(cni, '_lock', asyncio.Lock())
    monkeypatch.setattr(cni, '_next_request', 0)
    monkeypatch.setattr(cni, '_headers', lambda: {})
    started, finish = asyncio.Event(), asyncio.Event()
    async def request(*args, **kwargs):
        started.set()
        await finish.wait()
        return {'count': 1, 'records': [official_company_record()]}
    network = AsyncMock(side_effect=request)
    monkeypatch.setattr(cni, '_request_json', network)
    task = asyncio.create_task(cni.fetch_profile('300666'))
    await started.wait()
    assert await cni.fetch_profile('002428') is None
    finish.set()
    assert (await task)['ts_code'] == '300666.SZ'
    assert network.await_count == 1


def test_explicit_quote_query_fetches_source_before_existing_cache(monkeypatch):
    from app.services import stock_data_service as quotes
    from unittest.mock import Mock
    service = quotes.StockDataService()
    snapshot = quotes.QuoteResult({'price': 8}, 'sina')
    provider = Mock(return_value=snapshot)
    cached = Mock(side_effect=AssertionError('Query must try a current source first'))
    monkeypatch.setattr(service, '_get_provider_quote', provider)
    monkeypatch.setattr(quotes.cache, 'get_quote_cache', cached)
    assert service.get_quote('CN', '920085', refresh=True) is snapshot
    assert service.get_quote_optional('CN', '920085', observation_cutoff=datetime.now(timezone.utc))['price'] == 8
    assert provider.call_count == 2
    cached.assert_not_called()
