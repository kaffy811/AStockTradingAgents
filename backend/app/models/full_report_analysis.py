"""Durable internal analysis jobs, immutable checkpoints and per-call quota ledger."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FullAnalysisRun(Base):
    __tablename__ = "full_analysis_runs"
    __table_args__ = (UniqueConstraint("owner_id", "request_key"),
                      CheckConstraint("audience = 'internal' AND release_eligible = false"),)
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"), index=True)
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    build_id: Mapped[str] = mapped_column(ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"))
    input_sha256: Mapped[str] = mapped_column(String(64))
    input_bundle: Mapped[dict[str, Any]] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    audience: Mapped[str] = mapped_column(String(16), default="internal")
    release_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(64), default="queued")
    generation: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(100))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullAnalysisArtifact(Base):
    __tablename__ = "full_analysis_artifacts"
    __table_args__ = (UniqueConstraint("run_id", "artifact_key"),)
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), index=True)
    artifact_key: Mapped[str] = mapped_column(String(120))
    input_sha256: Mapped[str] = mapped_column(String(64))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullAnalysisEvent(Base):
    __tablename__ = "full_analysis_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), index=True)
    generation: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullAnalysisQuota(Base):
    __tablename__ = "full_analysis_quotas"
    bucket: Mapped[str] = mapped_column(String(120), primary_key=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)


class FullAnalysisModelCall(Base):
    __tablename__ = "full_analysis_model_calls"
    __table_args__ = (UniqueConstraint("run_id", "call_key"),)
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), index=True)
    call_key: Mapped[str] = mapped_column(String(120))
    generation: Mapped[int] = mapped_column(Integer)
    request_sha256: Mapped[str] = mapped_column(String(64))
    reserved_tokens: Mapped[int] = mapped_column(Integer)
    used_tokens: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="reserved")
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    response_sha256: Mapped[str | None] = mapped_column(String(64))
    provider_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullReportTemplateRelease(Base):
    __tablename__ = "full_report_template_releases"
    __table_args__ = (UniqueConstraint("actor_id", "request_key"), UniqueConstraint("approved_review_id"),)
    release_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_build_id: Mapped[str] = mapped_column(ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"))
    approved_review_id: Mapped[UUID] = mapped_column(ForeignKey("evidence_review_records.id", ondelete="RESTRICT"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    version: Mapped[str] = mapped_column(String(100))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullAnalysisQuotaSettlement(Base):
    __tablename__ = "full_analysis_quota_settlements"
    call_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_model_calls.id", ondelete="RESTRICT"), primary_key=True)
    reserved_tokens: Mapped[int] = mapped_column(Integer)
    charged_tokens: Mapped[int] = mapped_column(Integer)
    buckets: Mapped[list[str]] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
