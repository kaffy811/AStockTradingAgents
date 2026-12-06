"""Immutable evidence preparations for full-report analysis."""
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

_JSON = JSON().with_variant(JSONB(), "postgresql")


class ReportRevision(Base):
    __tablename__ = "report_revisions"

    revision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("report_documents.id", ondelete="RESTRICT"), index=True)
    ts_code: Mapped[str] = mapped_column(String(9), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    source_url: Mapped[str] = mapped_column(String(500))
    stored_object_key: Mapped[str] = mapped_column(String(200))
    metadata_snapshot: Mapped[dict] = mapped_column(_JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ReportEvidenceBuild(Base):
    __tablename__ = "report_evidence_builds"

    build_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("report_revisions.revision_id", ondelete="RESTRICT"))
    parser_version: Mapped[str] = mapped_column(String(100))
    template: Mapped[str] = mapped_column(String(32))
    template_version: Mapped[str] = mapped_column(String(100))
    physical_pages: Mapped[int] = mapped_column(Integer)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(_JSON)


class ReportPageArtifact(Base):
    __tablename__ = "report_page_artifacts"
    __table_args__ = (UniqueConstraint("build_id", "physical_page"),)

    page_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    build_id: Mapped[str] = mapped_column(ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"))
    physical_page: Mapped[int] = mapped_column(Integer)
    section_id: Mapped[str] = mapped_column(String(64))
    quality_status: Mapped[str] = mapped_column(String(32))
    storage_key: Mapped[str] = mapped_column(String(200))
    payload_sha256: Mapped[str] = mapped_column(String(64))


class ReportSection(Base):
    __tablename__ = "report_sections"

    section_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    build_id: Mapped[str] = mapped_column(ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(500))
    parent_section_id: Mapped[str | None] = mapped_column(ForeignKey("report_sections.section_id", ondelete="RESTRICT"))
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    classification_status: Mapped[str] = mapped_column(String(32), default="candidate")
