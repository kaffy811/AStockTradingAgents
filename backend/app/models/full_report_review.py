"""Append-only role administration and independent G1 review events."""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

_JSON = JSON().with_variant(JSONB(), "postgresql")


class EvidenceReviewRoleEvent(Base):
    __tablename__ = "evidence_review_role_events"
    __table_args__ = (
        UniqueConstraint("subject_id", "role", "sequence"),
        UniqueConstraint("actor_id", "request_key"),
        CheckConstraint("role IN ('operator','reviewer')"),
        CheckConstraint("sequence > 0"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    subject_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    role: Mapped[str] = mapped_column(String(16))
    granted: Mapped[bool] = mapped_column(Boolean)
    sequence: Mapped[int] = mapped_column(Integer)
    previous_id: Mapped[UUID | None] = mapped_column(ForeignKey("evidence_review_role_events.id", ondelete="RESTRICT"))
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    request_sha256: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvidenceReviewRecord(Base):
    __tablename__ = "evidence_review_records"
    __table_args__ = (
        UniqueConstraint("build_id", "target_kind", "target_id", "sequence"),
        UniqueConstraint("actor_id", "request_key"),
        CheckConstraint("target_kind IN ('field','page','template','section','alignment','publication')"),
        CheckConstraint("action IN ('propose','approve','reject','withdraw')"),
        CheckConstraint("actor_role IN ('operator','reviewer')"),
        CheckConstraint("sequence > 0"),
        CheckConstraint("(action = 'propose' AND reference_id IS NULL) OR (action <> 'propose' AND reference_id IS NOT NULL)"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    build_id: Mapped[str] = mapped_column(ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"))
    revision_id: Mapped[str] = mapped_column(ForeignKey("report_revisions.revision_id", ondelete="RESTRICT"))
    pdf_sha256: Mapped[str] = mapped_column(String(64))
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    target_kind: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="RESTRICT"))
    actor_role: Mapped[str] = mapped_column(String(16))
    sequence: Mapped[int] = mapped_column(Integer)
    previous_id: Mapped[UUID | None] = mapped_column(ForeignKey("evidence_review_records.id", ondelete="RESTRICT"))
    reference_id: Mapped[UUID | None] = mapped_column(ForeignKey("evidence_review_records.id", ondelete="RESTRICT"))
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    request_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(_JSON)
    record_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
