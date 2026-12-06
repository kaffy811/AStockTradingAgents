"""P1 whitelist AST and deterministic execution; no eval, SQL or model code."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_FLOOR
import re
from typing import Literal
from uuid import UUID

from pydantic import Field

from .contracts import StrictModel
from .factors import positive_pe


class Filter(StrictModel):
    factor: Literal['return_20d', 'pe_ttm', 'close_above_ma20', 'large_order_net_5d']
    operator: Literal['gt', 'ge', 'lt', 'le']
    value: str = Field(pattern=r'^-?(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)


class ScreenDSL(StrictModel):
    schema_version: Literal['screen_dsl.v2'] = 'screen_dsl.v2'
    snapshot_id: UUID
    universe_version: str = Field(min_length=1, max_length=128)
    filters: tuple[Filter, ...] = Field(min_length=1, max_length=10)


def parse_preview(query: str) -> dict:
    """Limited deterministic preview. Never silently drops unknown conditions."""
    text = query.strip()
    if re.fullmatch(r'近?20(?:个交易日|交易日|天)涨幅(?:大于|超过)([0-9]+(?:\.[0-9]+)?)[%％]', text):
        number = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*[%％]$', text)[1]
        return {'filters': [{'factor': 'return_20d', 'operator': 'gt',
                              'value': str(Decimal(number)/100)}],
                'needs_confirmation': True, 'unresolved': [], 'window_basis': 'trading_sessions'}
    return {'filters': [], 'needs_confirmation': True, 'unresolved': [query],
            'reason_code': 'UNSUPPORTED_OR_AMBIGUOUS_CONDITION'}


def execute_screen(dsl: ScreenDSL, rows: list[dict], *, published_snapshot: UUID,
                   universe_version: str, confirmed: bool) -> dict:
    if not confirmed:
        raise ValueError('SCREEN_CONFIRMATION_REQUIRED')
    if dsl.snapshot_id != published_snapshot or dsl.universe_version != universe_version:
        raise ValueError('SCREEN_SNAPSHOT_MISMATCH')
    matches, excluded = [], []
    for row in rows:
        reasons = []
        for condition in dsl.filters:
            raw = row.get(condition.factor)
            try:
                value = positive_pe(raw) if condition.factor == 'pe_ttm' else Decimal(str(raw)) if not isinstance(raw, bool) else None
            except (InvalidOperation, ValueError):
                value = None
            if value is None or not value.is_finite():
                reasons.append(f'{condition.factor}:MISSING_OR_NOT_APPLICABLE')
                continue
            threshold = Decimal(condition.value)
            qualifies = {'gt': value > threshold, 'ge': value >= threshold,
                         'lt': value < threshold, 'le': value <= threshold}[condition.operator]
            if not qualifies:
                reasons.append(f'{condition.factor}:CONDITION_NOT_MET')
        if reasons:
            excluded.append({'entity_id': row['entity_id'], 'reasons': reasons})
        else:
            matches.append(row['entity_id'])
    return {'snapshot_id': str(published_snapshot), 'matches': matches, 'excluded': excluded}


def simulate_risk(*, capital: Decimal, risk_fraction: Decimal, entry: Decimal,
                  invalidation: Decimal, max_weight: Decimal, fixed_cost: Decimal,
                  per_share_cost: Decimal, min_quantity: int, quantity_step: int,
                  rule_version: str) -> dict:
    """Long cash-stock stress scenario, NOT a trading instruction/guarantee.

    Rule/fee/slippage values MUST be supplied by an admitted dated rule adapter.
    Not suitable for leverage, options, shorts or all-or-nothing entry fills.
    """
    values = (capital, risk_fraction, entry, invalidation, max_weight, fixed_cost, per_share_cost)
    if (not all(isinstance(v, Decimal) and v.is_finite() for v in values) or
            not 0 < invalidation < entry or capital <= 0 or
            not 0 < risk_fraction <= 1 or not 0 < max_weight <= 1 or
            fixed_cost < 0 or per_share_cost < 0 or not rule_version or
            type(min_quantity) is not int or type(quantity_step) is not int or
            min_quantity <= 0 or quantity_step <= 0):
        raise ValueError('RISK_PARAMETERS_INVALID')
    budget = capital * risk_fraction
    scenario_per_share = entry - invalidation + per_share_cost
    by_risk = max(Decimal(0), (budget-fixed_cost)/scenario_per_share)
    by_cash = max(Decimal(0), (capital-fixed_cost)/(entry+per_share_cost))
    by_weight = capital*max_weight/entry
    quantity = int(min(by_risk, by_cash, by_weight).to_integral_value(rounding=ROUND_FLOOR))
    quantity = (min_quantity + ((quantity-min_quantity)//quantity_step)*quantity_step
                if quantity >= min_quantity else 0)
    loss = quantity*scenario_per_share + fixed_cost if quantity else Decimal(0)
    return {'quantity': quantity, 'scenario_loss': str(loss), 'risk_budget': str(budget),
            'executable': quantity > 0, 'rule_version': rule_version,
            'limitation': '价格跳空、流动性和成交偏差可能使实际损失超过此情景。'}
