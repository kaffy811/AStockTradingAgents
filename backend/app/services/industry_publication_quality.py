"""Deterministic admission for recorded industry inputs; no network or model.

Inputs are supplied by a trusted data task, never by a chat or RAG passage.
Completeness references must come from the task's verified private archive.
The live provider/probe that establishes those references is a separate gate.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json
import re
from typing import Any, Literal, Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.services.chat_industry_ranking import MARKET_ZONE, EOD_READY_TIME, constituent_version
from app.services.shared_daily import DAILY_UNITS, PILOT_INDUSTRIES

DATASET = 'sw2021_l1_pilot_eod_v2'
POLICY = 'observed_target_day_all_valid_members_v2'
CALCULATION = 'decimal_equal_weight_8dp_change_0p01_pct_0p03_v2'
L1 = {code: name for code, (level, name) in PILOT_INDUSTRIES.items() if level == 1}
HASH = r'^[a-f0-9]{64}$'


def digest(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class SourceEvidence(Contract):
    observed_at: AwareDatetime
    payload_sha256: str = Field(pattern=HASH)
    completeness: Literal['verified', 'unknown', 'truncated']
    verification_ref: str | None = Field(default=None, pattern=HASH)
    raw_ref: str = Field(min_length=1, max_length=256)


class MembershipEvidence(Contract):
    source: SourceEvidence
    # Only a target-day recording is admitted in this first implementation.
    # is_new=Y alone is insufficient for historical membership reconstruction.
    period_basis: Literal['target_day_recording']
    rows: list[dict[str, Any]] = Field(max_length=2000)


class RecordedInputs(Contract):
    dataset_key: Literal['sw2021_l1_pilot_eod_v2'] = DATASET
    trade_date: date
    classification_version: Literal['SW2021'] = 'SW2021'
    classification_ref: str = Field(pattern=HASH)
    archive_bundle_ref: str | None = Field(default=None, pattern=HASH)
    calendar_source: SourceEvidence
    calendar_row: dict[str, Any]
    membership: dict[str, MembershipEvidence]
    membership_source_failures: dict[str, Annotated[str, Field(pattern=r'^[a-z_]{1,64}$')]] = Field(default_factory=dict, max_length=9)
    quote_source: SourceEvidence
    quote_rows: list[dict[str, Any]] = Field(min_length=1, max_length=5999)
    # Explicitly verified master universe, not an inferred code prefix.
    security_master_codes: list[str] = Field(min_length=1, max_length=20000)
    security_master_ref: str = Field(pattern=HASH)


class QualityRejected(ValueError):
    def __init__(self, code: str, report: dict[str, Any]) -> None:
        super().__init__(code)
        self.code = code
        self.report = report


def number(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)) or len(str(value)) > 40:
        raise ValueError('QUOTE_NUMERIC_INVALID')
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('QUOTE_NUMERIC_INVALID') from exc
    if (not result.is_finite() or abs(result) >= Decimal('1e18')
            or result.as_tuple().exponent < -8 or result != 0 and result.adjusted() < -8):
        raise ValueError('QUOTE_NUMERIC_INVALID')
    return result


def decimal_text(value: Decimal) -> str:
    result = format(value, 'f')
    result = result.rstrip('0').rstrip('.') if '.' in result else result
    return '0' if value == 0 else result


def normalize_quotes(rows: list[dict[str, Any]], day: date, universe: set[str]) -> tuple[dict, dict]:
    quotes, excluded, seen = {}, {}, set()
    for row in rows:
        code = row.get('ts_code')
        if (not isinstance(code, str) or code not in universe or code in seen
                or not re.fullmatch(r'[0-9]{6}\.(SH|SZ|BJ)', code)
                or row.get('trade_date') != day.strftime('%Y%m%d')):
            raise ValueError('QUOTE_IDENTITY_DATE_OR_DUPLICATE')
        seen.add(code)
        if set(row) != {'ts_code', 'trade_date', *DAILY_UNITS}:
            excluded[code] = 'QUOTE_SCHEMA_INVALID'
            continue
        try:
            q = {key: number(row[key]) for key in DAILY_UNITS}
            if (min(q[key] for key in ('open', 'high', 'low', 'close', 'pre_close', 'vol', 'amount')) <= 0
                    or q['low'] > min(q['open'], q['close'])
                    or q['high'] < max(q['open'], q['close'])
                    or q['low'] > q['high']):
                raise ValueError('QUOTE_NUMERIC_INVALID')
            with localcontext() as ctx:
                ctx.prec = 40
                if (abs((q['close'] / q['pre_close'] - 1) * 100 - q['pct_chg']) > Decimal('0.03')
                        or abs(q['close'] - q['pre_close'] - q['change']) > Decimal('0.01')):
                    raise ValueError('QUOTE_NUMERIC_INCONSISTENT')
            quotes[code] = {key: decimal_text(value) for key, value in q.items()}
        except ValueError as exc:
            excluded[code] = str(exc)
    return quotes, excluded


def _verified(source: SourceEvidence, cutoff: datetime) -> bool:
    return (source.completeness == 'verified' and source.verification_ref is not None
            and source.observed_at <= cutoff)


def validate_and_aggregate(inputs: RecordedInputs, cutoff: datetime) -> dict[str, Any]:
    """One sample set is used for BOTH coverage and industry statistics.

    ST names remain in the denominator and numerator when the row is valid.
    Hot-stock scores/filters never participate in this computation.
    """
    if cutoff.utcoffset() is None:
        raise ValueError('AWARE_VALIDATION_TIME_REQUIRED')
    report: dict[str, Any] = {'target_count': len(L1), 'verified_count': 0,
                              'failed_industries': {}, 'coverage_by_industry': {}}
    if set(inputs.membership_source_failures) - set(L1):
        raise QualityRejected('MEMBERSHIP_FAILURE_SCOPE_INVALID', report)
    if inputs.membership_source_failures:
        report['source_failures'] = inputs.membership_source_failures
    calendar = inputs.calendar_row
    if (not _verified(inputs.calendar_source, cutoff)
            or calendar != {'exchange': 'SSE', 'cal_date': inputs.trade_date.strftime('%Y%m%d'), 'is_open': 1}
            or type(calendar.get('is_open')) is not int
            or cutoff < datetime.combine(inputs.trade_date, EOD_READY_TIME, MARKET_ZONE)):
        raise QualityRejected('CALENDAR_UNVERIFIED', report)
    if (not _verified(inputs.quote_source, cutoff)
            or inputs.quote_source.observed_at < datetime.combine(inputs.trade_date, EOD_READY_TIME, MARKET_ZONE)):
        raise QualityRejected('QUOTE_COMPLETENESS_UNVERIFIED', report)
    universe = set(inputs.security_master_codes)
    if len(universe) != len(inputs.security_master_codes) or any(not re.fullmatch(r'[0-9]{6}\.(SH|SZ|BJ)', c) for c in universe):
        raise QualityRejected('SECURITY_MASTER_INVALID', report)
    try:
        quotes, excluded = normalize_quotes(inputs.quote_rows, inputs.trade_date, universe)
    except ValueError as exc:
        raise QualityRejected(str(exc), report) from exc
    admitted: dict[str, dict] = {}
    for code, name in L1.items():
        item = inputs.membership.get(code)
        reason = ('MEMBERSHIP_SOURCE_REJECTED' if code in inputs.membership_source_failures
                  else 'MEMBERSHIP_SOURCE_UNAVAILABLE')
        members = []
        if item is not None:
            reason = 'MEMBERSHIP_UNVERIFIED'
            if (0 < len(item.rows) < 2000 and _verified(item.source, cutoff)
                    and item.source.observed_at.astimezone(MARKET_ZONE).date() == inputs.trade_date):
                try:
                    for row in item.rows:
                        symbol = row['ts_code']
                        start = datetime.strptime(row['in_date'], '%Y%m%d').date()
                        end = datetime.strptime(row['out_date'], '%Y%m%d').date() if row.get('out_date') else None
                        if (row.get('l1_code') != code + '.SI' or row.get('l1_name') != name
                                or row.get('is_new') != 'Y' or symbol not in universe
                                or start > inputs.trade_date or end is not None and end <= inputs.trade_date):
                            raise ValueError('MEMBERSHIP_EFFECTIVE_DATE_INVALID')
                        if row.get('name') is not None and not isinstance(row['name'], str):
                            raise ValueError('MEMBERSHIP_NAME_INVALID')
                        members.append({'ts_code': symbol, 'name': (row.get('name') or '')[:128],
                                        'in_date': start.isoformat(), 'out_date': end.isoformat() if end else None})
                    if len({row['ts_code'] for row in members}) != len(members):
                        raise ValueError('MEMBERSHIP_DUPLICATE')
                    admitted[code] = {'name': name, 'members': sorted(members, key=lambda row: row['ts_code']),
                                      'source': item.source.model_dump(mode='json')}
                    continue
                except (KeyError, TypeError, ValueError):
                    reason = 'MEMBERSHIP_EFFECTIVE_DATE_INVALID'
            if len(item.rows) >= 2000 or item.source.completeness == 'truncated':
                reason = 'MEMBERSHIP_TRUNCATED'
        report['failed_industries'][code] = reason
    owners: dict[str, set[str]] = {}
    for code, entry in admitted.items():
        for member in entry['members']:
            owners.setdefault(member['ts_code'], set()).add(code)
    overlapping = set().union(*(codes for codes in owners.values() if len(codes) > 1), set())
    metrics = []
    for code, entry in admitted.items():
        members = [m['ts_code'] for m in entry['members']]
        if code in overlapping:
            report['failed_industries'][code] = 'MEMBERSHIP_L1_OVERLAP'
            continue
        valid = [symbol for symbol in members if symbol in quotes]
        reasons = Counter(excluded.get(symbol, 'QUOTE_MISSING') for symbol in members if symbol not in quotes)
        with localcontext() as ctx:
            ctx.prec = 40
            ratio = Decimal(len(valid)) / len(members)
            report['coverage_by_industry'][code] = {'constituent_count': len(members),
                'sample_count': len(valid), 'ratio': decimal_text(ratio), 'excluded': dict(reasons)}
            # Cross-multiply before any display rounding (89.96% must fail).
            if len(valid) * 10 < len(members) * 9:
                report['failed_industries'][code] = 'INDUSTRY_COVERAGE_INSUFFICIENT'
                continue
            changes = [Decimal(quotes[symbol]['pct_chg']) for symbol in valid]
            average = (sum(changes) / len(valid)).quantize(Decimal('0.00000001'))
            amount = sum(Decimal(quotes[symbol]['amount']) * 1000 for symbol in valid)
        metrics.append({'industry_code': code, 'name': entry['name'],
            'avg_change_pct': decimal_text(average), 'amount_cny': decimal_text(amount),
            'up_count': sum(value > 0 for value in changes), 'sample_count': len(valid),
            'constituent_count': len(members), 'coverage_pct': round(100 * len(valid) / len(members), 1),
            'constituent_version': constituent_version(set(members))})
    metrics.sort(key=lambda row: (-Decimal(row['avg_change_pct']), -Decimal(row['amount_cny']), row['industry_code']))
    report['verified_count'] = len(metrics)
    if inputs.archive_bundle_ref is not None:
        report['source_admission'] = {'bundle_ref': inputs.archive_bundle_ref,
            'policy': 'pinned_catalogue_cross_partition_exact_daily_v1'}
    if not metrics:
        raise QualityRejected('NO_VERIFIED_L1', report)
    observed = max([inputs.calendar_source.observed_at, inputs.quote_source.observed_at]
                   + [datetime.fromisoformat(entry['source']['observed_at'].replace('Z', '+00:00'))
                      for entry in admitted.values()])
    content = {'trade_date': inputs.trade_date.isoformat(), 'dataset_key': DATASET,
        'classification_version': inputs.classification_version, 'classification_ref': inputs.classification_ref,
        'policy_version': POLICY, 'calculation_version': CALCULATION,
        'calendar': inputs.calendar_row, 'calendar_source': inputs.calendar_source.model_dump(mode='json'),
        'membership': admitted, 'quote_source': inputs.quote_source.model_dump(mode='json'),
        'quotes': quotes, 'excluded_quotes': excluded, 'units': DAILY_UNITS,
        'security_master_ref': inputs.security_master_ref, 'security_master_codes': sorted(universe)}
    if inputs.membership_source_failures:
        content['membership_source_failures'] = inputs.membership_source_failures
    if inputs.archive_bundle_ref is not None:
        content['archive_bundle_ref'] = inputs.archive_bundle_ref
    return {'dataset_key': DATASET, 'trade_date': inputs.trade_date.isoformat(),
        'input_hash': digest(content), 'output_hash': digest({'metrics': metrics, 'quality': report}),
        'observed_at': observed.isoformat(), 'inputs': content, 'metrics': metrics,
        'quality': report, 'policy_version': POLICY, 'calculation_version': CALCULATION}
