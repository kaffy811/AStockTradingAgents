"""Market-only admission/replay. Does not admit financial-report facts.

Caller must obtain the canonical security from the existing master resolver.
Null publication/availability times mean unknown, never inferred from fetch time.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.kline_interval import read_close_interval
from app.services.market_data_provenance import quote_freshness, source_identifier, validate_chat_quote, validate_market_data


def digest(value: dict[str, Any]) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class MarketFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    evidence_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    entity_id: str = Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")
    field: Literal["price", "change_pct", "start_close", "end_close", "period_change_pct"]
    value: Decimal = Field(allow_inf_nan=False, gt=Decimal("-1e14"), lt=Decimal("1e14"))
    unit: Literal["CNY", "percent"]
    period: date
    observed_at: AwareDatetime
    published_at: AwareDatetime | None = None
    available_at: AwareDatetime | None = None
    source_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    quality_status: Literal["snapshot", "cached", "stale", "historical_close"]
    price_basis: Literal["not_applicable", "unknown", "requested_qfq", "requested_hfq", "unadjusted"]
    adjustment_version: str | None = Field(default=None, max_length=128)
    formula: Literal["(end_close/start_close-1)*100;round=0.01"] | None = None
    input_ids: tuple[str, ...] = Field(default=(), max_length=2)

    @field_validator("value", mode="before")
    @classmethod
    def numeric_literal(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)) or len(str(value)) > 40:
            raise ValueError("MARKET_EVIDENCE_NUMBER_INVALID")
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", str(value)):
            raise ValueError("MARKET_EVIDENCE_NUMBER_INVALID")
        return value

    @model_validator(mode="after")
    def field_contract(self) -> MarketFact:
        price = self.field in {"price", "start_close", "end_close"}
        if price and (not -8 <= self.value.adjusted() <= 13 or len(format(self.value, "f").partition(".")[2].rstrip("0")) > 8):
            raise ValueError("MARKET_EVIDENCE_PRECISION_INVALID")
        if self.field == "change_pct" and self.value < -100:
            raise ValueError("MARKET_EVIDENCE_IMPOSSIBLE_RETURN")
        if (self.unit != ("CNY" if price else "percent") or (price and self.value <= 0)
                or self.period != self.observed_at.astimezone(ZoneInfo("Asia/Shanghai")).date()):
            raise ValueError("MARKET_EVIDENCE_FIELD_MISMATCH")
        if (self.field == "period_change_pct") != bool(self.formula and len(self.input_ids) == 2):
            raise ValueError("MARKET_EVIDENCE_FORMULA_MISMATCH")
        if self.field != "period_change_pct" and (self.formula or self.input_ids):
            raise ValueError("MARKET_EVIDENCE_FORMULA_MISMATCH")
        if digest(self.model_dump(mode="json", exclude={"evidence_id"})) != self.evidence_id:
            raise ValueError("MARKET_EVIDENCE_HASH_MISMATCH")
        return self


def _fact(**values: Any) -> MarketFact:
    # Complete defaults before hashing to make replay serialization stable.
    values = {"published_at": None, "available_at": None, "adjustment_version": None,
              "formula": None, "input_ids": [], **values}
    values["value"] = format(Decimal(str(values["value"])), "f")
    values["period"] = values["observed_at"].astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
    for key in ("observed_at", "published_at", "available_at"):
        if isinstance(values.get(key), datetime):
            values[key] = values[key].astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return MarketFact(evidence_id=digest(values), **values)


class MarketEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    entity_id: str = Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")
    captured_at: AwareDatetime
    facts: tuple[MarketFact, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def replay_contract(self) -> MarketEvidence:
        rows = {row.evidence_id: row for row in self.facts}
        if len(rows) != len(self.facts):
            raise ValueError("MARKET_EVIDENCE_DUPLICATE")
        for row in self.facts:
            if row.entity_id != self.entity_id or any(stamp > self.captured_at for stamp in (
                row.observed_at, row.published_at, row.available_at,
            ) if stamp is not None):
                raise ValueError("MARKET_EVIDENCE_SCOPE_OR_TIME_MISMATCH")
            if row.formula:
                first, last = (rows.get(identifier) for identifier in row.input_ids)
                if (first is None or last is None or first.field != "start_close" or last.field != "end_close"
                        or not first.observed_at < last.observed_at == row.observed_at
                        or len({first.source_id, last.source_id, row.source_id}) != 1
                        or len({first.price_basis, last.price_basis, row.price_basis}) != 1
                        or len({first.adjustment_version, last.adjustment_version, row.adjustment_version}) != 1
                        or ((last.value / first.value - 1) * 100).quantize(Decimal("0.01")) != row.value):
                    raise ValueError("MARKET_EVIDENCE_CALCULATION_MISMATCH")
        return self


def admit_quote(data: dict[str, Any], entity_id: str, cutoff: datetime) -> MarketEvidence:
    symbol = entity_id.partition(".")[0]
    source = source_identifier(data.get("provider"))
    if not source or source in {"existing_service", "stock_data_service"}:
        raise ValueError("MARKET_EVIDENCE_SOURCE_MISSING")
    checked = validate_chat_quote("CN", symbol, data, ts_code=entity_id, cutoff=cutoff)
    published = None
    if data.get('published_at') is not None:
        try:
            published = datetime.fromisoformat(data['published_at'])
        except (ValueError, TypeError) as exc:
            raise ValueError('MARKET_EVIDENCE_PUBLICATION_INVALID') from exc
        if published.utcoffset() is None or published > cutoff:
            raise ValueError('MARKET_EVIDENCE_PUBLICATION_INVALID')
    facts = []
    for field, value, unit in (("price", checked.price, "CNY"), ("change_pct", checked.change_pct, "percent")):
        if value is not None and not (field == "change_pct" and value < -100):
            facts.append(_fact(entity_id=entity_id, field=field, value=value, unit=unit,
                               observed_at=checked.observed_at, available_at=checked.available_at, published_at=published,
                               source_id=source, quality_status=quote_freshness(data), price_basis="not_applicable"))
    return MarketEvidence(entity_id=entity_id, captured_at=cutoff, facts=tuple(facts))


def canonical_quote(data: dict[str, Any], evidence: MarketEvidence) -> dict[str, Any]:
    """Only admitted numbers may reach text/cards, including partial fields."""
    values = {row.field: row.value for row in evidence.facts}
    change = values.get('change_pct')
    return {**data, 'price': format(values['price'], 'f') if 'price' in values else '—',
            'change_pct': f'{change:+.2f}%' if change is not None else '—',
            'change_dir': 'unknown' if change is None else 'up' if change > 0 else 'down' if change < 0 else 'flat'}


def admit_interval(data: dict[str, Any], entity_id: str, cutoff: datetime) -> MarketEvidence:
    interval = read_close_interval(data, "CN")
    source = source_identifier(data.get("provider"))
    if not interval or not source or data.get("ts_code") != entity_id or data.get("market") != "CN":
        raise ValueError("MARKET_INTERVAL_EVIDENCE_MISSING")
    _, _, available = validate_market_data("CN", entity_id[:6], data, ts_code=entity_id, cutoff=cutoff, series=True, require_observed=True)
    basis = {"qfq": "requested_qfq", "hfq": "requested_hfq", "none": "unadjusted", "": "unadjusted"}.get(
        data.get("adjustment_requested"), "unknown",
    )
    common = dict(entity_id=entity_id, unit="CNY", source_id=source, quality_status="historical_close",
                  price_basis=basis, adjustment_version=data.get("adjustment_version"), available_at=available)
    first = _fact(**common, field="start_close", value=interval.start_close, observed_at=interval.start_at)
    last = _fact(**common, field="end_close", value=interval.end_close, observed_at=interval.end_at)
    result = _fact(**{**common, "unit": "percent"}, field="period_change_pct", value=interval.change_pct,
                   observed_at=interval.end_at, formula="(end_close/start_close-1)*100;round=0.01",
                   input_ids=[first.evidence_id, last.evidence_id])
    return MarketEvidence(entity_id=entity_id, captured_at=cutoff, facts=(first, last, result))


def combine_market_evidence(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate at publication; bind one canonical security and no silent drops."""
    if not 1 <= len(rows) <= 2:
        raise ValueError("MARKET_EVIDENCE_BUNDLE_LIMIT")
    bundles = [MarketEvidence.model_validate(row) for row in rows]
    if any(row.captured_at > datetime.now(timezone.utc) for row in bundles):
        raise ValueError("MARKET_EVIDENCE_FUTURE_CAPTURE")
    if len({row.entity_id for row in bundles}) != 1:
        raise ValueError("MARKET_EVIDENCE_SECURITY_MISMATCH")
    return [row.model_dump(mode="json") for row in bundles]
