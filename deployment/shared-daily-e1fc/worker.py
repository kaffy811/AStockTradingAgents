"""Runs inside the pinned image; preserves the original collector and its locks."""
import asyncio
from datetime import datetime, time, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

COLLECTOR_HASH = '7e8a7ec2d8b300e2c9c0ba32277a18748b9c17c31720072aa2cb95128e3ecbd9'
ZONE = ZoneInfo('Asia/Shanghai')


def assert_window(day, now):
    if now.utcoffset() is None:
        raise ValueError('AWARE_TIME_REQUIRED')
    local = now.astimezone(ZONE)
    if local.date().isoformat() != day or not time(16, 10) <= local.time() < time(17):
        raise ValueError('OUTSIDE_APPROVED_COLLECTION_WINDOW')


async def execute(action, day):
    sys.path.insert(0, '/app')
    from sqlalchemy import func, select, text
    from app.core.config import settings
    from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
    from app.services.industry_market_brief import read_industry_market

    if any((settings.gemini_api_key, settings.openai_api_key, settings.deepseek_api_key,
            settings.enable_report_qa, settings.enable_report_rag,
            settings.full_analysis_paid_execution_enabled, settings.full_analysis_beta_enabled)):
        raise ValueError('MODEL_OR_GENERATION_NOT_CLOSED')
    path = Path('/app/scripts/refresh_shared_daily.py')
    if sha256(path.read_bytes()).hexdigest() != COLLECTOR_HASH:
        raise ValueError('COLLECTOR_HASH_MISMATCH')
    spec = importlib.util.spec_from_file_location('fixed_daily_collector', path)
    collector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collector)

    async def snapshot():
        async with collector.SessionLocal() as db:
            try:
                await db.execute(text('SET TRANSACTION READ ONLY'))
                await db.execute(text("SET LOCAL statement_timeout='5s'"))
                schema = await db.scalar(text('SELECT version_num FROM alembic_version'))
                if schema != 'h2c3d4e5f6g7':
                    raise ValueError('DATABASE_SCHEMA_MISMATCH')
                batches = (await db.scalars(select(SharedDailyBatch).order_by(SharedDailyBatch.trade_date.desc()).limit(10))).all()
                market = await read_industry_market(db, datetime.now(timezone.utc))
                return {'transaction_read_only': await db.scalar(text('SHOW transaction_read_only')),
                        'schema': schema,
                        'batch_count': await db.scalar(select(func.count()).select_from(SharedDailyBatch)),
                        'quote_count': await db.scalar(select(func.count()).select_from(SharedDailyQuote)),
                        'recent_batches': [collector._summary(row) for row in batches],
                        'industry_status': market['fulfillment'], 'reason_code': market['reason_code'],
                        'verified_sample_industries': len(market.get('records') or []),
                        'scope': market.get('scope'), 'is_full_market': False}
            finally:
                await db.rollback()

    try:
        before = await snapshot()
        result = {'action': action, 'approved_market_date': day, 'before': before,
                  'model_calls': 0, 'collector_hash': COLLECTOR_HASH,
                  'provider_requests_delta': {},
                  'observed_at': datetime.now(timezone.utc).isoformat()}
        if action == 'inspect':
            return result
        assert_window(day, datetime.now(timezone.utc))
        if not settings.tushare_token:
            raise ValueError('DATA_CREDENTIAL_MISSING')
        result['collector'] = await collector.run()
        result['after'] = await snapshot()
        previous = next((row for row in before['recent_batches'] if row['date'] == day), {})
        current = result['collector']
        result['provider_requests_delta'] = {
            key: value - previous.get('requests', {}).get(key, 0)
            for key, value in current.get('requests', {}).items()}
        result['publication_has_verified_industries'] = (
            current.get('state') == 'published' and result['after']['verified_sample_industries'] > 0
            and (result['after'].get('scope') or {}).get('trade_date') == day)
        return result
    finally:
        await collector.engine.dispose()


def main():
    action, day = sys.argv[1:]
    if action not in ('inspect', 'collect'):
        raise ValueError('UNKNOWN_ACTION')
    if action == 'collect':
        assert_window(day, datetime.now(timezone.utc))
    result = asyncio.run(execute(action, day))
    print('SHARED_DAILY_PROOF=' + json.dumps(result, sort_keys=True))
    if action == 'collect' and not result.get('publication_has_verified_industries'):
        return 0 if result['collector'].get('state') == 'market_closed' else 3
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print('SHARED_DAILY_ERROR=' + type(exc).__name__)
        raise SystemExit(1)
