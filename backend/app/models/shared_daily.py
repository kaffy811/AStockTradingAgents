"""Published Tushare daily batches and their exact-security rows."""
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SharedDailyBatch(Base):
    __tablename__ = "shared_daily_batches"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    trade_date: Mapped[date] = mapped_column(Date, unique=True)
    state: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    requests: Mapped[dict] = mapped_column(JSONB, default=dict)
    coverage: Mapped[dict] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_hash: Mapped[str | None] = mapped_column(String(64))
    failure: Mapped[str | None] = mapped_column(String(64))


class SharedDailyQuote(Base):
    __tablename__ = "shared_daily_quotes"

    batch_id: Mapped[UUID] = mapped_column(
        ForeignKey("shared_daily_batches.id", ondelete="CASCADE"), primary_key=True,
    )
    ts_code: Mapped[str] = mapped_column(String(9), primary_key=True)
    values: Mapped[dict] = mapped_column(JSONB)
