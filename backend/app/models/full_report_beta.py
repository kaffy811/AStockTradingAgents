"""Append-only automatic assessments and explicit Beta publication events."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FullAnalysisBetaAssessment(Base):
    __tablename__ = "full_analysis_beta_assessments"
    __table_args__ = (UniqueConstraint("actor_id", "request_key"),)
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FullAnalysisBetaReleaseEvent(Base):
    __tablename__ = "full_analysis_beta_release_events"
    __table_args__ = (UniqueConstraint("actor_id", "request_key"), UniqueConstraint("assessment_id", "sequence"))
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    assessment_id: Mapped[UUID] = mapped_column(ForeignKey("full_analysis_beta_assessments.id", ondelete="RESTRICT"))
    sequence: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
