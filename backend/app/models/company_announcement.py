"""Metadata for issuer announcements discovered through CNINFO's public index."""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CompanyAnnouncement(Base):
    __tablename__ = "company_announcements"
    __table_args__ = (Index("ix_company_announcements_security_date", "ts_code", "disclosure_date"),)

    ts_code: Mapped[str] = mapped_column(String(9), primary_key=True)
    announcement_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    disclosure_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
