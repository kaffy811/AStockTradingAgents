"""Page through the official whole-market report feed, without downloading all PDFs.

An issuer must match both the active A-share universe and the official orgId.
Checkpointed raw responses retain provenance; incomplete windows stay incomplete.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from sqlalchemy import select
from app.core.database import AsyncSessionLocal, async_engine, connect_redis, close_redis
from app.datasource.cninfo_provider import _HEADERS, _QUERY_URL, extract_report_metadata
from app.models.report_document import ReportDocument
from app.services import a_share_market_store as store
from app.services.cninfo_announcement_sync import CNINFO_ZONE, _request_json, _verified_announcement
from app.services.report_document_classifier import formal_report_title

CATEGORIES = ('category_ndbg_szsh', 'category_bndbg_szsh', 'category_yjdbg_szsh', 'category_sjdbg_szsh')


def admit_report(row, universe, organizations, start, end):
    if not isinstance(row, dict):
        return None
    symbol = row.get('secCode')
    code = next((key for key in (f'{symbol}.SH', f'{symbol}.SZ', f'{symbol}.BJ') if key in universe), None)
    org_id = organizations.get(symbol)
    if not code or not org_id or _verified_announcement(row, code, org_id, start, end) is None:
        return None
    formal = formal_report_title(row.get('announcementTitle'))
    if formal is None:
        return None
    year, kind = formal
    meta = extract_report_metadata(row, symbol, year, kind)
    suffix = {'annual': '12-31', 'semi_annual': '06-30', 'q1': '03-31', 'q3': '09-30'}[kind]
    period = f'{year}-{suffix}'
    if period > meta['announcement_date'] or meta['ts_code'] != code:
        return None
    return {'ts_code': code, 'report_type': kind, 'period_end': period, 'report_year': year,
            'title': meta['title'], 'pdf_url': meta['pdf_url'], 'source_url': meta['pdf_url'],
            'source': 'cninfo', 'disclosure_date': meta['announcement_date'], 'confidence': 0.92}


async def persist_reports(records):
    if not records:
        return 0
    records = list({(r['ts_code'], r['pdf_url']): r for r in records}.values())
    async with AsyncSessionLocal.begin() as db:
        # One query for the page. Keep original PDF paths, hashes, indexes and IDs.
        existing = (await db.scalars(select(ReportDocument).where(
            ReportDocument.pdf_url.in_([row['pdf_url'] for row in records]),
        ))).all()
        mapped = {(doc.ts_code, doc.pdf_url): doc for doc in existing}
        for row in records:
            key = row['ts_code'], row['pdf_url']
            if key in mapped:
                for field, value in row.items():
                    setattr(mapped[key], field, value)
            else:
                db.add(ReportDocument(**row, download_status='discovered', parse_status='pending'))
    return len(records)


async def fetch_report_pages(client, category: str, start: date, end: date, max_pages: int):
    """Split large windows before the upstream's observed 100-page ceiling."""
    async def fetch(page):
        await asyncio.sleep(1.5)
        value = await _request_json(client, 'POST', _QUERY_URL, data={
            'stock': '', 'column': 'szse', 'category': category, 'tabName': 'fulltext',
            'pageNum': str(page), 'pageSize': '30', 'isHLtitle': 'false', 'seDate': f'{start}~{end}',
        })
        rows = value.get('announcements') or []
        if not isinstance(rows, list) or type(value.get('hasMore')) is not bool:
            raise ValueError('OFFICIAL_FEED_FORMAT_INVALID')
        if type(value.get('totalAnnouncement')) is not int or value['totalAnnouncement'] < 0:
            raise ValueError('OFFICIAL_FEED_TOTAL_INVALID')
        return value
    first = await fetch(1)
    total = first['totalAnnouncement']
    cap = min(max_pages, 100)
    if total > 30 * cap:
        if start == end:
            raise ValueError('OFFICIAL_SINGLE_DAY_EXCEEDS_VERIFIABLE_PAGE_CAP')
        midpoint = start + timedelta(days=(end - start).days // 2)
        for left, right in ((start, midpoint), (midpoint + timedelta(days=1), end)):
            async for item in fetch_report_pages(client, category, left, right, max_pages):
                yield item
        return
    seen = set()
    received = 0
    for page in range(1, cap + 1):
        value = first if page == 1 else await fetch(page)
        if value['totalAnnouncement'] != total:
            raise ValueError('OFFICIAL_FEED_CHANGED_DURING_PAGINATION')
        rows = value.get('announcements') or []
        fingerprint = store.digest(rows)
        if rows and fingerprint in seen:
            raise ValueError('OFFICIAL_FEED_PAGINATION_STALLED')
        seen.add(fingerprint)
        received += len(rows)
        yield value, start, end, page
        if not value['hasMore']:
            if received != total:
                raise ValueError('OFFICIAL_FEED_TOTAL_MISMATCH')
            return
        if not rows:
            raise ValueError('OFFICIAL_FEED_EMPTY_INTERMEDIATE_PAGE')
    raise ValueError('OFFICIAL_FEED_PAGE_CAP_REACHED')


async def run(start: date, end: date, max_pages: int) -> None:
    universe_payload = json.loads((store.root() / 'universe.json').read_text())
    universe = universe_payload['stocks']
    if store.digest(universe) != universe_payload['sha256']:
        raise ValueError('UNIVERSE_HASH_MISMATCH')
    organizations = {}
    report = {'start': start.isoformat(), 'end': end.isoformat(), 'started_at': datetime.now(timezone.utc).isoformat(),
              'universe': len(universe), 'universe_sha256': universe_payload['sha256'],
              'complete': False, 'categories': {}, 'accepted': 0, 'rejected': 0}
    async with httpx.AsyncClient(headers=_HEADERS, timeout=25, follow_redirects=False) as client:
        for filename in ('szse_stock.json', 'bj_stock.json'):
            payload = await _request_json(client, 'GET', f'https://www.cninfo.com.cn/new/data/{filename}')
            for row in payload.get('stockList') or []:
                code, org = row.get('code'), row.get('orgId')
                if isinstance(code, str) and isinstance(org, str) and org:
                    if code in organizations and organizations[code] != org:
                        raise ValueError('OFFICIAL_DIRECTORY_AMBIGUOUS')
                    organizations[code] = org
        for category in CATEGORIES:
            category_state = {'pages': 0, 'accepted': 0, 'rejected': 0, 'complete': False}
            report['categories'][category] = category_state
            async for payload, left, right, page in fetch_report_pages(client, category, start, end, max_pages):
                rows = payload.get('announcements') or []
                accepted = [item for row in rows if (item := admit_report(row, universe, organizations, left, right))]
                saved = await persist_reports(accepted)
                job_dir = store.root() / 'official-report-pages' / f'{left}_{right}' / category
                envelope = {'observed_at': datetime.now(timezone.utc).isoformat(), 'response_sha256': store.digest(payload),
                            'endpoint': _QUERY_URL, 'page': page, 'category': category, 'response': payload}
                store.atomic_json(job_dir / f'{page:05d}.json', envelope)
                category_state['pages'] += 1
                category_state['accepted'] += saved
                category_state['rejected'] += len(rows) - len(accepted)
                report['accepted'] += saved
                report['rejected'] += len(rows) - len(accepted)
                store.atomic_json(store.root() / 'report-summary.json', report)
                if category_state['pages'] % 20 == 0:
                    print(json.dumps({'category': category, **category_state}), flush=True)
            category_state['complete'] = True
    report['complete'] = (all(item['complete'] for item in report['categories'].values())
                          and json.loads((store.root() / 'universe.json').read_text())['sha256'] == report['universe_sha256'])
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    store.atomic_json(store.root() / 'report-summary.json', report)
    await connect_redis()
    try:
        from app.services.company_v2_snapshot_cache_service import company_v2_snapshot_cache_service
        await company_v2_snapshot_cache_service.invalidate_patterns(['company_reports:CN:*'])
    finally:
        await close_redis()
        await async_engine.dispose()
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, default=datetime.now(CNINFO_ZONE).date())
    parser.add_argument('--max-pages', type=int, default=1000)
    args = parser.parse_args()
    if not args.start <= args.end <= datetime.now(CNINFO_ZONE).date() or not 1 <= args.max_pages <= 2000:
        parser.error('invalid date range or page cap')
    store.root().mkdir(parents=True, exist_ok=True)
    with (store.root() / '.reports.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(run(args.start, args.end, args.max_pages))
