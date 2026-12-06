"""Calendar-left-joined factors. Missing sessions never compress the window."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import logging
from typing import Any

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)
FACTOR_VERSION = 'aligned_eod_v2.0'


@dataclass(frozen=True)
class FactorValue:
    value: Decimal | None
    reason: str | None
    required_bars: int
    actual_bars: int
    factor_version: str = FACTOR_VERSION


def align_bars(calendar: pd.DataFrame, bars: pd.DataFrame, *, as_of: pd.Timestamp,
               adjustment_version: str) -> pd.DataFrame:
    """Inputs are one verified instrument, one source revision, one adjustment.

    Calendar contains only exchange-open sessions; security suspension is an
    explicit row status. Neither forward fill nor zero fill is permitted here.
    """
    if as_of.tzinfo is None:
        raise ValueError('AS_OF_TIMEZONE_REQUIRED')
    required = {'trade_date', 'open', 'high', 'low', 'close', 'volume',
                'available_time', 'adjustment_version', 'row_status'}
    if not required <= set(bars.columns) or 'trade_date' not in calendar:
        raise ValueError('BAR_SCHEMA_INVALID')
    left, right = calendar[['trade_date']].copy(), bars.copy()
    for frame in (left, right):
        frame['trade_date'] = pd.to_datetime(frame['trade_date'], errors='raise').dt.normalize()
        if frame['trade_date'].duplicated().any():
            raise ValueError('DUPLICATE_SESSION')
    if not set(right.trade_date) <= set(left.trade_date):
        raise ValueError('BAR_OUTSIDE_CALENDAR')
    if (left.trade_date.dt.date > as_of.tz_convert('Asia/Shanghai').date()).any():
        raise ValueError('FUTURE_CALENDAR_SESSION')
    if any(pd.Timestamp(value).tzinfo is None for value in right.available_time if pd.notna(value)):
        raise ValueError('SOURCE_TIMEZONE_REQUIRED')
    times = pd.to_datetime(right.available_time, utc=True, errors='coerce')
    if times.isna().any() or (times > as_of).any():
        raise ValueError('BAR_NOT_AVAILABLE_AS_OF')
    if not (right.adjustment_version == adjustment_version).all():
        raise ValueError('ADJUSTMENT_VERSION_MISMATCH')
    result = left.sort_values('trade_date').merge(right, on='trade_date', how='left', validate='one_to_one')
    numeric = ['open', 'high', 'low', 'close', 'volume']
    for col in numeric:
        result[col] = pd.to_numeric(result[col].map(lambda value: np.nan if isinstance(value, (bool, np.bool_)) else value), errors='coerce')
    valid = np.isfinite(result[numeric]).all(axis=1)
    valid &= (result[['open', 'high', 'low', 'close']] > 0).all(axis=1)
    valid &= result.volume.ge(0) & result.high.ge(result[['open', 'close', 'low']].max(axis=1))
    valid &= result.low.le(result[['open', 'close', 'high']].min(axis=1))
    valid &= result.row_status.eq('complete')
    result['valid_row'] = valid
    result['quality_reason'] = np.where(valid, None, np.where(result.row_status.eq('suspended'), 'SUSPENDED', 'MISSING_OR_INVALID_BAR'))
    # Preserve the entire calendar row, including the missing date and reason.
    result.loc[~valid, numeric] = np.nan
    log.debug('Aligned factor rows=%d invalid=%d', len(result), int((~valid).sum()))
    return result


def compute_factor(aligned: pd.DataFrame, *, kind: str, sessions: int) -> FactorValue:
    if sessions < 1 or kind not in {'ma', 'return', 'volatility'}:
        raise ValueError('FACTOR_REQUEST_INVALID')
    count = sessions if kind == 'ma' else sessions + 1
    window = aligned.tail(count)
    actual = int(window.valid_row.sum())
    if len(window) != count or not window.valid_row.all():
        return FactorValue(None, 'INSUFFICIENT_CONTIGUOUS_BARS', count, actual)
    close = window.close.astype(float)
    if kind == 'ma':
        value = Decimal(str(close.mean()))
    elif kind == 'return':
        value = Decimal(str(close.iloc[-1])) / Decimal(str(close.iloc[0])) - 1
    else:
        if sessions < 2:
            raise ValueError('VOLATILITY_WINDOW_TOO_SHORT')
        value = Decimal(str(np.log(close.to_numpy()[1:] / close.to_numpy()[:-1]).std(ddof=1) * np.sqrt(252)))
    return FactorValue(value, None, count, actual)


def positive_pe(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        pe = Decimal(str(value))
        return pe if pe.is_finite() and pe > 0 else None
    except (InvalidOperation, ValueError):
        return None


def large_order_net_cny(*, buy_lg: Decimal, sell_lg: Decimal,
                        buy_elg: Decimal, sell_elg: Decimal) -> Decimal:
    """Tushare amounts in CNY ten-thousands; distinct from net_mf_amount."""
    values = (buy_lg, sell_lg, buy_elg, sell_elg)
    if not all(isinstance(v, Decimal) and v.is_finite() and v >= 0 for v in values):
        raise ValueError('MONEYFLOW_INPUT_INVALID')
    return ((buy_lg - sell_lg) + (buy_elg - sell_elg)) * Decimal('10000')
