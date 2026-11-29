"""Public-market index close for the authenticated dashboard, separate from research as-of rules."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
import logging
import math
from zoneinfo import ZoneInfo

from app.datasource.tushare_client import tushare_client
from app.services.company_v2_snapshot_cache_service import company_v2_snapshot_cache_service

log = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
INDEX_CODE = "000300.SH"
INDEX_CLOSE = time(15)
_CACHE_KEY = "market-home:000300.SH:v1"
_LOOKBACK = timedelta(days=21)
_lock = asyncio.Lock()


def _finite(value: object) -> bool:
    return type(value) in {float, int} and math.isfinite(value)


def _market_status(is_open: bool | None, local_time: time) -> str:
    if is_open is None:
        return "unknown"
    if is_open and (time(9, 15) <= local_time < time(11, 30) or time(13) <= local_time < INDEX_CLOSE):
        return "open"
    return "closed"


def _index_rows(rows: list[dict], eligible: set[str]) -> dict[str, tuple[float, float]]:
    accepted = {}
    rejected = set()
    for row in rows:
        day, close, change = row.get("trade_date"), row.get("close"), row.get("pct_chg")
        if row.get("ts_code") != INDEX_CODE or day not in eligible or day in rejected:
            continue
        if not _finite(close) or close <= 0 or not _finite(change) or (day in accepted and accepted[day] != (close, change)):
            rejected.add(day)
            accepted.pop(day, None)
            continue
        accepted[day] = (close, change)
    return accepted


async def get_market_home_snapshot(now: datetime | None = None) -> dict:
    fixed_clock = now is not None
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(SHANGHAI)
    today = local.date()
    day_key = today.strftime("%Y%m%d")
    start = (today - _LOOKBACK).strftime("%Y%m%d")
    cache = company_v2_snapshot_cache_service
    async with _lock:
        cached, _, _ = await cache.get_swr(_CACHE_KEY)
        previous = (cached or {}).get("snapshot")
        if previous and (not today - _LOOKBACK <= date.fromisoformat(previous["trade_date"]) <= today or
                         datetime.fromisoformat(previous["verified_at"]) > now):
            previous = None
        days = (cached or {}).get("days", {}) if (cached or {}).get("day_key") == day_key else {}
        calendar_attempt = (cached or {}).get("calendar_attempt") if (cached or {}).get("day_key") == day_key else None
        if not days and (not calendar_attempt or now - datetime.fromisoformat(calendar_attempt) >= timedelta(minutes=1)):
            calendar_attempt = now.isoformat()
            try:
                async with asyncio.timeout(6):
                    calendar = await tushare_client.get_trade_calendar(start, day_key)
                for row in calendar.to_dict("records"):
                    key = row.get("cal_date")
                    opened = str(row.get("is_open"))
                    if (row.get("exchange") != "SSE" or not isinstance(key, str) or not start <= key <= day_key
                            or opened not in {"0", "1"} or key in days):
                        raise ValueError("invalid trade calendar")
                    days[key] = opened == "1"
                if day_key not in days:
                    raise ValueError("missing current calendar day")
            except Exception as exc:
                days = {}
                log.warning("market_home_calendar_unavailable error_class=%s", type(exc).__name__)

        settled = local.time() >= INDEX_CLOSE
        eligible = sorted(key for key, opened in days.items() if opened and (key < day_key or settled))
        target = eligible[-1] if eligible else None
        cached_day = (previous or {}).get("trade_date", "").replace("-", "")
        snapshot = previous
        last_attempt = (cached or {}).get("attempted_at")
        attempted_recently = (
            (cached or {}).get("target") == target and last_attempt
            and timedelta(0) <= now - datetime.fromisoformat(last_attempt) < timedelta(seconds=45)
        )
        if target and cached_day < target and not attempted_recently:
            last_attempt = now.isoformat()
            try:
                async with asyncio.timeout(6):
                    frame = await tushare_client.get_index_daily(INDEX_CODE, start_date=start, end_date=target)
                rows = _index_rows(frame.to_dict("records"), set(eligible))
                if rows and (latest := max(rows)) > cached_day:
                    close, change = rows[latest]
                    snapshot = {"trade_date": datetime.strptime(latest, "%Y%m%d").date().isoformat(),
                                "close": close, "change_pct": change,
                                "verified_at": (now if fixed_clock else datetime.now(timezone.utc)).isoformat()}
            except Exception as exc:
                log.warning("market_home_index_unavailable error_class=%s", type(exc).__name__)
        updated = {"day_key": day_key, "days": days, "target": target, "calendar_attempt": calendar_attempt,
                   "attempted_at": last_attempt, "snapshot": snapshot}
        if updated != cached:
            await cache.set_swr(_CACHE_KEY, updated, fresh_ttl=45, stale_ttl=21 * 86400)

    return {"ts_code": INDEX_CODE, "source": "tushare", "snapshot": snapshot,
            "latest_settled_trade_date": date.fromisoformat(target).isoformat() if target else None,
            "previous_settled_trade_date": date.fromisoformat(eligible[-2]).isoformat() if len(eligible) >= 2 else None,
            "today_is_trade_day": days.get(day_key),
            "trade_status": _market_status(days.get(day_key), local.time()),
            "today_close_pending": bool(days.get(day_key) and settled and (snapshot or {}).get("trade_date") != today.isoformat())}
