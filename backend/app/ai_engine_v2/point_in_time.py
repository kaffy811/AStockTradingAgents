"""Shared evidence-boundary and publication PIT checks, by semantic type."""
from __future__ import annotations
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .claims import EvidenceItem, Task


class FactTimeError(ValueError):
    pass


def validate_fact_time(fact: EvidenceItem, cutoff: datetime, *,
                       input_times: dict[str, str], task: Task | None = None) -> None:
    if cutoff.tzinfo is None:
        raise FactTimeError('CUTOFF_TIMEZONE_REQUIRED')
    for field in ('event_time','source_published_at','fetched_at','available_at','published_at','validated_at'):
        value = getattr(fact.time, field)
        if value is not None and datetime.fromisoformat(value.replace('Z','+00:00')) > cutoff:
            raise FactTimeError('FUTURE_EVIDENCE')
    for snapshot_id in fact.methodology.input_snapshot_ids:
        if snapshot_id not in input_times:
            raise FactTimeError('INPUT_SNAPSHOT_TIME_MISSING')
        if datetime.fromisoformat(input_times[snapshot_id].replace('Z','+00:00')) > cutoff:
            raise FactTimeError('FUTURE_INPUT_SNAPSHOT')
    latest = cutoff.astimezone(ZoneInfo('Asia/Shanghai')).date()
    if date.fromisoformat(fact.time.trade_date) > latest:
        raise FactTimeError('FUTURE_TRADE_DATE')
    if fact.kind != 'quant_fact':
        # Future scheduled dates use planned_event_date, never trade_date.
        return
    window = fact.methodology
    for value in (window.window_start,window.window_end,window.adjustment_anchor):
        if value is not None and date.fromisoformat(value) > latest:
            raise FactTimeError('FUTURE_COMPUTATION_DATE')
    if window.window_start and (not window.window_end or window.window_start > window.window_end):
        raise FactTimeError('WINDOW_REVERSED')
    if task is None:
        return
    horizon = task.horizon
    if any(value is not None and date.fromisoformat(value)>latest for value in (horizon.start,horizon.end)):
        raise FactTimeError('FUTURE_TASK_WINDOW')
    if task.subtype=='rank' and fact.unit=='ratio' and fact.metric_id != task.metric_id:
        raise FactTimeError('TASK_METRIC_MISMATCH')
    is_requested_metric = task.metric_id is not None and fact.metric_id == task.metric_id
    if is_requested_metric and horizon.basis in {'trading_sessions','calendar_days','explicit_range'}:
        if not horizon.start or not horizon.end or not window.window_start or not window.window_end:
            raise FactTimeError('UNRESOLVED_TASK_WINDOW')
        if (window.window_start,window.window_end) != (horizon.start,horizon.end):
            raise FactTimeError('TASK_WINDOW_MISMATCH')
    if task.subtype == 'quote' and horizon.basis == 'explicit_range':
        if not horizon.start <= fact.time.trade_date <= horizon.end:
            raise FactTimeError('TASK_WINDOW_MISMATCH')
