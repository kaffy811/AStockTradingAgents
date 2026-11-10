"""Additive quote metadata for the stock detail and aggregated watchlist APIs."""
from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.services.stock_data_service import QuoteResult

_ZONES = {"CN": "Asia/Shanghai", "HK": "Asia/Hong_Kong", "US": "America/New_York"}


class QuotePresentation(BaseModel):
    trade_time: str | None = None
    as_of: str | None = None
    trade_date: str | None = None
    time_precision: str | None = None
    observed_at: str | None = None
    trade_status: str = "unknown"
    data_state: str = "unavailable"


def quote_presentation(result: QuoteResult, market: str, symbol: str, *, now: datetime | None = None) -> QuotePresentation:
    if result.http_status != 200 or not result.data:
        return QuotePresentation()
    data = result.data
    cutoff = now or datetime.now(timezone.utc)
    from app.services.market_data_provenance import MarketDataProvenanceError, validate_display_quote

    try:
        validate_display_quote(market, symbol, {**data, "provider": result.provider}, cutoff=cutoff)
    except MarketDataProvenanceError:
        return QuotePresentation()
    zone = ZoneInfo(_ZONES.get(market, "UTC"))
    raw_time = data.get("trade_time")
    raw_time = raw_time if isinstance(raw_time, str) and len(raw_time) <= 64 else None
    as_of = trade_date = precision = None
    for candidate in (raw_time, data.get("as_of"), data.get("trade_date"), data.get("date"), data.get("observed_at")):
        if not isinstance(candidate, str):
            continue
        try:
            if re.fullmatch(r"[0-9]{4}-?[0-9]{2}-?[0-9]{2}", candidate):
                parsed = date.fromisoformat(candidate)
                if trade_date is None and parsed <= cutoff.astimezone(zone).date():
                    as_of = trade_date = parsed.isoformat()
                    precision = "date"
                    continue
            elif re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", candidate):
                stamp = datetime.fromisoformat(candidate)
                stamp = (stamp if stamp.tzinfo else stamp.replace(tzinfo=zone)).astimezone(zone)
                if stamp <= cutoff and (trade_date is None or trade_date == stamp.date().isoformat()):
                    as_of = stamp.isoformat()
                    trade_date = stamp.date().isoformat()
                    precision = "timestamp"
                    break
        except ValueError:
            continue
    status = data.get("trade_status")
    observed = data.get("fetched_at")
    return QuotePresentation(
        trade_time=raw_time, as_of=as_of, trade_date=trade_date, time_precision=precision,
        observed_at=observed if isinstance(observed, str) else None,
        trade_status=status if isinstance(status, str) and status in {"open", "closed", "suspended"} else "unknown",
        data_state=("stale" if result.stale else "delayed" if data.get("is_delayed") is True else "snapshot"),
    )
