"""Frozen V2 claim contracts, promoted from the reviewed reference package.

Independent of legacy evidence v2-v7. No provider or application startup imports.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

OpaqueID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
InstrumentID = Annotated[str, Field(pattern=r"^CN/(SSE|SZSE|BSE)/[0-9]{6}$")]
DecimalString = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")]
ISODate = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
UUIDString = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
UTCString = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")]
Intent = Literal["KNOWLEDGE", "MARKET", "INDUSTRY", "STOCK_DIAGNOSIS", "RANKING_QUERY", "PLAN_SIMULATION"]
Capability = Literal["knowledge", "quotes", "daily_factors", "official_events", "media_mentions", "industry_ranking", "stock_ranking", "screen_preview", "plan_simulation", "financial_factors", "report_qa", "full_report", "backtest_win_rate"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Target(StrictModel):
    kind: Literal["instrument", "industry", "concept", "market", "knowledge"]
    id: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=80)


class Horizon(StrictModel):
    basis: Literal["trading_sessions", "calendar_days", "latest_published_close", "explicit_range"]
    count: int | None = Field(ge=1, le=7560)
    start: ISODate | None
    end: ISODate | None


    @model_validator(mode="after")
    def bounds(self):
        if bool(self.start) != bool(self.end):
            raise ValueError("WINDOW_ENDPOINTS_REQUIRED")
        if self.start is not None:
            if date.fromisoformat(self.start) > date.fromisoformat(self.end):
                raise ValueError("WINDOW_REVERSED")
        if self.basis in {"trading_sessions", "calendar_days"} and self.count is None:
            raise ValueError("WINDOW_COUNT_REQUIRED")
        if self.basis == "explicit_range" and self.start is None:
            raise ValueError("WINDOW_ENDPOINTS_REQUIRED")
        return self


class Task(StrictModel):
    task_id: OpaqueID
    intent: Intent
    subtype: Literal["definition", "rule", "support", "news", "quote", "overview", "rank", "screen_preview", "simulate"]
    targets: list[Target] = Field(max_length=4)
    horizon: Horizon
    metric_id: str | None
    top_k: int | None = Field(ge=1, le=100)
    direction: Literal["asc", "desc"] | None
    required_capabilities: list[Capability] = Field(max_length=6)


class RoutePlan(StrictModel):
    schema_version: Literal["intent_plan.v2"]
    decision: Literal["execute", "clarification_needed", "safe_response", "out_of_scope"]
    tasks: list[Task] = Field(max_length=6)
    candidates: list[Target] = Field(max_length=8)
    active_symbol: InstrumentID | None
    active_scope: Literal["instrument", "industry", "concept", "market", "knowledge", "none"]
    context_revision: int = Field(ge=0)
    decision_basis: Literal["master_exact", "verified_alias", "explicit_reference", "rule", "classifier", "unresolved"]
    reason_codes: list[OpaqueID] = Field(max_length=12)

    @model_validator(mode="after")
    def state_contract(self):
        if self.active_scope != "instrument" and self.active_symbol is not None:
            raise ValueError("CONTEXT_SCOPE_LEAK")
        if self.decision == "clarification_needed" and self.active_symbol is not None:
            raise ValueError("AMBIGUITY_MUST_NOT_RETAIN_SYMBOL")
        return self


class TimeBasis(StrictModel):
    trade_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    market_timezone: Literal["Asia/Shanghai"]
    event_time: UTCString | None
    source_published_at: UTCString | None
    recording_basis: Literal['source_published', 'observed_close'] = 'source_published'
    fetched_at: UTCString
    available_at: UTCString
    published_at: UTCString
    validated_at: UTCString

    @model_validator(mode="after")
    def valid_instants(self):
        date.fromisoformat(self.trade_date)
        if self.recording_basis == 'observed_close':
            if self.event_time is not None or self.source_published_at is not None:
                raise ValueError('OBSERVED_CLOSE_MUST_NOT_INVENT_SOURCE_TIME')
        elif self.event_time is None or self.source_published_at is None:
            raise ValueError('SOURCE_TIME_REQUIRED')
        for name in ("event_time", "source_published_at", "fetched_at", "available_at", "published_at", "validated_at"):
            value = getattr(self, name)
            if value is not None:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
        return self


class MetricContext(StrictModel):
    factor_version: str
    formula_id: str | None
    source_field: str | None
    source_unit: str
    input_snapshot_ids: list[OpaqueID]
    window_start: ISODate | None
    window_end: ISODate | None
    calendar_version: str
    adjustment_basis: Literal["nominal", "qfq", "hfq", "not_applicable"]
    adjustment_anchor: ISODate | None
    sample_count: int | None = Field(ge=0)


    @model_validator(mode="after")
    def dates(self):
        for field in ("window_start", "window_end", "adjustment_anchor"):
            value = getattr(self, field)
            if value is not None:
                date.fromisoformat(value)
        if self.window_start is not None and self.window_end is None:
            raise ValueError("WINDOW_ENDPOINTS_REQUIRED")
        if self.window_start and self.window_start > self.window_end:
            raise ValueError("WINDOW_REVERSED")
        return self


class InputSnapshotTime(StrictModel):
    snapshot_id: OpaqueID
    available_at: UTCString


class Coverage(StrictModel):
    eligible: int = Field(ge=0)
    valid: int = Field(ge=0)
    industry_target: int = Field(ge=0)
    industry_valid: int = Field(ge=0)
    classification_version: str
    universe_version: str
    calculation_method: str
    # Never accept a client supplied rounded "90%" as the admission decision.
    @model_validator(mode="after")
    def counts(self):
        if self.valid > self.eligible or self.industry_valid > self.industry_target:
            raise ValueError("COVERAGE_COUNTS_INVALID")
        return self


class EvidenceItem(StrictModel):
    evidence_id: OpaqueID
    kind: Literal["quant_fact", "official_event", "research_opinion", "media_mention", "coverage", "missing", "policy"]
    subject_id: str
    snapshot_id: OpaqueID
    source_id: str
    source_entitlement: Literal["admitted"]
    revision: int = Field(ge=1)
    source_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    time: TimeBasis
    window_id: str
    metric_id: str | None
    value: DecimalString | None
    unit: Literal["CNY", "ratio", "count", "multiple", "text", "not_applicable"]
    format_id: Literal["cny_yuan_2", "percent_2", "integer", "multiple_2", "plain_text", "na"]
    text_value: str | None = Field(max_length=1200)
    reason_code: str | None
    required_capability: Capability
    permitted_predicates: list[OpaqueID] = Field(min_length=1, max_length=12)
    display_name: str = Field(max_length=100)
    methodology: MetricContext
    planned_event_date: ISODate | None = None

    @model_validator(mode="after")
    def typed_value(self):
        if self.time.recording_basis == 'observed_close':
            if not (self.kind == 'quant_fact' and self.metric_id == 'nominal_close'
                    and self.required_capability == 'quotes' and self.unit == 'CNY'
                    and self.methodology.factor_version == 'archived_eod_close_v1'
                    and self.methodology.adjustment_basis == 'nominal'
                    and self.methodology.window_start == self.time.trade_date == self.methodology.window_end
                    and self.permitted_predicates == ['archived_close']):
                raise ValueError('OBSERVED_CLOSE_SCOPE_INVALID')
        if self.planned_event_date is not None:
            date.fromisoformat(self.planned_event_date)
            if self.kind != "official_event":
                raise ValueError("PLANNED_DATE_REQUIRES_OFFICIAL_EVENT")
        if self.unit in {"CNY", "ratio", "count", "multiple"} and self.value is None:
            raise ValueError("NUMERIC_FACT_REQUIRES_VALUE")
        if self.unit in {"text", "not_applicable"} and self.value is not None:
            raise ValueError("NON_NUMERIC_FACT_HAS_VALUE")
        return self


class Conflict(StrictModel):
    conflict_id: OpaqueID
    rule_id: OpaqueID
    relation: Literal["cross_dimension_tension", "same_metric_contradiction", "price_momentum_divergence"]
    subject_id: str
    support_refs: list[OpaqueID] = Field(min_length=1)
    counter_refs: list[OpaqueID] = Field(min_length=1)
    confirmed_at: UTCString
    limitation_code: OpaqueID


class ClaimContract(StrictModel):
    """Server-produced semantic permit, not model authority or truth inferred by a regex."""
    contract_id: OpaqueID
    task_id: OpaqueID
    subject_id: str
    kind: Literal["observation", "interpretation", "counter", "limitation"]
    predicate: OpaqueID
    allowed_evidence_refs: list[OpaqueID] = Field(min_length=1)
    required_evidence_refs: list[OpaqueID] = Field(min_length=1)
    required_placeholder_refs: list[OpaqueID]
    allowed_template_ids: list[OpaqueID] = Field(min_length=1)
    conflict_id: OpaqueID | None
    required_capabilities: list[Capability]


class EvidenceContext(StrictModel):
    schema_version: Literal["evidence_context.v2"]
    context_id: OpaqueID
    user_query: str = Field(min_length=1, max_length=10000)
    fixture_only: bool
    owner_scope_hash: str
    request_hash: str
    as_of: UTCString
    plan: RoutePlan
    coverage: Coverage
    enabled_capabilities: list[Capability]
    evidence: list[EvidenceItem] = Field(max_length=100)
    conflict_flag: bool
    counter_evidence: list[Conflict] = Field(max_length=12)
    input_snapshots: list[InputSnapshotTime] = Field(default_factory=list, max_length=200)
    claim_contracts: list[ClaimContract] = Field(max_length=24)
    allowed_action_ids: list[OpaqueID] = Field(max_length=3)
    missing_reason_codes: list[OpaqueID]
    counter_search_status: Literal["qualified_counter_found", "searched_no_qualified_counter", "search_unavailable", "not_applicable"]


class ClaimBlock(StrictModel):
    block_id: OpaqueID
    contract_id: OpaqueID
    task_id: OpaqueID
    subject_id: str
    kind: Literal["observation", "interpretation", "counter", "limitation"]
    predicate: OpaqueID
    # In the P0 strict profile the server materializes this registered template.
    template_id: OpaqueID
    text: str = Field(min_length=1, max_length=700)
    evidence_refs: list[OpaqueID] = Field(min_length=1, max_length=12)
    conflict_id: OpaqueID | None
    required_capabilities: list[Capability]


class AnswerProposal(StrictModel):
    schema_version: Literal["assistant_answer.v2"]
    context_id: OpaqueID
    blocks: list[ClaimBlock] = Field(min_length=1, max_length=24)
    missing_reason_codes: list[OpaqueID]
    action_ids: list[OpaqueID] = Field(max_length=3)
    # Execution, timestamps, coverage and fulfillment are exclusively server-owned.


class TaskOutcome(StrictModel):
    task_id: OpaqueID
    execution_state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    fulfillment_state: Literal["answered", "partial", "needs_clarification", "unavailable"]
    reason_codes: list[OpaqueID]


class RenderedBlock(StrictModel):
    block_id: OpaqueID
    subject_id: str
    text: str
    evidence_refs: list[OpaqueID]


class AnswerEnvelope(StrictModel):
    schema_version: Literal["assistant_delivery.v2"]
    answer_id: UUIDString
    turn_request_id: UUIDString
    context_id: OpaqueID
    proposal_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    renderer_version: str
    template_version: str
    blocks: list[RenderedBlock]
    outcomes: list[TaskOutcome]
    coverage: Coverage
    session_state: Literal["preopen", "auction", "continuous", "break", "closed", "holiday", "suspended", "unknown"]
    freshness: Literal["live_verified", "delayed", "eod_current", "stale", "unknown"]
    completeness: Literal["complete", "partial", "unavailable", "not_applicable"]
    model_state: Literal["enabled", "disabled", "quota_limited", "provider_error"]
    action_ids: list[OpaqueID] = Field(max_length=3)

