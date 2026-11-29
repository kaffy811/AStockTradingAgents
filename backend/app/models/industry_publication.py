"""Versioned industry domain; legacy shared_daily tables are deliberately unchanged."""
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, Date, DateTime, ForeignKey, ForeignKeyConstraint,
                        Identity, Integer, String, UniqueConstraint, Uuid)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class IndustryCollectionRun(Base):
    __tablename__ = 'industry_collection_runs'
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    request_id: Mapped[UUID] = mapped_column(Uuid, unique=True)
    dataset_key: Mapped[str] = mapped_column(String(64))
    trade_date: Mapped[date] = mapped_column(Date)
    policy_version: Mapped[str] = mapped_column(String(64))
    spec_hash: Mapped[str] = mapped_column(String(64))
    attempt_no: Mapped[int] = mapped_column(Integer)
    fencing_token: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    status: Mapped[str] = mapped_column(String(24))
    phase: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    quality: Mapped[dict] = mapped_column(JSONB, default=dict)
    requests: Mapped[dict] = mapped_column(JSONB, default=dict)


class IndustryMembershipVersion(Base):
    __tablename__ = 'industry_membership_versions'
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    trade_date: Mapped[date] = mapped_column(Date)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB)


class IndustryQuoteBatch(Base):
    __tablename__ = 'industry_quote_batches'
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    trade_date: Mapped[date] = mapped_column(Date)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metadata_payload: Mapped[dict] = mapped_column(JSONB)


class IndustryQuoteRow(Base):
    __tablename__ = 'industry_quote_rows'
    batch_id: Mapped[UUID] = mapped_column(ForeignKey('industry_quote_batches.id'), primary_key=True)
    ts_code: Mapped[str] = mapped_column(String(9), primary_key=True)
    values: Mapped[dict] = mapped_column(JSONB)
    row_hash: Mapped[str] = mapped_column(String(64))


class IndustryPublication(Base):
    __tablename__ = 'industry_publications'
    __table_args__ = (UniqueConstraint('dataset_key', 'trade_date', 'revision'),
                     UniqueConstraint('id', 'dataset_key', 'trade_date'))
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    dataset_key: Mapped[str] = mapped_column(String(64))
    trade_date: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('industry_collection_runs.id'), unique=True)
    membership_id: Mapped[UUID] = mapped_column(ForeignKey('industry_membership_versions.id'))
    quote_batch_id: Mapped[UUID] = mapped_column(ForeignKey('industry_quote_batches.id'))
    input_hash: Mapped[str] = mapped_column(String(64))
    output_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)
    policy_version: Mapped[str] = mapped_column(String(64))
    calculation_version: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    validated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sealed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IndustryPublicationHead(Base):
    __tablename__ = 'industry_publication_heads'
    __table_args__ = (ForeignKeyConstraint(['publication_id', 'dataset_key', 'trade_date'],
                        ['industry_publications.id', 'industry_publications.dataset_key', 'industry_publications.trade_date']),)
    environment: Mapped[str] = mapped_column(String(24), primary_key=True)
    dataset_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    publication_id: Mapped[UUID | None] = mapped_column(Uuid)
    generation: Mapped[int] = mapped_column(BigInteger)


class IndustryPublicationEvent(Base):
    __tablename__ = 'industry_publication_events'
    __table_args__ = (
        UniqueConstraint('environment', 'dataset_key', 'trade_date', 'generation'),
        ForeignKeyConstraint(['to_publication_id', 'dataset_key', 'trade_date'],
            ['industry_publications.id', 'industry_publications.dataset_key', 'industry_publications.trade_date']),
        ForeignKeyConstraint(['from_publication_id', 'dataset_key', 'trade_date'],
            ['industry_publications.id', 'industry_publications.dataset_key', 'industry_publications.trade_date']),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    environment: Mapped[str] = mapped_column(String(24))
    dataset_key: Mapped[str] = mapped_column(String(64))
    trade_date: Mapped[date] = mapped_column(Date)
    generation: Mapped[int] = mapped_column(BigInteger)
    from_publication_id: Mapped[UUID | None] = mapped_column(Uuid)
    to_publication_id: Mapped[UUID | None] = mapped_column(Uuid)
    event_type: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(256))
    actor: Mapped[str] = mapped_column(String(128))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
