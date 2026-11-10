"""Checks shared by market-data adapters and the Chat fact catalog."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.services.research_availability import availability_timestamp
from app.services.security_entity_resolver import infer_exchange, normalize_symbol_for_market, ts_code_for

# These CN quote adapters serve the local A-share counters. HK quotes need
# an explicit currency because a market alone does not identify a counter's unit.
_CN_A_SHARE_QUOTE_PROVIDERS = {"eastmoney", "sina", "tencent"}
_REQUEST_SCOPED_SERIES = {"eastmoney_kline", "tencent_kline", "akshare", "yfinance"}
_SUPPORTED_CURRENCIES = {"CN": {"CNY"}, "HK": {"HKD", "CNY", "USD"}, "US": {"USD"}}
_QUOTE_DATE = re.compile(r"\d{4}(?:-\d{2}-\d{2}|\d{4})")


class MarketDataProvenanceError(ValueError):
    pass


def source_identifier(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", value) else None


def validate_market_data(
    market: str,
    symbol: str,
    data: dict[str, Any],
    *,
    ts_code: str | None = None,
    cutoff: datetime | None = None,
    series: bool = False,
    require_observed: bool = False,
    display_dates: bool = False,
) -> tuple[str | None, datetime | None, datetime | None]:
    """Validate every supplied identity, unit, and availability field.

    An absent source symbol is supported for request-scoped series whose
    provider wrapper is known. A quote needs an identity from its adapter.
    """
    cutoff = cutoff or datetime.now(timezone.utc)
    expected_code = ts_code or ts_code_for(market, symbol)
    expected_symbol = normalize_symbol_for_market(market, symbol)
    provider = source_identifier(data.get("provider") or data.get("source"))
    original = data.get("raw")
    rows = (data, original) if isinstance(original, dict) else (data,)
    has_source_identity = False
    currencies: set[str] = set()
    observed: datetime | None = None
    available: datetime | None = None
    for row in rows:
        source_market = row.get("market")
        if source_market and str(source_market).upper() != market:
            raise MarketDataProvenanceError("MARKET_DATA_SECURITY_MISMATCH")
        source_exchange = row.get("exchange")
        if market == "CN" and source_exchange:
            suffix = {"SSE": "SH", "SZSE": "SZ", "BSE": "BJ"}.get(
                str(source_exchange).upper(), str(source_exchange).upper()
            )
            if not expected_code.endswith(f".{suffix}"):
                raise MarketDataProvenanceError("MARKET_DATA_SECURITY_MISMATCH")
        for key in ("source_symbol", "symbol", "ts_code", "source_ts_code"):
            identity = row.get(key)
            if not identity:
                continue
            code = str(identity).strip().upper()
            if key.endswith("ts_code"):
                matches = code == expected_code
            elif "." in code and market in {"CN", "HK"}:
                matches = code == expected_code
            else:
                matches = normalize_symbol_for_market(market, code) == expected_symbol
            if not matches:
                raise MarketDataProvenanceError("MARKET_DATA_SECURITY_MISMATCH")
            if not isinstance(original, dict) or row is original or key.startswith("source_"):
                has_source_identity = True
        if row.get("currency"):
            currencies.add(str(row["currency"]).strip().upper())
        for key in ("as_of", "trade_date", "trade_time", "date", "observed_at", "available_at", "revision_available_at"):
            value = row.get(key)
            if value in (None, ""):
                continue
            stamp = availability_timestamp(value, market)
            if (display_dates and stamp is not None and isinstance(value, str) and _QUOTE_DATE.fullmatch(value.strip())
                    and key in {"as_of", "trade_date", "trade_time", "date"}):
                zone = ZoneInfo("Asia/Hong_Kong" if market == "HK" else "Asia/Shanghai")
                stamp = stamp.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
            if stamp is None or stamp > cutoff:
                raise MarketDataProvenanceError("MARKET_DATA_TIME_UNAVAILABLE")
            if key in ("available_at", "revision_available_at"):
                available = max(available, stamp) if available is not None else stamp
            elif observed is None or stamp > observed:
                observed = stamp

    if not has_source_identity and not (series and provider in _REQUEST_SCOPED_SERIES):
        raise MarketDataProvenanceError("MARKET_DATA_IDENTITY_UNAVAILABLE")
    if len(currencies) > 1 or not currencies.issubset(_SUPPORTED_CURRENCIES.get(market, set())):
        raise MarketDataProvenanceError("MARKET_DATA_CURRENCY_MISMATCH")
    currency = next(iter(currencies), None)
    if (
        currency is None and market == "CN" and provider in _CN_A_SHARE_QUOTE_PROVIDERS
        and not symbol.startswith(("200", "900")) and infer_exchange(market, symbol)
    ):
        currency = "CNY"
    if require_observed and observed is None:
        raise MarketDataProvenanceError("MARKET_DATA_OBSERVATION_UNAVAILABLE")
    return currency, observed, available


def validate_display_quote(market: str, symbol: str, data: dict, *, cutoff: datetime) -> None:
    """A UI quote requires a usable value, source identity, currency and observation."""
    currency, _, _ = validate_market_data(
        market, symbol, data, cutoff=cutoff, require_observed=True, display_dates=True,
    )
    provider = data.get("provider")
    if currency is None and not (market == "HK" and provider in {"tencent_hk", "akshare"}):
        raise MarketDataProvenanceError("MARKET_DATA_CURRENCY_UNAVAILABLE")
    has_value = False
    for field in ("price", "change_pct"):
        raw = data.get(field)
        if raw is None:
            continue
        # The display contract permits an explicit zero; research facts retain stricter rules.
        value = _quote_decimal(raw, display=True)
        if value is None or (field == "price" and value < 0):
            raise MarketDataProvenanceError("MARKET_DATA_VALUES_UNAVAILABLE")
        has_value = True
    if not has_value:
        raise MarketDataProvenanceError("MARKET_DATA_VALUES_UNAVAILABLE")


@dataclass(frozen=True)
class ValidatedChatQuote:
    currency: str
    observed_at: datetime
    available_at: datetime | None
    price: Decimal | None
    change_pct: Decimal | None


def _quote_decimal(raw: object, *, percent: bool = False, display: bool = False) -> Decimal | None:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float, Decimal)):
        return None
    try:
        literal = str(raw).strip()
    except ValueError:
        return None
    if percent and literal.endswith(("%", "％")):
        literal = literal[:-1].rstrip()
    if len(literal) > 40 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", literal):
        return None
    try:
        number = Decimal(literal)
    except InvalidOperation:
        return None
    # Stay within the precision that can be published in the fact catalog.
    if number.copy_abs() >= Decimal("1e14"):
        return None
    if display:
        return number
    if percent:
        rounded = number.quantize(Decimal("0.01"))
        if rounded.copy_abs() >= Decimal("1e14"):
            return None
        return rounded if rounded else rounded.copy_abs()
    if number <= 0 or number.adjusted() < -8:
        return None
    decimals = format(number, "f").partition(".")[2].rstrip("0")
    return number if len(decimals) <= 8 else None


def validate_chat_quote(
    market: str, symbol: str, data: dict[str, Any], *, cutoff: datetime, ts_code: str | None = None,
) -> ValidatedChatQuote:
    currency, observed, available = validate_market_data(
        market, symbol, data, ts_code=ts_code, cutoff=cutoff, require_observed=True,
    )
    if currency is None:
        raise MarketDataProvenanceError("MARKET_DATA_CURRENCY_UNAVAILABLE")
    if observed is None:
        raise MarketDataProvenanceError("MARKET_DATA_OBSERVATION_UNAVAILABLE")
    price = data.get("current_price")
    change_pct = data.get("pct_change")
    price = _quote_decimal(data.get("price") if price is None else price)
    change_pct = _quote_decimal(data.get("change_pct") if change_pct is None else change_pct, percent=True)
    if price is None and change_pct is None:
        raise MarketDataProvenanceError("MARKET_DATA_VALUES_UNAVAILABLE")
    return ValidatedChatQuote(currency, observed, available, price, change_pct)


def quote_freshness(data: dict) -> str:
    raw = data.get("raw")
    source = raw if isinstance(raw, dict) else data
    if data.get("stale") is True or source.get("stale") is True:
        return "stale"
    if data.get("cached") is True or source.get("cached") is True:
        return "cached"
    return "snapshot"


QUOTE_LABELS = {"stale": "过期缓存报价", "cached": "缓存报价", "snapshot": "报价快照"}


def format_quote_snapshot(data: dict | None) -> str:
    """Render dated quotes consistently across the Chat answer templates."""
    if not data:
        return ""
    observed = availability_timestamp(data.get("as_of"), data.get("market"))
    if observed is None or observed > datetime.now(timezone.utc):
        return ""
    price = data.get("price")
    currency = data.get("currency")
    parts = []
    if price not in (None, "—", "") and currency in {"CNY", "HKD", "USD"}:
        parts.append(f"{price} {currency}")
    change = data.get("change_pct")
    if change not in (None, "—", ""):
        parts.append(f"涨跌幅 {change}")
    if not parts:
        return ""
    return f"{QUOTE_LABELS[quote_freshness(data)]}（观察时间 {observed.isoformat()}） · " + "，".join(parts)
