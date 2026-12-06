"""Verify an observed quote for every active A-share, without model calls or cache writes."""
import asyncio
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.data.providers.sina_provider import SinaQuoteProvider
from app.services import a_share_market_store as store
from app.services.market_data_provenance import validate_display_quote


async def main():
    payload = json.loads((store.root() / 'universe.json').read_text())
    universe = payload['stocks']
    assert store.digest(universe) == payload['sha256']
    summary = {'universe': len(universe), 'universe_sha256': payload['sha256'],
               'started_at': datetime.now(timezone.utc).isoformat(), 'checked': 0, 'available': 0,
               'missing': [], 'rejected': {}, 'source_dates': {}, 'complete': False}
    provider = SinaQuoteProvider()
    records, dates = {}, Counter()
    codes = sorted(universe)
    for offset in range(0, len(codes), 50):
        batch = codes[offset:offset + 50]
        try:
            quotes = await asyncio.to_thread(provider.get_mainland_quotes, batch)
        except Exception as exc:
            for code in batch:
                summary['rejected'][code] = type(exc).__name__
            quotes = {}
        cutoff = datetime.now(timezone.utc)
        for code in batch:
            quote = quotes.get(code)
            if not quote:
                if code not in summary['rejected']:
                    summary['missing'].append(code)
                continue
            try:
                validate_display_quote('CN', code[:6], {**quote, 'provider': 'sina'}, cutoff=cutoff)
                raw_time = quote['trade_time']
                stamp = datetime.fromisoformat(raw_time)
                stamp = (stamp if stamp.tzinfo else stamp.replace(tzinfo=ZoneInfo('Asia/Shanghai')))
                records[code] = {'quote': quote, 'source': 'sina', 'observed_at': cutoff.isoformat(),
                                 'source_observed_at': raw_time if len(raw_time) == 10 else stamp.isoformat(),
                                 'time_precision': 'date' if len(raw_time) == 10 else 'timestamp'}
                dates[stamp.date().isoformat()] += 1
                summary['available'] += 1
            except Exception as exc:
                summary['rejected'][code] = type(exc).__name__ + ': ' + str(exc)[:120]
        summary['checked'] += len(batch)
        summary['source_dates'] = dict(dates)
        store.atomic_json(store.root() / 'quote-audit-summary.json', summary)
        if summary['checked'] % 500 == 0:
            print(json.dumps({k: summary[k] for k in ('checked', 'available', 'source_dates')}), flush=True)
        await asyncio.sleep(1.5)
    summary['complete'] = summary['checked'] == len(universe)
    summary['all_quotes_available'] = summary['available'] == len(universe)
    summary['finished_at'] = datetime.now(timezone.utc).isoformat()
    store.atomic_json(store.root() / 'quote-audit-records.json', records)
    store.atomic_json(store.root() / 'quote-audit-summary.json', summary)
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
