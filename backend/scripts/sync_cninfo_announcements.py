"""Synchronize one A-share issuer's public CNINFO disclosure index."""
from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timedelta
import logging
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import AsyncSessionLocal
from app.services.cninfo_announcement_sync import CNINFO_ZONE, fetch_announcements, persist_announcements

log = logging.getLogger(__name__)


async def run(ts_code: str, start: date, end: date, dry_run: bool) -> None:
    async with asyncio.timeout(75):
        records = await fetch_announcements(ts_code, start, end)
    inserted = 0
    if records and not dry_run:
        async with AsyncSessionLocal.begin() as db:
            inserted = await persist_announcements(db, records)
    log.info("ts_code=%s start=%s end=%s verified=%d inserted=%d dry_run=%s",
             ts_code, start, end, len(records), inserted, dry_run)
    for record in records:
        log.info("announcement_id=%s disclosure_date=%s source=%s",
                 record.announcement_id, record.disclosure_date, record.source_url)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ts_code", help="完整 A 股代码，如 688146.SH")
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    end = args.end or datetime.now(CNINFO_ZONE).date()
    try:
        asyncio.run(run(args.ts_code, args.start or end - timedelta(days=7), end, args.dry_run))
    except Exception as exc:
        log.error("CNINFO 公告同步失败 (%s): %s", type(exc).__name__, exc)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
