"""Labelled company news using the same media feed as the company page.

Publisher identity, publication time and a literal subject mention are required.
Media reports are not official disclosures or verified financial facts. No LLM
or arbitrary URL fetch is used to fill gaps in either source.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import math
import logging
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from app.services.chat_company_news import company_news_publication, markdown_label
from app.services.research_availability import availability_timestamp
from app.services.news_data_service import news_data_service

POLICY_VERSION = 'company-news-v2-labelled-media-and-official'
log = logging.getLogger(__name__)
MARKET_ZONE = ZoneInfo('Asia/Shanghai')
PUBLISHERS = {
    'stcn.com': '证券时报', 'cs.com.cn': '中国证券报', 'cnstock.com': '上海证券报',
    'jjckb.cn': '经济参考报', 'eastmoney.com': '东方财富转载',
}


@dataclass(frozen=True)
class NewsWindow:
    start: datetime
    end: datetime
    as_of: datetime
    hours_back: int


def news_window(question: str, cutoff: datetime) -> NewsWindow:
    """Use market calendar dates; do not turn an explicit window into 'recent'."""
    if cutoff.tzinfo is None:
        raise ValueError('NEWS_WINDOW_NEEDS_CLARIFICATION')
    question = unicodedata.normalize('NFKC', question)
    question = question.replace('这两天', '近两天').replace('个小时', '小时')
    local = cutoff.astimezone(MARKET_ZONE)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = cutoff
    matches = list(re.finditer(r'(?:最近|过去|近)\s*(\d+|[一二三四五六七八九十两百零]+)\s*(小时|天|日|周|个月|月)', question))
    calendar_windows = re.findall(r'今天|今日|昨天|昨日|本周|这周|本月|这个月', question)
    if (len(matches) + len(calendar_windows) > 1
            or re.search(r'明天|未来|下周|下个月|前天|上月|上周|上个|去年|前年|(?:最近|过去|近).{0,5}(?:分钟|季度|年)', question)
            or re.search(r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}月\d{1,2}日', question)
            or (not matches and re.search(r'(?:最近|过去|近)\s*(?:\d|[一二三四五六七八九十两半百零])', question))):
        raise ValueError('NEWS_WINDOW_NEEDS_CLARIFICATION')
    if matches:
        raw, unit = matches[0].groups()
        digits = dict(zip('一二三四五六七八九', range(1, 10))) | {'两': 2}
        if raw.isdigit():
            count = int(raw)
        elif raw in digits:
            count = digits[raw]
        elif re.fullmatch(r'[一二三四五六七八九]?十[一二三四五六七八九]?', raw):
            left, right = raw.split('十', 1)
            count = (digits.get(left, 1) * 10) + digits.get(right, 0)
        else:
            raise ValueError('NEWS_WINDOW_NEEDS_CLARIFICATION')
        hours = count * {'小时': 1, '天': 24, '日': 24, '周': 168, '个月': 720, '月': 720}[unit]
        if not 1 <= hours <= 720:
            raise ValueError('NEWS_WINDOW_NEEDS_CLARIFICATION')
        start = cutoff - timedelta(hours=hours)
    elif '昨天' in question or '昨日' in question:
        start = midnight - timedelta(days=1)
        end = midnight - timedelta(microseconds=1)
    elif '今天' in question or '今日' in question:
        start = midnight
    elif re.search(r'本周|这周', question):
        start = midnight - timedelta(days=local.weekday())
    elif re.search(r'本月|这个月', question):
        start = midnight.replace(day=1)
    elif '一周' in question:
        start = cutoff - timedelta(days=7)
    else:
        start = cutoff - timedelta(hours=72)
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    return NewsWindow(start, end, cutoff, max(1, math.ceil((cutoff - start).total_seconds() / 3600)))


def media_link(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str) or len(value) > 1000 or re.search(r'[\s<>()[\]\\\x00-\x1f\x7f]', value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in {'http', 'https'} or url.username is not None or url.password is not None or url.port not in {None, 80, 443}:
            return None
        host = (url.hostname or '').lower()
        publisher = next((label for domain, label in PUBLISHERS.items() if host == domain or host.endswith('.' + domain)), None)
        if publisher and url.path not in {'', '/'}:
            return urlunsplit(url._replace(fragment='')), publisher
    except ValueError:
        pass
    return None


def published_time(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) < 16 or value[10] not in 'T ':
        return None
    try:
        dt = datetime.fromisoformat(value)
        return (dt if dt.tzinfo else dt.replace(tzinfo=MARKET_ZONE)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def project_media(payload: dict, *, ts_code: str, company_name: str, window: NewsWindow) -> tuple[list[dict], str]:
    symbol = ts_code.partition('.')[0]
    if not isinstance(payload, dict) or payload.get('symbol') != symbol or payload.get('market') != 'CN':
        return [], 'unavailable'
    if not isinstance(payload.get('items'), list) or not isinstance(payload.get('data_quality'), dict):
        return [], 'unavailable'
    quality = payload['data_quality']
    if quality.get('status') == 'unavailable':
        return [], 'unavailable'
    records = {}
    name = re.sub(r'\s+', '', company_name)
    if name == symbol or len(name) < 2:
        name = ''
    for row in (payload.get('items') or [])[:50]:
        if not isinstance(row, dict) or not (link := media_link(row.get('url'))):
            continue
        when = published_time(row.get('publish_time'))
        title, snippet = row.get('title'), str(row.get('summary') or '')[:500]
        if when is None or not window.start <= when <= window.end:
            continue
        if not isinstance(title, str) or not title.strip() or len(title) > 240:
            continue
        title = ' '.join(title.split())
        code = re.compile(rf'(?<![A-Za-z0-9]){re.escape(symbol)}(?:\.(?:SH|SZ|BJ))?(?![A-Za-z0-9])', re.I)
        # A contradictory exchange code must not acquire the requested identity.
        if re.search(rf'{symbol}\.(?:SH|SZ|BJ)', title + ' ' + snippet, re.I) and ts_code not in (title + ' ' + snippet).upper():
            continue
        direct = bool((name and name in re.sub(r'\s+', '', title)) or code.search(title))
        mentioned = bool((name and name in re.sub(r'\s+', '', snippet)) or code.search(snippet))
        if not direct and not mentioned:
            continue
        url, publisher = link
        records.setdefault(url, {
            'evidence_id': sha256(f'{POLICY_VERSION}:{ts_code}:{url}:{when.isoformat()}:{title}:{snippet}'.encode()).hexdigest()[:20],
            'source_type': 'media_report', 'source': publisher, 'market': 'CN', 'ts_code': ts_code,
            'title': title, 'source_url': url, 'published_at': when.isoformat(), 'time_precision': 'timestamp',
            'matched_by': 'title_literal_subject' if direct else 'body_literal_subject',
            'relevance': 'company_direct' if direct else 'company_mentioned',
            'reported_claims_verified': False,
        })
    return sorted(records.values(), key=lambda row: row['published_at'], reverse=True)[:8], quality.get('status', 'limited')


async def company_news_digest(db, *, ts_code: str, company_name: str, window: NewsWindow,
                              include_media: bool = True, official_lookup=None) -> dict:
    if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', ts_code):
        raise ValueError('COMPANY_NEWS_SUBJECT_UNRESOLVED')
    lookup = official_lookup or company_news_publication

    async def official():
        try:
            return await asyncio.wait_for(lookup(db, ts_code=ts_code, company_name=company_name,
                cutoff=window.as_of, window=window.as_of - window.start), timeout=8)
        except Exception as exc:
            log.warning('company_news_digest source=official ts_code=%s error_class=%s', ts_code, type(exc).__name__)
            return [], 'unavailable', 'COMPANY_NEWS_QUERY_FAILED'

    async def media():
        if not include_media:
            return [], 'not_requested'
        try:
            payload = await asyncio.wait_for(asyncio.to_thread(news_data_service.get_stock_news,
                'CN', ts_code.partition('.')[0], window.hours_back, 20), timeout=8)
            return project_media(payload, ts_code=ts_code, company_name=company_name, window=window)
        except Exception as exc:
            log.warning('company_news_digest source=media ts_code=%s error_class=%s', ts_code, type(exc).__name__)
            return [], 'unavailable'

    (official_rows, official_status, official_reason), (media_rows, media_status) = await asyncio.gather(official(), media())
    # Official date-only rows have already passed the stricter availability gate.
    official_rows = [row for row in official_rows
        if (when := availability_timestamp(row.get('published_at'), 'CN')) is not None and window.start <= when <= window.end]
    records = sorted([*official_rows, *media_rows],
        key=lambda row: availability_timestamp(row['published_at'], 'CN'), reverse=True)[:16]
    source_failed = official_reason == 'COMPANY_NEWS_QUERY_FAILED' or media_status in {'unavailable', 'stale'}
    if records:
        status = 'partial' if include_media or source_failed or official_status != 'fulfilled' else 'fulfilled'
        reason = 'COMPANY_NEWS_SOURCE_PARTIAL' if source_failed else 'COMPANY_NEWS_SCOPE_LIMITED' if status == 'partial' else None
    else:
        status = 'unavailable'
        reason = 'COMPANY_NEWS_QUERY_FAILED' if source_failed else 'NO_VERIFIED_COMPANY_NEWS'
    log.info('company_news_digest ts_code=%s official_count=%d media_count=%d media_status=%s fulfillment=%s reason=%s policy=%s',
             ts_code, len(official_rows), len(media_rows), media_status, status, reason, POLICY_VERSION)
    return {'records': records, 'fulfillment': status, 'reason_code': reason, 'policy_version': POLICY_VERSION,
            'official_status': official_status, 'official_reason': official_reason, 'media_status': media_status,
            'coverage': 'company_news_mixed' if include_media else 'persisted_cninfo_events',
            'as_of': window.as_of.isoformat(), 'window_start': window.start.isoformat(), 'window_end': window.end.isoformat(),
            'limitations': ['媒体结果来自关键词检索，采集覆盖未确认完整；报道不等同于官方公告或已验证事实。'] if include_media else
                           ['范围仅为已收录官方公告，采集覆盖未确认完整。']}


def render_company_news(digest: dict, *, name: str, ts_code: str, window: NewsWindow) -> str:
    rows = digest['records']
    sections = [f'### {markdown_label(name)}（{ts_code}）近期消息']
    for source_type, label in [('official_disclosure', '已核验官方公告'), ('media_report', '媒体报道与提及')]:
        selected = [row for row in rows if row.get('source_type') == source_type]
        if selected:
            sections.append(f'**{label} {len(selected)} 条**')
            for row in selected:
                relationship = '；行业或榜单中提及，非公司独立事件' if row.get('relevance') == 'company_mentioned' else ''
                stamp = availability_timestamp(row['published_at'], 'CN')
                display_time = stamp.astimezone(MARKET_ZONE).strftime('%Y-%m-%d %H:%M') if row.get('time_precision') != 'date' else row['published_at'][:10]
                sections.append(f"- {markdown_label(row['title'])}（{display_time}{relationship}）"
                                f" · [{markdown_label(row['source'])}原文](<{row['source_url']}>)")
        else:
            if source_type == 'official_disclosure':
                sections.append('官方公告查询暂不可用，可稍后重试。' if digest['official_reason'] == 'COMPANY_NEWS_QUERY_FAILED'
                                else '已收录官方公告中未找到符合该时间范围的记录；不能据此认定公司没有公告。')
            elif digest['media_status'] == 'unavailable':
                sections.append('媒体新闻查询暂不可用，可稍后重试。')
            elif digest['media_status'] == 'not_requested':
                sections.append('本次仅查询官方披露，未查询媒体报道。')
            else:
                sections.append('媒体检索未找到可确认关联的报道；不能据此认定没有新闻。')
    start = window.start.astimezone(MARKET_ZONE).strftime('%Y-%m-%d %H:%M')
    end = window.end.astimezone(MARKET_ZONE).strftime('%Y-%m-%d %H:%M')
    sections.append(f'查询范围：北京时间 {start} 至 {end}。')
    sections.extend(digest['limitations'])
    if digest['media_status'] == 'stale':
        sections.append('媒体实时服务未成功，当前展示的是仍在查询时间范围内的缓存报道。')
    if digest['fulfillment'] == 'unavailable':
        sections.append('可以调整消息查询的时间范围，或查询该公司的行情；不同查询使用各自的数据范围。')
    return '\n\n'.join(sections)
