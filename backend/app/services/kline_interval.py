"""Compute interval returns from two dated, strictly positive closes."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, DecimalException, InvalidOperation

from app.services.research_availability import availability_timestamp


def positive_close(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    literal = str(value)
    if len(literal) > 40:
        return None
    try:
        number = Decimal(literal)
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite() or number <= 0 or not (-8 <= number.adjusted() <= 13):
        return None
    return number


@dataclass(frozen=True)
class CloseInterval:
    start_at: datetime
    end_at: datetime
    start_close: Decimal
    end_close: Decimal

    @property
    def change_pct(self) -> Decimal:
        return ((self.end_close / self.start_close - 1) * 100).quantize(Decimal("0.01"))

    def metadata(self) -> dict[str, str]:
        return {
            "start_at": self.start_at.isoformat(), "end_at": self.end_at.isoformat(),
            "start_close": format(self.start_close, "f"), "end_close": format(self.end_close, "f"),
        }


def make_close_interval(
    start_at: datetime | None, start_value: object, end_at: datetime | None, end_value: object,
) -> CloseInterval | None:
    if start_at is None or end_at is None or start_at >= end_at:
        return None
    start_close = positive_close(start_value)
    end_close = positive_close(end_value)
    if start_close is None or end_close is None:
        return None
    return CloseInterval(start_at, end_at, start_close, end_close)


def read_close_interval(data: dict, market: str) -> CloseInterval | None:
    raw = data.get("close_interval")
    if not isinstance(raw, dict):
        return None
    interval = make_close_interval(
        availability_timestamp(raw.get("start_at"), market), raw.get("start_close"),
        availability_timestamp(raw.get("end_at"), market), raw.get("end_close"),
    )
    if interval is None or interval.end_at != availability_timestamp(data.get("as_of"), market):
        return None
    try:
        if Decimal(str(data.get("period_change_pct"))) != interval.change_pct:
            return None
    except DecimalException:
        return None
    return interval
