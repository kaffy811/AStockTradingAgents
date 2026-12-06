"""Transport contract: six orthogonal states, immutable references and PIT."""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class TradingStatus(StrEnum):
    PREOPEN = 'preopen'
    AUCTION = 'auction'
    CONTINUOUS = 'continuous'
    BREAK = 'break'
    CLOSED = 'closed'
    HOLIDAY = 'holiday'
    SUSPENDED = 'suspended'
    UNKNOWN = 'unknown'


class Freshness(StrEnum):
    LIVE = 'live_verified'
    DELAYED = 'delayed'
    EOD = 'eod_current'
    STALE = 'stale'
    UNKNOWN = 'unknown'


class Completeness(StrEnum):
    COMPLETE = 'complete'
    PARTIAL = 'partial'
    UNAVAILABLE = 'unavailable'
    NA = 'not_applicable'


class ExecutionStatus(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    SUCCEEDED = 'succeeded'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


class AnswerCompleteness(StrEnum):
    ANSWERED = 'answered'
    PARTIAL = 'partial'
    CLARIFY = 'needs_clarification'
    UNAVAILABLE = 'unavailable'


class ModelStatus(StrEnum):
    ENABLED = 'enabled'
    DISABLED = 'disabled'
    QUOTA = 'quota_limited'
    ERROR = 'provider_error'


class CoverageRatio(StrictModel):
    valid: int = Field(ge=0)
    eligible: int = Field(ge=0)
    scope_label: str = Field(min_length=1, max_length=80)

    @model_validator(mode='after')
    def counts(self) -> CoverageRatio:
        if self.valid > self.eligible:
            raise ValueError('COVERAGE_COUNTS_INVALID')
        return self

    def admits(self, percent: int) -> bool:
        return self.eligible > 0 and self.valid * 100 >= self.eligible * percent


class DataStates(StrictModel):
    trading_status: TradingStatus
    freshness: Freshness
    completeness: Completeness
    execution_status: ExecutionStatus
    answer_completeness: AnswerCompleteness
    model_status: ModelStatus


class BreadthStats(StrictModel):
    up: int = Field(ge=0)
    down: int = Field(ge=0)
    flat: int = Field(ge=0)
    valid: int = Field(ge=0)
    volume_comparison: str | None

    @model_validator(mode='after')
    def denominator(self) -> BreadthStats:
        if self.up + self.down + self.flat != self.valid:
            raise ValueError('BREADTH_DENOMINATOR_MISMATCH')
        return self


T = TypeVar('T')


class StandardDataPacket(DataStates, Generic[T]):
    schema_version: Literal['standard_data_packet.v2'] = 'standard_data_packet.v2'
    snapshot_id: UUID = Field(strict=False)
    entity_id: str = Field(min_length=1, max_length=128)
    trade_date: date | None
    source_time: AwareDatetime | None
    fetch_time: AwareDatetime
    available_time: AwareDatetime
    as_of: AwareDatetime
    coverage_ratio: CoverageRatio
    degrade_reason: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    source_revision: str = Field(min_length=1, max_length=128)
    data: T | None

    @model_validator(mode='after')
    def point_in_time(self) -> StandardDataPacket[T]:
        from zoneinfo import ZoneInfo
        for value in (self.fetch_time, self.available_time, self.source_time):
            if value is not None and value > self.as_of:
                raise ValueError('FUTURE_DATA')
        if self.trade_date and self.trade_date > self.as_of.astimezone(ZoneInfo('Asia/Shanghai')).date():
            raise ValueError('FUTURE_TRADE_DATE')
        if self.source_time and self.source_time > self.available_time:
            raise ValueError('AVAILABLE_BEFORE_SOURCE')
        if self.freshness == Freshness.LIVE and self.source_time is None:
            raise ValueError('LIVE_WITHOUT_SOURCE_TIME')
        if self.completeness == Completeness.COMPLETE and self.data is None:
            raise ValueError('COMPLETE_WITHOUT_DATA')
        return self


class PageContext(StrictModel):
    entity_id: str | None = Field(default=None, max_length=128)
    snapshot_id: UUID | None = Field(default=None, strict=False)
    filter_task_id: UUID | None = Field(default=None, strict=False)
    explicitly_attached: bool = False


class ChatRequest(StrictModel):
    conversation_id: UUID = Field(strict=False)
    expected_context_revision: int = Field(ge=0)
    query: str = Field(min_length=1, max_length=512)
    page_context: PageContext | None = None


class EvidenceRequest(StrictModel):
    entity_id: str = Field(min_length=1, max_length=128)
    snapshot_id: UUID = Field(strict=False)


class ErrorEnvelope(StrictModel):
    error_code: str
    message: str
    retryable: bool = False
    run_id: UUID | None = None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ScreenParseRequest(StrictModel):
    query: str = Field(min_length=1, max_length=512)
    entity_id: str = Field(min_length=1, max_length=128)
    snapshot_id: UUID = Field(strict=False)


class RiskSimulationRequest(StrictModel):
    snapshot_id: UUID = Field(strict=False)
    capital: str = Field(pattern=r'^(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)
    risk_fraction: str = Field(pattern=r'^(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)
    entry: str = Field(pattern=r'^(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)
    invalidation: str = Field(pattern=r'^(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)
    max_weight: str = Field(pattern=r'^(0|[1-9][0-9]*)(\.[0-9]+)?$', max_length=32)
