"""Market-scoped keyword news: existing media adapter, no invented issuer.

This is a bounded A股 keyword search, not a full-market or streaming wire.
Publisher, literal relevance and publication window are checked before display.
"""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import re

from app.services.company_news_digest import media_link, news_window, published_time, NewsWindow, MARKET_ZONE
from app.services.chat_company_news import markdown_label
from app.services.news_data_service import news_data_service

POLICY = 'a-share-keyword-news-v1'


def market_news_window(question: str, cutoff: datetime) -> NewsWindow:
    explicit = re.search(r'今天|今日|昨天|昨日|本周|这周|本月|这个月|前天|上周|上月|去年|未来|明天|\d{4}[-/年]|(?:最近|过去|近)\s*[\d一二三四五六七八九十两半百零]+', question)
    return news_window(question if explicit else '近24小时', cutoff)


def project_market_news(payload: dict, window: NewsWindow, topic: str = '') -> list[dict]:
    if (not isinstance(payload, dict) or payload.get('market') != 'CN' or payload.get('symbol') != 'A股'
            or not isinstance(payload.get('data_quality'), dict)
            or payload['data_quality'].get('status') not in {'ok', 'limited', 'stale'}
            or not isinstance(payload.get('items'), list)):
        return []
    accepted = {}
    for row in payload['items'][:50]:
        if not isinstance(row, dict):
            continue
        link, stamp, title = media_link(row.get('url')), published_time(row.get('publish_time')), row.get('title')
        if not link or stamp is None or not window.start <= stamp <= window.end or not isinstance(title, str) or not 1 <= len(title.strip()) <= 240:
            continue
        title = ' '.join(title.split())
        body = title + ' ' + str(row.get('summary') or '')[:500]
        if not re.search(r'A股|沪深|上证|深证|创业板|科创板|北交所|沪指|深成指|证券市场|股市', body, re.I):
            continue
        if topic and topic not in body:
            continue
        url, publisher = link
        accepted.setdefault(url, dict(
            evidence_id=sha256(f'{POLICY}:{url}:{stamp.isoformat()}:{title}'.encode()).hexdigest(),
            title=title, source=publisher, source_type='media_report', source_url=url,
            published_at=stamp.isoformat(), available_at=window.as_of.isoformat(),
            relevance='market_keyword', reported_claims_verified=False,
        ))
    return sorted(accepted.values(), key=lambda row: row['published_at'], reverse=True)[:8]


def validate_market_news(publication: dict) -> dict:
    scope, rows = publication.get('scope'), publication.get('records')
    if (not isinstance(scope, dict) or set(scope) != {'market', 'query_keyword', 'topic', 'source_policy', 'window_start', 'window_end', 'analysis_as_of'}
            or scope.get('market') != 'CN' or scope.get('query_keyword') != 'A股' or scope.get('source_policy') != POLICY):
        raise ValueError('MARKET_NEWS_SCOPE_INVALID')
    start, end, cutoff = (datetime.fromisoformat(scope[key]) for key in ('window_start', 'window_end', 'analysis_as_of'))
    if any(t.utcoffset() is None for t in (start, end, cutoff)) or not start <= end <= cutoff:
        raise ValueError('MARKET_NEWS_TIME_INVALID')
    topic = scope.get('topic', '')
    if not isinstance(topic, str) or len(topic) > 40 or (topic and not re.fullmatch(r'[\w\u4e00-\u9fff·-]+', topic)):
        raise ValueError('MARKET_NEWS_TOPIC_INVALID')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8 or not all(isinstance(row, dict) for row in rows) or len({row.get('source_url') for row in rows}) != len(rows):
        raise ValueError('MARKET_NEWS_ROWS_INVALID')
    for row in rows:
        if set(row) != {'evidence_id', 'title', 'source', 'source_type', 'source_url', 'published_at', 'available_at', 'relevance', 'reported_claims_verified'}:
            raise ValueError('MARKET_NEWS_FIELDS_INVALID')
        checked = media_link(row.get('source_url'))
        stamp, available = published_time(row.get('published_at')), published_time(row.get('available_at'))
        title = row.get('title')
        if (not checked or checked != (row.get('source_url'), row.get('source'))
                or not isinstance(title, str) or not 1 <= len(title) <= 240
                or stamp is None or available is None or not start <= stamp <= end or not stamp <= available <= cutoff
                or row.get('source_type') != 'media_report' or row.get('relevance') != 'market_keyword'
                or row.get('reported_claims_verified') is not False
                or row.get('evidence_id') != sha256(f'{POLICY}:{checked[0]}:{stamp.isoformat()}:{title}'.encode()).hexdigest()):
            raise ValueError('MARKET_NEWS_RECORD_INVALID')
    return {'scope': scope, 'records': rows}


