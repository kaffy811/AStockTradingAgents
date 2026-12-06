"""Metadata for immutable provider ledgers; guards are installed by Alembic."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    Index,
    CheckConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class ProviderAccount(Base):
    __tablename__ = "provider_accounts"
    account_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderCredential(Base):
    __tablename__ = "provider_credentials"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_ref: Mapped[str] = mapped_column(
        ForeignKey("provider_accounts.account_ref")
    )


class ProviderBudgetPolicy(Base):
    __tablename__ = "provider_budget_policies"
    __table_args__ = (
        CheckConstraint("daily_limit BETWEEN 1 AND 100000"),
        CheckConstraint("minute_limit BETWEEN 1 AND 10000"),
        CheckConstraint("valid_until>valid_from"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    account_ref: Mapped[str] = mapped_column(
        ForeignKey("provider_accounts.account_ref")
    )
    daily_limit: Mapped[int] = mapped_column(Integer)
    minute_limit: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str] = mapped_column(String(128))
    manifest_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderRequest(Base):
    __tablename__ = "provider_requests"
    __table_args__ = (
        Index("ix_provider_request_usage", "account_ref", "reserved_at"),
        Index("ix_provider_request_run", "run_id", "slot"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    account_ref: Mapped[str] = mapped_column(
        ForeignKey("provider_accounts.account_ref")
    )
    policy_id: Mapped[int] = mapped_column(ForeignKey("provider_budget_policies.id"))
    endpoint: Mapped[str] = mapped_column(String(64))
    params_hash: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("industry_collection_runs.id")
    )
    slot: Mapped[str | None] = mapped_column(String(128))
    retry_of: Mapped[UUID | None] = mapped_column(ForeignKey("provider_requests.id"))
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderRequestOutcome(Base):
    __tablename__ = "provider_request_outcomes"
    __table_args__ = (
        UniqueConstraint("request_id", "status"),
        CheckConstraint("status IN ('completed','failed','unknown')"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("provider_requests.id"))
    status: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(64))
    receipt_ref: Mapped[str | None] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class IndustryRunEvent(Base):
    __tablename__ = "industry_run_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("industry_collection_runs.id"))
    fencing_token: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
