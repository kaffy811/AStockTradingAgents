"""Finite source tasks on the existing PostgreSQL provider ledger, no HTTP.

Installation/approval is an explicit operator action. No startup migration,
counter reset, parallel quota database, or automatic policy renewal.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import logging
from typing import Literal
from uuid import UUID, uuid5

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.provider_request_budget import PostgresAccountPermit, guard
from .beta_equity_source import BetaSourceProfile, RequestSlot, plan_requests
from .beta_scope import HASH, fingerprint
from .contracts import StrictModel
from .transactions import write_transaction

log = logging.getLogger(__name__)


class FiniteSlot(StrictModel):
    request_id: UUID = Field(strict=False)
    ordinal: int = Field(ge=1, le=7)
    phase: Literal["metadata", "first_close"]
    phase_manifest_sha256: str = Field(pattern=HASH)
    request: RequestSlot


class SourceTaskManifest(StrictModel):
    kind: Literal["beta_source_task.v1"] = "beta_source_task.v1"
    task_id: UUID = Field(strict=False)
    owner_id: UUID = Field(strict=False)
    profile: BetaSourceProfile
    trade_date: date
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    metadata_manifest_sha256: str = Field(pattern=HASH)
    daily_manifest_sha256: str = Field(pattern=HASH)
    slots: tuple[FiniteSlot, ...] = Field(min_length=7, max_length=7)
    max_requests: Literal[7] = 7
    daily_limit: int = Field(ge=7, le=8000)
    minute_limit: int = Field(ge=7, le=50)
    automatic_retries: Literal[0] = 0

    @model_validator(mode="after")
    def exact_slots(self) -> SourceTaskManifest:
        if (self.profile.state != "reviewed_configuration"
                or any(x is None for x in (self.profile.account_ref, self.profile.source_use_review_ref,
                       self.profile.archive_config_ref, self.profile.release_id, self.profile.image_sha256))
                or not timedelta(0) < self.valid_until-self.valid_from <= timedelta(minutes=15)
                or not self.profile.valid_from <= self.valid_from < self.valid_until <= self.profile.valid_until
                or [s.ordinal for s in self.slots] != list(range(1, 8))):
            raise ValueError("BETA_TASK_CONFIGURATION_INVALID")
        expected = _slots(self.task_id, self.profile, self.trade_date, self.valid_from,
                          self.valid_until, self.valid_from)
        if (self.slots != expected[0] or self.metadata_manifest_sha256 != expected[1]
                or self.daily_manifest_sha256 != expected[2]):
            raise ValueError("BETA_TASK_NOT_EXACT_REQUEST_PLAN")
        return self

    @property
    def sha256(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


def _slots(task: UUID, profile: BetaSourceProfile, day: date, start: datetime,
           end: datetime, now: datetime) -> tuple[tuple[FiniteSlot, ...], str, str]:
    plans = [plan_requests(profile, phase=phase, target_day=day, window_start=start,
              window_end=end, now=now, max_requests=cap)
             for phase, cap in (("metadata", 2), ("first_close", 5))]
    slots = []
    for p in plans:
        for item in p["slots"]:
            request = RequestSlot.model_validate_json(__import__("json").dumps(item))
            slots.append(FiniteSlot(request_id=uuid5(task, request.slot_id), ordinal=len(slots)+1,
                phase=p["phase"], phase_manifest_sha256=p["manifest_sha256"], request=request))
    return tuple(slots), plans[0]["manifest_sha256"], plans[1]["manifest_sha256"]


def build_task(profile: BetaSourceProfile, *, task_id: UUID, owner_id: UUID,
               trade_date: date, start: datetime, end: datetime, now: datetime,
               daily_limit: int = 8000, minute_limit: int = 50) -> SourceTaskManifest:
    slots, metadata, daily = _slots(task_id, profile, trade_date, start, end, now)
    return SourceTaskManifest(task_id=task_id, owner_id=owner_id, profile=profile,
        trade_date=trade_date, valid_from=start, valid_until=end, slots=slots,
        metadata_manifest_sha256=metadata, daily_manifest_sha256=daily,
        daily_limit=daily_limit, minute_limit=minute_limit)


async def extension_guard(db: AsyncSession) -> None:
    await guard(db)
    if (await db.scalars(text("SELECT version FROM public.beta_source_extension"))).all() != ["beta_source_capture.v1"]:
        raise ValueError("BETA_AUTHORITY_EXTENSION_REQUIRED")


async def approve_task(sessions: async_sessionmaker[AsyncSession], manifest: SourceTaskManifest,
                       *, token: str, approval_ref: str) -> None:
    """Explicit operator provisioning, never called by a collector or API."""
    if not token or not 1 <= len(approval_ref) <= 128:
        raise ValueError("BETA_EXPLICIT_FINITE_APPROVAL_REQUIRED")
    import json
    async with write_transaction(sessions) as db:
        await extension_guard(db)
        account = manifest.profile.account_ref
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                         {"key": "provider:account:" + account})
        bound = await db.scalar(text("SELECT account_ref FROM provider_credentials WHERE token_hash=:h"),
                                {"h": hashlib.sha256(token.encode()).hexdigest()})
        if bound != account:
            raise ValueError("BETA_CREDENTIAL_NOT_BOUND")
        old = (await db.execute(text("SELECT manifest_sha256,approval_ref FROM beta_source_tasks WHERE task_id=:id"),
                               {"id": manifest.task_id})).mappings().first()
        if old is not None:
            if old["manifest_sha256"] != manifest.sha256 or old["approval_ref"] != approval_ref:
                raise ValueError("BETA_APPROVAL_REPLAY_CONFLICT")
            return
        now = await db.scalar(text("SELECT clock_timestamp()"))
        if now >= manifest.valid_until or manifest.valid_from < now-timedelta(seconds=30):
            raise ValueError("BETA_APPROVAL_WINDOW_STALE")
        policy = await db.scalar(text("""INSERT INTO provider_budget_policies
            (account_ref,daily_limit,minute_limit,valid_from,valid_until,approved_by,manifest_hash)
            VALUES(:a,:d,:m,:s,:e,:actor,:h) RETURNING id"""),
            {"a": account, "d": manifest.daily_limit, "m": manifest.minute_limit,
             "s": manifest.valid_from, "e": manifest.valid_until, "actor": approval_ref, "h": manifest.sha256})
        await db.execute(text("""INSERT INTO beta_source_tasks
            (task_id,account_ref,policy_id,manifest_sha256,profile_sha256,manifest,owner_id,valid_from,valid_until,max_requests,approval_ref)
            VALUES(:id,:a,:p,:h,:ph,CAST(:body AS jsonb),:owner,:s,:e,7,:actor)"""),
            {"id": manifest.task_id, "a": account, "p": policy, "h": manifest.sha256,
             "ph": fingerprint(manifest.profile.model_dump(mode="json")), "body": json.dumps(manifest.model_dump(mode="json")),
             "owner": manifest.owner_id, "s": manifest.valid_from, "e": manifest.valid_until, "actor": approval_ref})
        for s in manifest.slots:
            await db.execute(text("""INSERT INTO beta_source_slots
                (request_id,task_id,slot_id,ordinal,endpoint,params_hash,phase_manifest_sha256)
                VALUES(:request,:task,:slot,:ordinal,:endpoint,:hash,:phase)"""),
                {"request": s.request_id, "task": manifest.task_id, "slot": s.request.slot_id,
                 "ordinal": s.ordinal, "endpoint": s.request.endpoint,
                 "hash": s.request.parameter_sha256, "phase": s.phase_manifest_sha256})
        # Immutable gate: expiry/stops never reopen old callers automatically.
        await db.execute(text("""INSERT INTO beta_source_account_gates
            SELECT CAST(:a AS varchar(64)),COALESCE(max(generation),0)+1,CAST(:id AS uuid)
            FROM beta_source_account_gates WHERE account_ref=CAST(:a AS varchar(64))"""),
                         {"a": account, "id": manifest.task_id})
    log.info("beta_source_finite_task_registered")


class FiniteTaskLedger:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], manifest: SourceTaskManifest, token: str) -> None:
        self.sessions, self.manifest, self.token = sessions, manifest, token

    def permit(self, s: FiniteSlot) -> PostgresAccountPermit:
        return PostgresAccountPermit(self.sessions, self.manifest.profile.account_ref, self.token,
                                     bound_slot=s.request.slot_id, manifest_hash=self.manifest.sha256)

    async def check(self) -> None:
        async with self.sessions() as db:
            await extension_guard(db)
            row = (await db.execute(text("SELECT manifest_sha256,manifest FROM beta_source_tasks WHERE task_id=:id"),
                                   {"id": self.manifest.task_id})).mappings().first()
            if row is None or row["manifest_sha256"] != self.manifest.sha256 or row["manifest"] != self.manifest.model_dump(mode="json"):
                raise ValueError("BETA_TASK_NOT_REGISTERED")

    async def stop(self, reason: str) -> None:
        async with write_transaction(self.sessions) as db:
            await db.execute(text("""INSERT INTO beta_source_task_stops(task_id,reason_code)
                VALUES(:id,:reason) ON CONFLICT(task_id) DO NOTHING"""), {"id": self.manifest.task_id, "reason": reason})
