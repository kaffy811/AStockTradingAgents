"""Panxiao P0 release cases for index finality and quote provenance."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.services import market_home_snapshot as home
from app.services.quote_presentation import quote_presentation
from app.services.research_availability import availability_timestamp
from app.services.stock_data_service import QuoteResult


def clock(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=home.SHANGHAI)


def index(day: str, close: float = 3500.0) -> dict:
    return {"ts_code": "000300.SH", "trade_date": day, "close": close, "pct_chg": 0.0}


@pytest.fixture
def sources(monkeypatch):
    payload = None

    async def get(_):
        return payload, "fresh", "memory"

    async def set_(_, value, **kwargs):
        nonlocal payload
        payload = value

    calendar = AsyncMock(side_effect=lambda _, end: pd.DataFrame([
        {"exchange": "SSE", "cal_date": day, "is_open": int(day != "20261114")}
        for day in ("20261109", "20261110", "20261113", "20261114") if day <= end
    ]))
    daily = AsyncMock(return_value=pd.DataFrame([index("20261109"), index("20261110", 3600)]))
    monkeypatch.setattr(home, "company_v2_snapshot_cache_service", SimpleNamespace(get_swr=get, set_swr=set_))
    monkeypatch.setattr(home, "tushare_client", SimpleNamespace(get_trade_calendar=calendar, get_index_daily=daily))
    return calendar, daily


@pytest.mark.asyncio
async def test_index_switches_after_verified_close_before_midnight(sources):
    _, daily = sources
    before = await home.get_market_home_snapshot(clock(10, 14, 59))
    assert before["snapshot"]["trade_date"] == "2026-11-09" and before["trade_status"] == "open"
    assert before["latest_settled_trade_date"] == "2026-11-09" and before["today_is_trade_day"] is True
    daily.return_value = pd.DataFrame([index("20261109")])
    pending = await home.get_market_home_snapshot(clock(10, 15, 1))
    assert pending["snapshot"] == before["snapshot"] and pending["today_close_pending"]
    assert (pending["latest_settled_trade_date"], pending["previous_settled_trade_date"]) == ("2026-11-10", "2026-11-09")
    daily.return_value = pd.DataFrame([index("20261110", 3600)])
    after = await home.get_market_home_snapshot(clock(10, 15, 2))
    assert after["snapshot"]["trade_date"] == "2026-11-10" and after["snapshot"]["close"] == 3600
    assert after["trade_status"] == "closed" and not after["today_close_pending"]
    assert after["snapshot"]["verified_at"] == clock(10, 15, 2).isoformat()
    assert (await home.get_market_home_snapshot(clock(10, 15, 3)))["snapshot"] == after["snapshot"]
    assert daily.await_count == 3
    assert availability_timestamp("2026-11-10", "CN") > clock(10, 15, 2)


@pytest.mark.asyncio
async def test_nontrading_day_and_conflicting_rows_keep_previous_valid_close(sources):
    _, daily = sources
    daily.return_value = pd.DataFrame([index("20261110"), index("20261113"), index("20261113", 99), index("20261114")])
    result = await home.get_market_home_snapshot(clock(14, 16))
    assert result["snapshot"]["trade_date"] == "2026-11-10"
    assert result["trade_status"] == "closed" and not result["today_close_pending"]
    assert (result["latest_settled_trade_date"], result["previous_settled_trade_date"], result["today_is_trade_day"]) == (
        "2026-11-13", "2026-11-10", False,
    )


@pytest.mark.asyncio
async def test_calendar_outage_preserves_original_index_date_and_does_not_guess_status(sources):
    calendar, daily = sources
    prior = await home.get_market_home_snapshot(clock(10, 17))
    calendar.side_effect = OSError
    current = await home.get_market_home_snapshot(clock(14, 16))
    assert current["snapshot"] == prior["snapshot"] and current["trade_status"] == "unknown"
    assert not current["today_close_pending"] and daily.await_count == 1
    assert current["latest_settled_trade_date"] is None and current["today_is_trade_day"] is None


@pytest.mark.parametrize(("raw", "stale", "expected", "precision", "state"), [
    ("2026-11-10 14:20:01", False, "2026-11-10T14:20:01+08:00", "timestamp", "snapshot"),
    ("20261110", False, "2026-11-10", "date", "snapshot"),
    (None, False, None, None, "unavailable"),
    ("2026-11-09 15:00:00", True, "2026-11-09T15:00:00+08:00", "timestamp", "stale"),
    ("2026-11-11 15:00:00", False, None, None, "unavailable"),
])
def test_quote_time_precision_is_independent_of_observation_time(raw, stale, expected, precision, state):
    fetched = clock(10, 16).astimezone(timezone.utc).isoformat()
    result = QuoteResult({"symbol": "600519", "price": 0, "trade_time": raw, "fetched_at": fetched, "trade_status": "suspended"},
                         "sina", stale=stale, cached=stale)
    presentation = quote_presentation(result, "CN", "600519", now=clock(10, 17))
    assert (presentation.as_of, presentation.time_precision, presentation.data_state) == (expected, precision, state)
    if state != "unavailable":
        assert (presentation.trade_time, presentation.observed_at, presentation.trade_status) == (raw, fetched, "suspended")
