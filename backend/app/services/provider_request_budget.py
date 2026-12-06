"""PostgreSQL authority for ALL Tushare HTTP attempts, including legacy callers.

Quota counts reservations, permanently including unknown/timeouts. No refunds,
process-local counters or retries on an ambiguous COMMIT. No network calls here.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import re
from typing import Any, Awaitable, Callable
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

SCHEMA = "j4e5f6g7h8i9"
HASH = re.compile(r"^[a-f0-9]{64}$")
MARKET_ZONE = ZoneInfo("Asia/Shanghai")


class ProviderBudgetError(ValueError):
    pass


async def clock(db: AsyncSession) -> datetime:
    return await db.scalar(text("SELECT clock_timestamp()"))


async def guard(db: AsyncSession) -> None:
    exists = await db.scalar(text("SELECT to_regclass('alembic_version')"))
    if not exists or (
        await db.scalars(text("SELECT version_num FROM alembic_version"))
    ).all() != [SCHEMA]:
        raise ProviderBudgetError("PROVIDER_BUDGET_SCHEMA_REQUIRED")


class PostgresAccountPermit:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        account_ref: str,
        token: str,
        *,
        run_id: UUID | None = None,
        max_run_requests: int | None = None,
        lease_run_id: UUID | None = None,
        fencing_token: int | None = None,
        bound_slot: str | None = None,
        manifest_hash: str | None = None,
        retry_of: UUID | None = None,
        _clock: Callable[[AsyncSession], Awaitable[datetime]] = clock,
    ) -> None:
        if not HASH.fullmatch(account_ref) or not isinstance(token, str) or not token:
            raise ProviderBudgetError("PROVIDER_ACCOUNT_CONFIG_REQUIRED")
        self.sessions, self.account_ref = sessions, account_ref
        self.token_hash = hashlib.sha256(token.encode()).hexdigest()
        self.run_id, self.max_run_requests, self.clock = (
            run_id,
            max_run_requests,
            _clock,
        )
        self.lease_run_id, self.fencing_token = lease_run_id, fencing_token
        self.bound_slot, self.manifest_hash, self.retry_of = (
            bound_slot,
            manifest_hash,
            retry_of,
        )

    async def reserve(
        self,
        request_id: UUID,
        endpoint: str,
        params_hash: str,
        *,
        slot: str | None = None,
        retry_of: UUID | None = None,
    ) -> bool:
        slot = self.bound_slot if slot is None else slot
        retry_of = self.retry_of if retry_of is None else retry_of
        if (
            not isinstance(request_id, UUID)
            or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", endpoint)
            or not HASH.fullmatch(params_hash)
            or slot is not None
            and not 1 <= len(slot) <= 128
        ):
            raise ProviderBudgetError("PROVIDER_REQUEST_INVALID")
        # Global idempotency lock, then account lock, then optional run lock.
        # Every process uses this order; no database lock spans the HTTP call.
        async with self.sessions() as db, db.begin():
            await guard(db)
            for key in (
                f"provider:request:{request_id}",
                f"provider:account:{self.account_ref}",
            ):
                await db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": key},
                )
            credential = await db.scalar(
                text(
                    "SELECT account_ref FROM provider_credentials WHERE token_hash=:key"
                ),
                {"key": self.token_hash},
            )
            if credential != self.account_ref:
                raise ProviderBudgetError("PROVIDER_CREDENTIAL_SCOPE_MISMATCH")
            old = (
                (
                    await db.execute(
                        text("SELECT * FROM provider_requests WHERE id=:id"),
                        {"id": request_id},
                    )
                )
                .mappings()
                .first()
            )
            if old:
                if (
                    old["account_ref"],
                    old["endpoint"],
                    old["params_hash"],
                    old["run_id"],
                    old["slot"],
                    old["retry_of"],
                ) != (
                    self.account_ref,
                    endpoint,
                    params_hash,
                    self.run_id,
                    slot,
                    retry_of,
                ):
                    raise ProviderBudgetError("PROVIDER_REQUEST_ID_CONFLICT")
                return False
            now = await self.clock(db)
            policy = (
                (
                    await db.execute(
                        text("""SELECT * FROM provider_budget_policies
                WHERE account_ref=:account AND valid_from<=:now AND valid_until>:now ORDER BY id DESC LIMIT 1"""),
                        {"account": self.account_ref, "now": now},
                    )
                )
                .mappings()
                .first()
            )
            if (
                policy
                and self.manifest_hash is not None
                and policy["manifest_hash"] != self.manifest_hash
            ):
                raise ProviderBudgetError("PROVIDER_MANIFEST_NOT_APPROVED")
            if not policy:
                raise ProviderBudgetError("PROVIDER_BUDGET_NOT_APPROVED")
            start = datetime.combine(
                now.astimezone(MARKET_ZONE).date(), datetime.min.time(), MARKET_ZONE
            )
            counts = (
                (
                    await db.execute(
                        text("""SELECT count(*) AS daily,
                count(*) FILTER(WHERE reserved_at>:minute) AS minute FROM provider_requests
                WHERE account_ref=:account AND reserved_at>=:start"""),
                        {
                            "account": self.account_ref,
                            "start": start,
                            "minute": now - timedelta(minutes=1),
                        },
                    )
                )
                .mappings()
                .one()
            )
            # Rolling minute also crosses midnight; count it independently.
            minute = await db.scalar(
                text(
                    "SELECT count(*) FROM provider_requests WHERE account_ref=:a AND reserved_at>:t"
                ),
                {"a": self.account_ref, "t": now - timedelta(minutes=1)},
            )
            if (
                counts["daily"] >= policy["daily_limit"]
                or minute >= policy["minute_limit"]
            ):
                raise ProviderBudgetError("PROVIDER_BUDGET_EXHAUSTED")
            if self.run_id is not None:
                from app.models.industry_publication import IndustryCollectionRun as Run
                from app.services.industry_publication_repository import job_lock

                active = await db.get(Run, self.lease_run_id)
                if active is None:
                    raise ProviderBudgetError("PROVIDER_LEASE_REQUIRED")
                await job_lock(db, active.trade_date)
                await db.refresh(active)
                latest = await db.scalar(
                    text(
                        "SELECT max(fencing_token) FROM industry_collection_runs WHERE dataset_key=:d AND trade_date=:t"
                    ),
                    {"d": active.dataset_key, "t": active.trade_date},
                )
                if (
                    active.fencing_token != self.fencing_token
                    or self.fencing_token != latest
                    or active.lease_expires_at <= now
                    or active.status not in ("collecting", "validating", "ready")
                ):
                    raise ProviderBudgetError("PROVIDER_LEASE_STALE")
                if (active.requests.get('manifest_hash')!=self.manifest_hash
                        or active.requests.get('max_requests')!=self.max_run_requests):
                    raise ProviderBudgetError('PROVIDER_RUN_MANIFEST_MISMATCH')
                await db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": f"provider:run:{self.run_id}"},
                )
                if type(self.max_run_requests) is not int or self.max_run_requests < 1:
                    raise ProviderBudgetError("PROVIDER_RUN_BUDGET_REQUIRED")
                usage = await db.scalar(
                    text("SELECT count(*) FROM provider_requests WHERE run_id=:id"),
                    {"id": self.run_id},
                )
                if usage >= self.max_run_requests:
                    raise ProviderBudgetError("PROVIDER_RUN_BUDGET_EXHAUSTED")
            if retry_of is not None:
                prior = (
                    (
                        await db.execute(
                            text("""SELECT r.account_ref,r.endpoint,r.params_hash,o.status,o.category
                    FROM provider_requests r LEFT JOIN LATERAL (SELECT * FROM provider_request_outcomes
                    WHERE request_id=r.id ORDER BY id DESC LIMIT 1) o ON true WHERE r.id=:id"""),
                            {"id": retry_of},
                        )
                    )
                    .mappings()
                    .first()
                )
                if not prior or (
                    prior["account_ref"],
                    prior["endpoint"],
                    prior["params_hash"],
                    prior["status"],
                    prior["category"],
                ) != (
                    self.account_ref,
                    endpoint,
                    params_hash,
                    "failed",
                    "rate_limited",
                ):
                    raise ProviderBudgetError("PROVIDER_RETRY_NOT_REGISTERED")
                retries = await db.scalar(
                    text("SELECT count(*) FROM provider_requests WHERE retry_of=:id"),
                    {"id": retry_of},
                )
                if retries:
                    raise ProviderBudgetError("PROVIDER_RETRY_ALREADY_USED")
            await db.execute(
                text("""INSERT INTO provider_requests
                (id,account_ref,policy_id,endpoint,params_hash,run_id,slot,retry_of,reserved_at)
                VALUES(:id,:account,:policy,:endpoint,:hash,:run,:slot,:retry,:now)"""),
                {
                    "id": request_id,
                    "account": self.account_ref,
                    "policy": policy["id"],
                    "endpoint": endpoint,
                    "hash": params_hash,
                    "run": self.run_id,
                    "slot": slot,
                    "retry": retry_of,
                    "now": now,
                },
            )
        # If COMMIT raises, True is never returned. Recovery only reads this ID.
        return True

    async def outcome(
        self,
        request_id: UUID,
        status: str,
        category: str,
        receipt_ref: str | None = None,
    ) -> None:
        if (
            status not in ("completed", "failed", "unknown")
            or not re.fullmatch(r"[a-z_]{1,64}", category)
            or receipt_ref is not None
            and not HASH.fullmatch(receipt_ref)
        ):
            raise ProviderBudgetError("PROVIDER_OUTCOME_INVALID")
        async with self.sessions() as db, db.begin():
            await guard(db)
            row = await db.scalar(
                text("SELECT account_ref FROM provider_requests WHERE id=:id"),
                {"id": request_id},
            )
            if row != self.account_ref:
                raise ProviderBudgetError("PROVIDER_REQUEST_SCOPE_MISMATCH")
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": f"provider:request:{request_id}"},
            )
            credential = await db.scalar(
                text(
                    "SELECT account_ref FROM provider_credentials WHERE token_hash=:key"
                ),
                {"key": self.token_hash},
            )
            if credential != self.account_ref:
                raise ProviderBudgetError("PROVIDER_CREDENTIAL_SCOPE_MISMATCH")
            old = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM provider_request_outcomes WHERE request_id=:id ORDER BY id DESC LIMIT 1"
                        ),
                        {"id": request_id},
                    )
                )
                .mappings()
                .first()
            )
            if old and old["status"] in ("completed", "failed"):
                if status == "unknown":
                    return
                if (old["status"], old["category"], old["receipt_ref"]) != (
                    status,
                    category,
                    receipt_ref,
                ):
                    raise ProviderBudgetError("PROVIDER_OUTCOME_CONFLICT")
                return
            await db.execute(
                text("""INSERT INTO provider_request_outcomes(request_id,status,category,receipt_ref)
                VALUES(:id,:status,:category,:ref) ON CONFLICT(request_id,status) DO NOTHING"""),
                {
                    "id": request_id,
                    "status": status,
                    "category": category,
                    "ref": receipt_ref,
                },
            )

    async def lookup(self, request_id: UUID) -> dict[str, Any] | None:
        async with self.sessions() as db:
            await guard(db)
            row = (
                (
                    await db.execute(
                        text("""SELECT r.*,o.status,o.category,o.receipt_ref FROM provider_requests r
                LEFT JOIN LATERAL(SELECT * FROM provider_request_outcomes WHERE request_id=r.id
                ORDER BY id DESC LIMIT 1) o ON true WHERE r.id=:id AND r.account_ref=:a"""),
                        {"id": request_id, "a": self.account_ref},
                    )
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None


async def approve_policy(
    sessions: async_sessionmaker[AsyncSession],
    *,
    account_ref: str,
    token: str,
    daily_limit: int,
    minute_limit: int,
    valid_from: datetime,
    valid_until: datetime,
    approved_by: str,
    manifest_hash: str,
) -> int:
    """Privileged provisioning only. Never called by startup, chat or collector.

    Token fingerprints bind rotation keys to one stable account; all versions
    count the same reservation history. No token or request parameters are stored.
    """
    if (
        not HASH.fullmatch(account_ref)
        or not HASH.fullmatch(manifest_hash)
        or not token
        or type(daily_limit) is not int
        or not 1 <= daily_limit <= 100000
        or type(minute_limit) is not int
        or not 1 <= minute_limit <= 10000
        or valid_from.utcoffset() is None
        or valid_until.utcoffset() is None
        or not timedelta(0) < valid_until - valid_from <= timedelta(days=7)
        or not 1 <= len(approved_by) <= 128
    ):
        raise ProviderBudgetError("PROVIDER_POLICY_INVALID")
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    async with sessions() as db, db.begin():
        await guard(db)
        for key in (
            f"provider:credential:{fingerprint}",
            f"provider:account:{account_ref}",
        ):
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": key},
            )
        old = await db.scalar(
            text("SELECT account_ref FROM provider_credentials WHERE token_hash=:key"),
            {"key": fingerprint},
        )
        if old is not None and old != account_ref:
            raise ProviderBudgetError("PROVIDER_CREDENTIAL_ALREADY_BOUND")
        await db.execute(
            text(
                "INSERT INTO provider_accounts(account_ref) VALUES(:a) ON CONFLICT DO NOTHING"
            ),
            {"a": account_ref},
        )
        await db.execute(
            text(
                "INSERT INTO provider_credentials(token_hash,account_ref) VALUES(:t,:a) ON CONFLICT DO NOTHING"
            ),
            {"t": fingerprint, "a": account_ref},
        )
        return await db.scalar(
            text("""INSERT INTO provider_budget_policies
            (account_ref,daily_limit,minute_limit,valid_from,valid_until,approved_by,manifest_hash)
            VALUES(:a,:d,:m,:start,:end,:actor,:hash) RETURNING id"""),
            {
                "a": account_ref,
                "d": daily_limit,
                "m": minute_limit,
                "start": valid_from,
                "end": valid_until,
                "actor": approved_by,
                "hash": manifest_hash,
            },
        )
