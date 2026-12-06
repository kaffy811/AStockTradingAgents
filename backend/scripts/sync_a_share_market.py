"""Collect the whole active A-share universe, profiles and resumable financial snapshots.

No model calls. Raw public responses and observed times are retained. Single-stock
financial calls are deliberately paced; an empty response is not marked complete.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import sys
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from app.core.database import AsyncSessionLocal, async_engine
from app.datasource.tushare_http import fetch_tushare_rows
from app.models.stock_master import StockMaster
from app.services import a_share_market_store as store

BASIC_FIELDS = 'ts_code,symbol,name,area,industry,fullname,enname,market,exchange,list_status,list_date'
COMPANY_FIELDS = ('ts_code,exchange,chairman,manager,secretary,reg_capital,setup_date,province,city,'
                  'introduction,website,office,employees,main_business,business_scope')
FINANCIAL_FIELDS = ('ts_code,ann_date,end_date,eps,dt_eps,roe,roe_waa,roa,roic,grossprofit_margin,'
                    'netprofit_margin,or_yoy,netprofit_yoy,dt_netprofit_yoy,assets_turn,inv_turn,ar_turn,'
                    'current_ratio,quick_ratio,cash_ratio,debt_to_assets,assets_to_eqt,ocf_to_or,ocf_to_profit,'
                    'q_sales_yoy,q_profit_yoy,q_netprofit_margin,q_roe,update_flag')


async def bootstrap() -> dict:
    observed = datetime.now(timezone.utc)
    raw = []
    # Exchange partitioning avoids the documented 6000-row global ceiling.
    for exchange in ('SSE', 'SZSE', 'BSE'):
        rows = await asyncio.to_thread(fetch_tushare_rows, 'stock_basic',
                                      {'exchange': exchange, 'list_status': 'L'}, BASIC_FIELDS, timeout=25)
        if not rows or len(rows) >= 6000 or any(row.get('exchange') != exchange for row in rows):
            raise ValueError('UNIVERSE_EMPTY_TRUNCATED_OR_WRONG_EXCHANGE')
        raw.extend(rows)
        await asyncio.sleep(1.5)
    universe = store.validate_universe(raw, today=observed.astimezone(ZoneInfo('Asia/Shanghai')).date())
    if len(universe) < 4000:
        raise ValueError('UNIVERSE_INCOMPLETE')
    counts = Counter(row['exchange'] for row in universe.values())
    if counts['SSE'] < 1000 or counts['SZSE'] < 1000 or counts['BSE'] < 100:
        raise ValueError('UNIVERSE_EXCHANGE_INCOMPLETE')
    companies = {}
    for exchange in ('SSE', 'SZSE', 'BSE'):
        rows = await asyncio.to_thread(fetch_tushare_rows, 'stock_company', {'exchange': exchange},
                                      COMPANY_FIELDS, timeout=25)
        if not rows or len(rows) >= 10000:
            raise ValueError('COMPANY_RESPONSE_EMPTY_OR_TRUNCATED')
        for row in rows:
            code = row.get('ts_code')
            if code not in universe:
                continue
            if universe[code]['exchange'] != exchange or row.get('exchange') != exchange or code in companies:
                raise ValueError('COMPANY_IDENTITY_MISMATCH')
            companies[code] = row
        await asyncio.sleep(1.5)
    missing = sorted(set(universe) - set(companies))
    store.atomic_json(store.root() / 'universe.json', {'observed_at': observed.isoformat(),
                      'source': 'tushare_stock_basic', 'sha256': store.digest(universe), 'stocks': universe})
    for code, row in universe.items():
        if code in companies:
            store.write_snapshot('profiles', code, {'basic': row, 'company': companies[code]},
                                 source='tushare_stock_basic+stock_company', observed=observed)
    # Add/update public master records. Historical entries are retained, not deleted.
    async with AsyncSessionLocal.begin() as db:
        for start in range(0, len(raw), 250):
            statement = insert(StockMaster).values([
                {'id': uuid4(), 'market': 'CN', 'symbol': row['symbol'], 'name': row['name'],
                 'exchange': row['exchange'], 'asset_type': 'stock', 'status': 'active',
                 'source': 'tushare_stock_basic', 'updated_at': observed}
                for row in raw[start:start + 250]
            ])
            await db.execute(statement.on_conflict_do_update(
                index_elements=['market', 'symbol'], set_={
                    key: getattr(statement.excluded, key) for key in
                    ('name', 'exchange', 'asset_type', 'status', 'source', 'updated_at')
                },
            ))
        await db.execute(update(StockMaster).where(
            StockMaster.market == 'CN', StockMaster.asset_type == 'stock', StockMaster.status == 'active',
            StockMaster.symbol.not_in([row['symbol'] for row in raw]),
        ).values(status='inactive', updated_at=observed))
    summary = {'observed_at': observed.isoformat(), 'universe': len(universe), 'exchanges': dict(counts),
               'profiles': len(companies), 'profile_missing': missing,
               'field_coverage': {field: sum(bool(row.get(field)) for row in companies.values())
                                  for field in ('office', 'main_business', 'business_scope', 'introduction', 'website')}}
    store.atomic_json(store.root() / 'bootstrap-summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def validate_financial_rows(rows: list[dict], code: str, today: str) -> list[dict]:
    output = []
    for row in rows:
        if row.get('ts_code') != code:
            raise ValueError('FINANCIAL_SECURITY_MISMATCH')
        for key in ('ann_date', 'end_date'):
            value = row.get(key)
            if not isinstance(value, str) or len(value) != 8 or datetime.strptime(value, '%Y%m%d').strftime('%Y%m%d') != value:
                raise ValueError('FINANCIAL_DATE_INVALID')
        if row['ann_date'] > today or row['end_date'] > row['ann_date']:
            raise ValueError('FINANCIAL_FUTURE_OR_UNDISCLOSED')
        if row['end_date'][4:] not in ('0331', '0630', '0930', '1231'):
            raise ValueError('FINANCIAL_PERIOD_NOT_QUARTER_END')
        output.append(row)
    return output


def financial_versions(rows: list[dict]) -> tuple[list[dict], list[dict], list[str]]:
    """Retain revisions and choose only a unique source-marked current version."""
    groups = {}
    unique = {}
    for row in rows:
        if str(row.get('update_flag')) not in ('0', '1'):
            raise ValueError('FINANCIAL_UPDATE_FLAG_MISSING')
        unique[store.digest(row)] = row
    for row in unique.values():
        groups.setdefault((row['end_date'], row['ann_date']), []).append(row)
    preferred, conflicts = [], []
    for key, variants in sorted(groups.items()):
        candidates = [row for row in variants if str(row['update_flag']) == '1'] or variants
        values = {store.digest({k: v for k, v in row.items() if k != 'update_flag'}): row for row in candidates}
        if len(values) != 1:
            conflicts.append(':'.join(key))
        else:
            preferred.append(next(iter(values.values())))
    return preferred, list(unique.values()), conflicts


async def financials(years: int, delay: float, limit: int | None) -> None:
    universe = json.loads((store.root() / 'universe.json').read_text())['stocks']
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    start_date = f'{now.year - years}0101'
    summary = {'universe': len(universe), 'started_at': now.isoformat(), 'checked': 0, 'ready': 0,
               'empty': [], 'failed': {}, 'version_conflicts': {}, 'cached': 0, 'range_start': start_date,
               'universe_sha256': store.digest(universe), 'complete': False}
    codes = sorted(universe)
    for code in codes[:limit] if limit else codes:
        cached = store.read_snapshot('financials', code)
        if cached and cached['data'].get('range_start') == start_date and cached['data'].get('complete') is True:
            if cached['data'].get('version_conflicts'):
                summary['version_conflicts'][code] = cached['data']['version_conflicts']
            summary['checked'] += 1; summary['ready'] += 1; summary['cached'] += 1
            continue
        rows = []
        cursor = now.strftime('%Y%m%d')
        complete = False
        try:
            for _ in range(8):
                started = time.monotonic()
                batch = await asyncio.to_thread(fetch_tushare_rows, 'fina_indicator',
                    {'ts_code': code, 'start_date': start_date, 'end_date': cursor}, FINANCIAL_FIELDS, timeout=20)
                await asyncio.sleep(max(0, delay - (time.monotonic() - started)))
                batch = validate_financial_rows(batch, code, now.strftime('%Y%m%d'))
                rows.extend(batch)
                if len(batch) < 100:
                    complete = True
                    break
                oldest = min(row['end_date'] for row in batch)
                next_cursor = (datetime.strptime(oldest, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
                if next_cursor >= cursor:
                    raise ValueError('FINANCIAL_PAGINATION_STALLED')
                cursor = next_cursor
                if cursor < start_date:
                    complete = True
                    break
            if not complete:
                raise ValueError('FINANCIAL_PAGINATION_INCOMPLETE')
            preferred, revisions, conflicts = financial_versions(rows)
            if conflicts:
                summary['version_conflicts'][code] = conflicts
            if preferred:
                store.write_snapshot('financials', code, {'rows': preferred, 'revisions': revisions,
                    'range_start': start_date, 'version_conflicts': conflicts, 'complete': True,
                    'latest_period': max(row['end_date'] for row in preferred)}, source='tushare_fina_indicator',
                    observed=datetime.now(timezone.utc))
                summary['ready'] += 1
            else:
                summary['empty'].append(code)
        except Exception as exc:
            summary['failed'][code] = type(exc).__name__ + ': ' + str(exc)[:160]
        summary['checked'] += 1
        store.atomic_json(store.root() / 'financial-summary.json', summary)
        if summary['checked'] % 50 == 0:
            print(json.dumps({key: summary[key] for key in ('checked', 'ready', 'cached')}) +
                  f" failures={len(summary['failed'])} empty={len(summary['empty'])}", flush=True)
        if len(summary['failed']) >= 10 and summary['ready'] == 0:
            raise RuntimeError('FINANCIAL_SOURCE_UNAVAILABLE_STOPPED')
    current = json.loads((store.root() / 'universe.json').read_text())
    summary['complete'] = (summary['checked'] == len(universe) and not summary['failed'] and not summary['empty']
                           and not summary['version_conflicts'] and current['sha256'] == summary['universe_sha256'])
    summary['finished_at'] = datetime.now(timezone.utc).isoformat()
    store.atomic_json(store.root() / 'financial-summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)


async def main(args):
    try:
        if args.command == 'bootstrap':
            await bootstrap()
        elif args.command == 'financials':
            await financials(args.years, args.delay, args.limit)
    finally:
        await async_engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('bootstrap', 'financials'))
    parser.add_argument('--years', type=int, default=36, choices=range(1, 37))
    parser.add_argument('--delay', type=float, default=1.5)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.delay < 1.5 or (args.limit is not None and args.limit <= 0):
        parser.error('delay must be >=1.5 seconds and limit must be positive')
    store.root().mkdir(parents=True, exist_ok=True)
    with (store.root() / f'.{args.command}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(main(args))
