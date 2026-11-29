"""Bounded real collector. No scheduler, automatic retry or production promote."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID, uuid5

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from typing import Callable, Awaitable

from app.core.config import settings
from app.models.industry_publication import (
    IndustryCollectionRun as Run,
    IndustryPublication as Publication,
)
from app.datasource.industry_source_client import (
    ArchivedTushareClient,
    SourceFailure,
    parse_response,
)
from app.services.industry_publication_quality import HASH, L1, digest
from app.services.industry_publication_repository import (
    IndustryPublicationRepository,
    PublicationStateError,
)
from app.services.industry_source_archive import PrivateSourceArchive
from app.services.industry_source_admission import ArchivedInputAdmission, SourceProfile
from app.services.industry_run_lifecycle import RunLifecycle, linux_identity
from app.services.provider_request_budget import (
    PostgresAccountPermit,
    SCHEMA,
)
from app.services.chat_industry_ranking import MARKET_ZONE


class CollectorManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    purpose: Literal["shadow_acceptance"] = "shadow_acceptance"
    account_ref: str = Field(pattern=HASH)
    release_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,96}$")
    image_sha256: str = Field(pattern=HASH)
    schema_version: Literal["j4e5f6g7h8i9"] = SCHEMA
    trade_date: date
    window_start: AwareDatetime
    window_end: AwareDatetime
    max_requests: int = Field(ge=1, le=300)
    max_seconds: int = Field(ge=1, le=900)
    profile: SourceProfile
    independent_scope_ref: str = Field(pattern=HASH)

    @model_validator(mode="after")
    def bounded_window(self):
        if (
            not self.window_start < self.window_end
            or self.window_end - self.window_start > timedelta(hours=2)
            or self.window_start.astimezone(MARKET_ZONE).date() != self.trade_date
            or self.window_end.astimezone(MARKET_ZONE).date() != self.trade_date
            or self.window_start.astimezone(MARKET_ZONE).hour < 16
        ):
            raise ValueError("BOUNDED_SAME_DAY_EOD_WINDOW_REQUIRED")
        return self

    def plan(self) -> list[tuple[str, str, dict[str, str]]]:
        day = self.trade_date.strftime("%Y%m%d")
        slots = [
            (
                "calendar",
                "trade_cal",
                {"exchange": "SSE", "start_date": day, "end_date": day},
            ),
            ("class_l1", "index_classify", {"level": "L1", "src": "SW2021"}),
            ("class_l2", "index_classify", {"level": "L2", "src": "SW2021"}),
        ]
        slots += [
            (
                f"master_{exchange}_{status}",
                "stock_basic",
                {
                    "list_status": status,
                    **({"exchange": exchange} if exchange != "all" else {}),
                },
            )
            for status in ("L", "P")
            for exchange in ("all", "SSE", "SZSE", "BSE")
        ]
        slots += [
            ("suspensions", "suspend_d", {"trade_date": day, "suspend_type": "S"}),
            ("daily", "daily", {"trade_date": day}),
        ]
        for code in sorted(L1):
            slots.append(
                (
                    f"member_{code}",
                    "index_member_all",
                    {"l1_code": code + ".SI", "is_new": "Y"},
                )
            )
            slots += [
                (
                    f"child_{row['index_code'][:6]}",
                    "index_member_all",
                    {"l2_code": row["index_code"], "is_new": "Y"},
                )
                for row in sorted(
                    self.profile.catalogue_l2, key=lambda r: r["index_code"]
                )
                if row["parent_code"].removesuffix(".SI") == code
            ]
        return slots


def verify_independent_scope(
    archive: PrivateSourceArchive, manifest: CollectorManifest
) -> dict:
    scope = archive.read_signed("bundle", manifest.independent_scope_ref)
    if (
        scope.get("kind") != "independent_scope_v1"
        or scope.get("trade_date") != manifest.trade_date.isoformat()
        or scope.get("profile_ref") != digest(manifest.profile.model_dump(mode="json"))
        or not isinstance(scope.get("reviewed_by"), str)
        or not scope["reviewed_by"]
        or not isinstance(scope.get("security_codes"), list)
        or not scope["security_codes"]
        or len(set(scope["security_codes"])) != len(scope["security_codes"])
        or set(scope.get("memberships", {})) != set(L1)
        or not scope.get("sources")
    ):
        raise PublicationStateError("INDEPENDENT_SCOPE_REQUIRED")
    from urllib.parse import urlparse

    for source in scope["sources"]:
        url = urlparse(source["url"])
        if (
            url.scheme != "https"
            or url.username
            or url.password
            or url.hostname
            not in (
                "www.sse.com.cn",
                "www.szse.cn",
                "www.bse.cn",
                "www.swsresearch.com",
            )
        ):
            raise PublicationStateError("INDEPENDENT_SCOPE_SOURCE_INVALID")
        archive.read_raw(source["payload_sha256"])
    return scope


class IndustryCollector:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        archive: PrivateSourceArchive,
        manifest: CollectorManifest,
        token: str,
        *,
        _transport: httpx.AsyncBaseTransport | None = None,
        _worker: Callable[[], dict[str, Any]] = linux_identity,
        _clock: Callable[[AsyncSession], Awaitable[datetime]] | None = None,
        _http_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.sessions, self.archive, self.manifest, self.token = (
            sessions,
            archive,
            manifest,
            token,
        )
        self.manifest_hash = digest(manifest.model_dump(mode="json"))
        self.identity = {
            "account_ref": manifest.account_ref,
            "release_id": manifest.release_id,
            "image_sha256": manifest.image_sha256,
            "manifest_sha256": self.manifest_hash,
        }
        self.admission = ArchivedInputAdmission(
            archive, manifest.profile, **self.identity
        )
        kwargs = {"_clock": _clock} if _clock else {}
        self.repo = IndustryPublicationRepository(
            sessions, enabled=True, admission=self.admission, **kwargs
        )
        self.lifecycle = RunLifecycle(self.repo)
        self.transport, self.worker = _transport, _worker
        self.http_clock = _http_clock or (lambda: datetime.now(timezone.utc))

    async def execute(
        self,
        request_id: UUID,
        *,
        resume_run: UUID | None = None,
        retry_slot: str | None = None,
    ) -> dict:
        if not settings.industry_collection_v2_enabled:
            raise PublicationStateError("INDUSTRY_COLLECTION_V2_DISABLED")
        m = self.manifest
        plan = m.plan()
        if (
            len({slot for slot, _, _ in plan}) != len(plan)
            or len(plan) > m.max_requests
        ):
            raise PublicationStateError("INDUSTRY_REQUEST_PLAN_EXCEEDS_BUDGET")
        async with self.sessions() as db:
            await self.repo._guard(db)
            existing = await db.scalar(select(Run).where(Run.request_id == request_id))
            if existing is not None:
                if (
                    existing.spec_hash != self.manifest_hash
                    or existing.trade_date != m.trade_date
                ):
                    raise PublicationStateError("INDUSTRY_REQUEST_ID_CONFLICT")
                return {
                    "run_id": str(existing.id),
                    "status": existing.status,
                    "replayed": True,
                    "provider_calls": 0,
                }
            now = await self.repo.clock(db)
            if (
                not m.window_start <= now < m.window_end
                or m.window_end - m.window_start > timedelta(hours=2)
                or now.astimezone(MARKET_ZONE).date() != m.trade_date
                or now.astimezone(MARKET_ZONE).hour < 16
            ):
                raise PublicationStateError("INDUSTRY_COLLECTION_WINDOW_CLOSED")
            parent = await db.get(Run, resume_run) if resume_run else None
            if resume_run and (
                parent is None
                or parent.trade_date != m.trade_date
                or parent.spec_hash != self.manifest_hash
            ):
                raise PublicationStateError("INDUSTRY_RECOVERY_SCOPE_MISMATCH")
            root = (
                UUID(parent.requests.get("budget_root", str(parent.id)))
                if parent
                else None
            )
        worker = (
            self.worker()
        )  # Unsupported namespace/platform stops before quota/HTTP.
        deadline = min(m.window_end, now + timedelta(seconds=m.max_seconds))
        claim = await self.repo.claim(
            request_id,
            m.trade_date,
            self.manifest_hash,
            recovered_run_id=resume_run,
            initial_metadata={
                "manifest_hash": self.manifest_hash,
                "worker": worker,
                "deadline": deadline.isoformat(),
                "budget_root": str(root) if root else None,
                "max_requests": m.max_requests,
                "slots": {},
            },
        )
        if not claim.should_collect:
            return {
                "run_id": str(claim.run_id),
                "status": claim.status,
                "replayed": True,
                "provider_calls": 0,
            }
        root = root or claim.run_id
        receipts = {}
        actual_calls = 0
        failed_sectors = set()
        child_sector = {
            row["index_code"][:6]: row["parent_code"].removesuffix(".SI")
            for row in m.profile.catalogue_l2
        }

        async def work() -> dict:
            nonlocal actual_calls
            for slot, api, params in plan:
                sector = (
                    slot.removeprefix("member_")
                    if slot.startswith("member_")
                    else child_sector.get(slot.removeprefix("child_"))
                    if slot.startswith("child_")
                    else None
                )
                if slot.startswith("child_") and sector in failed_sectors:
                    continue
                await self.lifecycle.renew(claim)
                permit = PostgresAccountPermit(
                    self.sessions,
                    m.account_ref,
                    self.token,
                    run_id=root,
                    max_run_requests=m.max_requests,
                    lease_run_id=claim.run_id,
                    fencing_token=claim.fencing_token,
                    bound_slot=slot,
                    manifest_hash=self.manifest_hash,
                    _clock=self.repo.clock,
                )
                request = uuid5(root, slot + ":0")
                # Recover the latest registered request for this stable slot.
                async with self.sessions() as db:
                    last = await db.scalar(
                        text(
                            "SELECT id FROM provider_requests WHERE run_id=:root AND slot=:slot ORDER BY reserved_at DESC,id DESC LIMIT 1"
                        ),
                        {"root": root, "slot": slot},
                    )
                old = await permit.lookup(last or request)
                if old:
                    if old["status"] == "completed" and old["receipt_ref"]:
                        receipt = old["receipt_ref"]
                        request = old["id"]
                    elif (
                        old["status"] == "failed"
                        and old["category"] == "rate_limited"
                        and retry_slot == slot
                    ):
                        permit.retry_of = old["id"]
                        request = uuid5(root, f"{slot}:retry:{old['id']}")
                        receipt = None
                    else:
                        raise PublicationStateError(
                            "INDUSTRY_REQUEST_NEEDS_RECONCILIATION"
                        )
                else:
                    receipt = None
                if receipt is None:
                    client = ArchivedTushareClient(
                        self.token,
                        self.archive,
                        permit,
                        **self.identity,
                        transport=self.transport,
                        _clock=self.http_clock,
                    )
                    try:
                        receipt = await client.fetch(request, api, params)
                    except SourceFailure as exc:
                        if (
                            not sector
                            or not exc.receipt_ref
                            or exc.category
                            not in (
                                "permission_denied",
                                "provider_error",
                                "response_schema_invalid",
                                "truncation_suspected",
                            )
                        ):
                            raise
                        receipt = exc.receipt_ref
                        failed_sectors.add(sector)
                    actual_calls += 1
                receipt_data = self.archive.read_signed("receipt", receipt)
                if (
                    receipt_data["request_id"] != str(request)
                    or receipt_data["endpoint"] != api
                    or receipt_data["params"] != params
                    or any(receipt_data[k] != v for k, v in self.identity.items())
                ):
                    raise PublicationStateError("INDUSTRY_RECEIPT_BINDING_INVALID")
                receipts[slot] = receipt
                await self.lifecycle.checkpoint(claim, slot, receipt, "collection")
                if slot == "calendar":
                    rows, _, _ = parse_response(
                        api,
                        receipt_data["http_status"],
                        self.archive.read_raw(receipt_data["payload_sha256"]),
                    )
                    if (
                        len(rows) == 1
                        and type(rows[0]["is_open"]) is int
                        and rows[0]["is_open"] == 0
                    ):
                        await self.lifecycle.finish(
                            claim, "market_closed", "MARKET_CLOSED", "calendar"
                        )
                        return {
                            "run_id": str(claim.run_id),
                            "status": "market_closed",
                            "provider_calls": actual_calls,
                        }
                    scope = verify_independent_scope(self.archive, m)
            memberships = {
                code: {
                    "parent": receipts[f"member_{code}"],
                    "children": {
                        row["index_code"]: receipts[f"child_{row['index_code'][:6]}"]
                        for row in m.profile.catalogue_l2
                        if row["parent_code"].removesuffix(".SI") == code
                        and f"child_{row['index_code'][:6]}" in receipts
                    },
                }
                for code in L1
            }
            bundle = {
                "version": 1,
                "trade_date": m.trade_date.strftime("%Y%m%d"),
                "profile_ref": digest(m.profile.model_dump(mode="json")),
                "calendar": receipts["calendar"],
                "classification_l1": receipts["class_l1"],
                "classification_l2": receipts["class_l2"],
                "master": {
                    f"{ex}:{st}": receipts[f"master_{ex}_{st}"]
                    for st in ("L", "P")
                    for ex in ("all", "SSE", "SZSE", "BSE")
                },
                "memberships": memberships,
                "daily": receipts["daily"],
                "suspensions": receipts["suspensions"],
            }
            bundle_ref = await asyncio.to_thread(
                self.archive.write_signed, "bundle", bundle
            )
            async with self.sessions() as db:
                cutoff = await self.repo.clock(db)
            data = await self.admission.admit(bundle_ref, cutoff)
            if set(data.security_master_codes) != set(scope["security_codes"]):
                raise PublicationStateError("INDEPENDENT_SECURITY_SCOPE_MISMATCH")
            for code, entry in data.membership.items():
                if {row["ts_code"] for row in entry.rows} != set(
                    scope["memberships"][code]
                ):
                    raise PublicationStateError("INDEPENDENT_MEMBERSHIP_SCOPE_MISMATCH")
            pub = await self.repo.seal_recorded_inputs(claim, data)
            async with self.sessions() as db:
                publication = await db.get(Publication, pub)
            return {
                "run_id": str(claim.run_id),
                "status": "ready",
                "publication_id": str(pub),
                "bundle_ref": bundle_ref,
                "provider_calls": actual_calls,
                "quality": publication.payload["quality"],
                "promoted": False,
            }

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(5)
                await self.lifecycle.renew(claim)

        task = asyncio.create_task(work())
        pulse = asyncio.create_task(heartbeat())
        try:
            async with asyncio.timeout(max(0.01, (deadline - now).total_seconds())):
                done, _ = await asyncio.wait(
                    (task, pulse), return_when=asyncio.FIRST_COMPLETED
                )
                if pulse in done:
                    await pulse
                return await task
        except BaseException as exc:
            task.cancel()
            category = (
                "COLLECTION_TIMEOUT"
                if isinstance(exc, TimeoutError)
                else "COLLECTION_CANCELLED"
                if isinstance(exc, asyncio.CancelledError)
                else "COLLECTION_FAILED"
            )
            await asyncio.gather(task, return_exceptions=True)
            await self.lifecycle.finish(
                claim,
                "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                category,
                "collection",
            )
            raise
        finally:
            pulse.cancel()
            await asyncio.gather(pulse, return_exceptions=True)
