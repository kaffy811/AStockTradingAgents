"""Versioned, account-scoped display translations; source reports stay unchanged."""
from datetime import datetime

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EnglishTranslation(Base):
    __tablename__ = "english_translations"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-US")
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    translated_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