async def market_news_digest(question: str, *, topic: str = '') -> dict:
    cutoff = datetime.now(timezone.utc)
    try:
        window = market_news_window(question, cutoff)
    except ValueError:
        return {'answer': '可以看市场新闻。请确认一个查询时间范围，例如今天、近24小时或近7天；不会把未来消息当成已发生事实。',
                'metadata': {'route': 'market_news', 'response_kind': 'news', 'fulfillment': 'unavailable',
                             'status': 'clarification_required', 'reason_code': 'NEWS_WINDOW_NEEDS_CLARIFICATION'}}
    try:
        payload = await asyncio.wait_for(asyncio.to_thread(news_data_service.get_stock_news, 'CN', 'A股', window.hours_back, 20), 8)
    except Exception:
        payload = {}
    cutoff = datetime.now(timezone.utc)
    window = NewsWindow(window.start, window.end, cutoff, window.hours_back)
    rows = project_market_news(payload, window, topic)
    scope = dict(market='CN', query_keyword='A股', topic=topic, source_policy=POLICY,
                 window_start=window.start.isoformat(), window_end=window.end.isoformat(), analysis_as_of=cutoff.isoformat())
    begin, end = (t.astimezone(MARKET_ZONE).strftime('%Y-%m-%d %H:%M') for t in (window.start, window.end))
    header = '先按A股市场消息整理' + (f'，筛选“{markdown_label(topic)}”相关内容' if topic else '') + '，无需先指定公司。'
    if rows:
        lines = [header, '以下是已检索到的媒体报道标题，不代表相关说法已被独立证实：']
        for row in rows:
            stamp = datetime.fromisoformat(row['published_at']).astimezone(MARKET_ZONE).strftime('%m-%d %H:%M')
            lines.append(f"- {stamp} · [{markdown_label(row['title'])}](<{row['source_url']}>)（{markdown_label(row['source'])}）")
        if payload.get('data_quality', {}).get('status') == 'stale':
            lines.append('实时服务本次未成功，以上为仍在查询窗口内的缓存报道。')
    else:
        lines = [header, '暂未获取到本次范围内可核验的最新市场消息，不能编造实时新闻，也不能据此认定市场没有消息。',
                 '可以先关注政策原文、市场成交与行业变化这三类信息；这是观察方向，并非今天已经发生的新闻。']
    limitation = '仅为A股关键词检索，非全网完整覆盖或实时推送；媒体报道不等同于官方公告。'
    lines.extend([f'查询范围：北京时间 {begin} 至 {end}。', limitation])
    metadata = dict(route='market_news', response_kind='news', fulfillment='partial' if rows else 'unavailable',
                    status='partial' if rows else 'unavailable',
                    reason_code='MARKET_NEWS_SCOPE_LIMITED' if rows else 'MARKET_NEWS_UNAVAILABLE',
                    as_of=cutoff.isoformat(), coverage='market_news_keyword_search', limitations=[limitation],
                    window_start=window.start.isoformat(), window_end=window.end.isoformat(),
                    sources=[dict(source_type='media_report', source_name=row['source'], source_url=row['source_url']) for row in rows])
    if rows:
        metadata['market_news_publication'] = validate_market_news({'scope': scope, 'records': rows})
    return {'answer': '\n\n'.join(lines), 'metadata': metadata}
