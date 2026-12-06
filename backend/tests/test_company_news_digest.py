"""Offline contract tests: useful news answers without unsupported facts."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.services import company_news_digest as service
from app.services.chat_evidence import build_evidence_payload

NOW = datetime(2026, 11, 13, 10, tzinfo=timezone.utc)


def item(**changes):
    return {"title": "电子行业今日资金流出", "summary": "2.12 6.36 8357.71 301421 波长光电 6.30 10.94 688146 中船特气",
            "url": "https://www.stcn.com/article/detail/123.html", "publish_time": "2026-11-13T17:01:00", **changes}


def payload(*rows, status='ok', **changes):
    return {'market': 'CN', 'symbol': '688146', 'items': list(rows), 'data_quality': {'status': status}, **changes}


def project(data):
    return service.project_media(data, ts_code='688146.SH', company_name='中船特气', window=service.news_window('最近新闻', NOW))


@pytest.mark.parametrize(('question', 'hours'), [('最近新闻', 72), ('近7天新闻', 168), ('近三日新闻', 72), ('近两周新闻', 336), ('近１天新闻', 24), ('近一个月新闻', 720)])
def test_relative_window(question, hours):
    window = service.news_window(question, NOW)
    assert window.start == NOW - timedelta(hours=hours) and window.end == NOW
    assert window.hours_back == hours


@pytest.mark.parametrize('question', ['未来新闻', '近31天新闻', '近1000天新闻', '近半个月新闻', '近1.5天新闻', '前天新闻', '上月新闻', '近0天新闻', '近1年新闻', '近5分钟新闻', '去年新闻', '11月1日新闻', '2026-11-01新闻', '今天昨天新闻', '近7天近3天新闻', '近7天今天新闻'])
def test_unsupported_window_requires_clarification(question):
    with pytest.raises(ValueError):
        service.news_window(question, NOW)


def test_calendar_window_is_beijing_not_server_zone():
    cutoff = datetime(2026, 11, 13, 1, tzinfo=timezone(timedelta(hours=-5)))
    window = service.news_window('昨天新闻', cutoff)
    assert window.start == datetime(2026, 11, 11, 16, tzinfo=timezone.utc)
    assert window.end == datetime(2026, 11, 12, 16, tzinfo=timezone.utc) - timedelta(microseconds=1)
    assert service.news_window('今天新闻', cutoff).start == datetime(2026, 11, 12, 16, tzinfo=timezone.utc)


def test_industry_mention_remains_media_not_an_official_or_company_event():
    rows, status = project(payload(item(), item()))
    assert len(rows) == 1 and status == 'ok'
    assert rows[0]['relevance'] == 'company_mentioned'
    assert rows[0]['source_type'] == 'media_report'
    assert rows[0]['source'] == '证券时报'
    assert rows[0]['reported_claims_verified'] is False
    assert 'summary' not in rows[0]


def test_company_title_is_distinguished_and_provider_claim_is_not_trusted():
    rows, _ = project(payload(item(title='中船特气获得新订单', source='官方公告')))
    assert rows[0]['relevance'] == 'company_direct'
    assert rows[0]['source'] == '证券时报' and rows[0]['source_type'] == 'media_report'


@pytest.mark.parametrize('changes', [
    {'title': '别的公司消息', 'summary': '不含查询对象', 'symbols': ['688146'], 'query_symbol': '688146'},
    {'title': '688146.SZ消息'}, {'url': 'javascript:alert(1)'}, {'url': 'https://stcn.com.evil.test/a'},
    {'url': 'https://user@stcn.com/a'}, {'url': 'https://@stcn.com/a'}, {'url': 'https://stcn.com:8080/a'},
    {'url': 'https://stcn.com/'}, {'url': 'https://stcn.com/a\nb'}, {'publish_time': None},
    {'publish_time': '2026-11-13'}, {'publish_time': '20261113'}, {'publish_time': '2026-11-14T10:00:00Z'},
    {'publish_time': '2026-11-01T10:00:00Z'}, {'title': ''}, {'title': 'A' * 241},
])
def test_rejects_bad_association_source_or_time(changes):
    assert project(payload(item(**changes)))[0] == []


@pytest.mark.parametrize('data', [payload(item(), symbol='600519'), payload(item(), market='HK'), payload(item(), status='unavailable'), {'market': 'CN', 'symbol': '688146'}])
def test_cross_subject_and_failed_payloads_are_not_admitted(data):
    assert project(data)[0] == []


def official_row():
    return {'title': '公司正式公告', 'source_type': 'official_disclosure', 'source': 'CNINFO',
            'source_url': 'https://static.cninfo.com.cn/finalpage/test.pdf', 'published_at': '2026-11-12',
            'time_precision': 'date', 'evidence_id': 'fixture'}


async def digest(monkeypatch, media=None, official=None, **kwargs):
    provider = Mock(return_value=payload(item()) if media is None else media)
    monkeypatch.setattr(service.news_data_service, 'get_stock_news', provider)
    lookup = AsyncMock(return_value=([], 'unavailable', 'NO_VERIFIED_COMPANY_NEWS') if official is None else official)
    result = await service.company_news_digest(None, ts_code='688146.SH', company_name='中船特气',
        window=service.news_window('最近新闻', NOW), official_lookup=lookup, **kwargs)
    return result, provider, lookup


async def test_screenshot_gap_returns_existing_media_with_scope_and_evidence(monkeypatch):
    result, provider, lookup = await digest(monkeypatch)
    assert result['fulfillment'] == 'partial' and len(result['records']) == 1
    provider.assert_called_once_with('CN', '688146', 72, 20)
    text = service.render_company_news(result, name='中船特气', ts_code='688146.SH', window=service.news_window('', NOW))
    assert '媒体报道与提及 1 条' in text and '非公司独立事件' in text
    assert '证券时报原文' in text and '17:01' in text and 'https://www.stcn.com/' in text
    assert '不能据此认定公司没有公告' in text and '查询暂不可用' not in text
    evidence = build_evidence_payload({'route': 'company_news', 'checked_publication': {
        'kind': 'company_news', 'records': result['records'], 'source_count': 1, 'scope': {'ts_code': '688146.SH'}}})
    assert evidence['records'][0]['source_type'] == 'media_report'


async def test_official_outage_keeps_media(monkeypatch):
    result, _, _ = await digest(monkeypatch, official=([], 'unavailable', 'COMPANY_NEWS_QUERY_FAILED'))
    assert result['fulfillment'] == 'partial' and result['reason_code'] == 'COMPANY_NEWS_SOURCE_PARTIAL'
    text = service.render_company_news(result, name='中船特气', ts_code='688146.SH', window=service.news_window('', NOW))
    assert '官方公告查询暂不可用' in text and '媒体报道与提及 1 条' in text


async def test_media_outage_keeps_official_and_does_not_mislabel_empty_official(monkeypatch):
    result, _, _ = await digest(monkeypatch, media=payload(status='unavailable'), official=([official_row()], 'partial', 'COMPANY_NEWS_COVERAGE_PARTIAL'))
    assert result['fulfillment'] == 'partial' and len(result['records']) == 1
    assert result['reason_code'] == 'COMPANY_NEWS_SOURCE_PARTIAL'
    empty, _, _ = await digest(monkeypatch, media=payload(status='unavailable'))
    text = service.render_company_news(empty, name='中船特气', ts_code='688146.SH', window=service.news_window('', NOW))
    assert '媒体新闻查询暂不可用' in text and '官方公告查询暂不可用' not in text


async def test_cached_media_and_source_failures_are_not_silently_full(monkeypatch):
    result, _, _ = await digest(monkeypatch, media=payload(item(), status='stale'))
    assert result['fulfillment'] == 'partial'
    assert result['reason_code'] == 'COMPANY_NEWS_SOURCE_PARTIAL'
    assert '缓存报道' in service.render_company_news(result, name='中船特气', ts_code='688146.SH', window=service.news_window('', NOW))
    empty, _, _ = await digest(monkeypatch, media=payload(status='stale'))
    assert empty['reason_code'] == 'COMPANY_NEWS_QUERY_FAILED'
    monkeypatch.setattr(service.news_data_service, 'get_stock_news', Mock(side_effect=TimeoutError))
    result = await service.company_news_digest(None, ts_code='688146.SH', company_name='中船特气', window=service.news_window('', NOW),
        official_lookup=AsyncMock(side_effect=TimeoutError))
    assert result['fulfillment'] == 'unavailable' and result['reason_code'] == 'COMPANY_NEWS_QUERY_FAILED'


async def test_explicit_official_only_never_fetches_media(monkeypatch):
    result, provider, _ = await digest(monkeypatch, include_media=False, official=([official_row()], 'partial', 'COMPANY_NEWS_COVERAGE_PARTIAL'))
    provider.assert_not_called()
    assert result['media_status'] == 'not_requested' and result['coverage'] == 'persisted_cninfo_events'


async def test_chat_main_path_carries_time_scope_source_links_and_snapshot(monkeypatch):
    from app.agents import chat_orchestrator as chat
    monkeypatch.setattr(service, 'company_news_publication', AsyncMock(return_value=([], 'unavailable', 'NO_VERIFIED_COMPANY_NEWS')))
    timestamp = datetime.now(timezone.utc) - timedelta(hours=1)
    monkeypatch.setattr(service.news_data_service, 'get_stock_news', Mock(return_value=payload(item(publish_time=timestamp.isoformat()))))
    forbidden = AsyncMock(side_effect=AssertionError('no model or generic tool required'))
    monkeypatch.setattr(chat._registry, 'call', forbidden)
    monkeypatch.setattr(chat._skill_registry, 'run', forbidden)
    entity = SimpleNamespace(market='CN', ts_code='688146.SH', symbol='688146', short_name='中船特气')
    result = await chat._handle_news('中船特气最近的新闻', None, uuid4(), resolved_result={'entities': [entity]})
    assert result.metadata['response_kind'] == 'news' and result.metadata['fulfillment'] == 'partial'
    assert result.metadata['as_of'] and result.metadata['coverage'] == 'company_news_mixed'
    assert result.metadata['sources'][0]['source_type'] == 'media_report'
    assert result.metadata['checked_publication']['source_count'] == 1
    forbidden.assert_not_awaited()


@pytest.mark.parametrize('query', ['中船特气最近的新闻', '688146 最新消息', '它最近的新闻'])
async def test_public_dispatch_and_context_followup_use_the_same_digest(monkeypatch, query):
    from app.agents import chat_orchestrator as chat
    from app.services.conversation_memory_service import MemoryContext, ResolvedEntity
    from app.agents.chat_context_delta import build_context_delta
    entity = SimpleNamespace(market='CN', ts_code='688146.SH', symbol='688146', short_name='中船特气', full_name='', exchange='SSE')
    resolver = AsyncMock(return_value={'entities': [entity], 'ambiguity': False})
    monkeypatch.setattr(chat.security_entity_resolver, 'resolve', resolver)
    memory = AsyncMock(return_value=MemoryContext(resolved_query='688146.SH 最近的新闻',
        active_entities=[ResolvedEntity(type='stock', name='中船特气', code='688146', market='CN')]))
    monkeypatch.setattr('app.services.conversation_memory_service.build_memory_context', memory)
    subject = {'market': 'CN', 'symbol': '688146', 'ts_code': '688146.SH', 'name': '中船特气'}
    monkeypatch.setattr(chat, '_resolve_current_query_entities', AsyncMock(return_value={
        'primary_entity': subject, 'ambiguity': False, 'resolver_result_count': 1, 'context_source': 'conversation_memory'}))
    monkeypatch.setattr(chat, '_write_memory_from_result', AsyncMock())
    monkeypatch.setattr(service, 'company_news_publication', AsyncMock(return_value=([], 'unavailable', 'NO_VERIFIED_COMPANY_NEWS')))
    timestamp = datetime.now(timezone.utc) - timedelta(hours=1)
    monkeypatch.setattr(service.news_data_service, 'get_stock_news', Mock(return_value=payload(item(publish_time=timestamp.isoformat()))))
    result = await chat.process_message(query, None, uuid4(), session_id=uuid4())
    assert result.metadata['route'] == 'company_news' and result.metadata['fulfillment'] == 'partial'
    assert result.metadata['canonical_subject'] == subject
    delta = build_context_delta(result.metadata, None, {'turn_id': str(uuid4()), 'issued_at': datetime.now(timezone.utc)})
    assert delta.publishable and delta.subjects[0].ts_code == '688146.SH'
    assert build_evidence_payload(result.metadata)['records'][0]['source_type'] == 'media_report'
    if query.startswith('它'):
        memory.assert_awaited_once()
    else:
        memory.assert_not_awaited()
