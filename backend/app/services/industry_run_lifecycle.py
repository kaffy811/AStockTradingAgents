"""Bounded leases and Linux process-death confirmation, not lease-expiry guessing."""

from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import socket
from typing import Any
from uuid import UUID
import logging

log = logging.getLogger(__name__)

from sqlalchemy import text

from app.models.industry_publication import IndustryCollectionRun as Run
from app.services.industry_publication_repository import (
    Claim,
    IndustryPublicationRepository,
    PublicationStateError,
    job_lock,
)
from app.services.industry_source_archive import PrivateSourceArchive


def linux_identity(
    pid: int | None = None, *, _proc: Path = Path("/proc")
) -> dict[str, Any]:
    pid = os.getpid() if pid is None else pid
    try:
        boot = (_proc / "sys/kernel/random/boot_id").read_text().strip()
        namespace = os.stat(_proc / "self/ns/pid").st_ino
        content = (_proc / str(pid) / "stat").read_text()
        start = int(content[content.rindex(")") + 2 :].split()[19])
    except (OSError, ValueError, IndexError) as exc:
        raise PublicationStateError("LINUX_PROCESS_IDENTITY_UNAVAILABLE") from exc
    return {
        "host": socket.gethostname(),
        "boot_id": boot,
        "namespace": namespace,
        "pid": pid,
        "start_ticks": start,
    }


class RunLifecycle:
    def __init__(self, repository: IndustryPublicationRepository) -> None:
        self.repo = repository

    async def attach(
        self,
        claim: Claim,
        *,
        worker: dict[str, Any],
        deadline: datetime,
        manifest_hash: str,
        budget_root: str | None = None,
    ) -> None:
        async with self.repo.sessions.begin() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            if row is None:
                raise PublicationStateError("INDUSTRY_RUN_NOT_FOUND")
            await job_lock(db, row.trade_date)
            now = await self.repo.clock(db)
            row = await self.repo._live(db, claim.run_id, claim.fencing_token, now)
            if deadline.utcoffset() is None or not now < deadline <= now + timedelta(
                hours=2
            ):
                raise PublicationStateError("INDUSTRY_HARD_DEADLINE_INVALID")
            if row.requests.get("manifest_hash"):
                raise PublicationStateError("INDUSTRY_WORKER_ALREADY_ATTACHED")
            row.requests = {
                "manifest_hash": manifest_hash,
                "worker": worker,
                "deadline": deadline.isoformat(),
                "budget_root": budget_root or str(row.id),
                "slots": {},
            }
            row.lease_expires_at = min(row.lease_expires_at, deadline)

    async def renew(self, claim: Claim) -> None:
        async with self.repo.sessions.begin() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            if row is None:
                raise PublicationStateError("INDUSTRY_RUN_NOT_FOUND")
            await job_lock(db, row.trade_date)
            now = await self.repo.clock(db)
            row = await self.repo._live(db, claim.run_id, claim.fencing_token, now)
            deadline = datetime.fromisoformat(row.requests["deadline"])
            if deadline <= now:
                raise PublicationStateError("INDUSTRY_HARD_DEADLINE_EXPIRED")
            row.lease_expires_at = min(now + timedelta(minutes=15), deadline)
            await db.execute(
                text("""INSERT INTO industry_run_events(run_id,fencing_token,kind,actor,payload)
                VALUES(:id,:token,'renewed','collector',jsonb_build_object('expires_at',CAST(:expires AS text)))"""),
                {
                    "id": row.id,
                    "token": claim.fencing_token,
                    "expires": row.lease_expires_at.isoformat(),
                },
            )

    async def checkpoint(
        self, claim: Claim, slot: str, receipt: str, phase: str
    ) -> None:
        async with self.repo.sessions.begin() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            await job_lock(db, row.trade_date)
            row = await self.repo._live(
                db, claim.run_id, claim.fencing_token, await self.repo.clock(db)
            )
            progress = dict(row.requests)
            slots = dict(progress.get("slots", {}))
            if slot in slots and slots[slot] != receipt:
                raise PublicationStateError("INDUSTRY_SLOT_ALREADY_RECORDED")
            slots[slot] = receipt
            progress["slots"] = slots
            row.requests = progress
            row.phase = phase

    async def finish(self, claim: Claim, status: str, reason: str, phase: str) -> None:
        if status not in ("failed", "cancelled", "market_closed"):
            raise PublicationStateError("INDUSTRY_TERMINAL_STATUS_INVALID")
        async with self.repo.sessions.begin() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            await job_lock(db, row.trade_date)
            await db.refresh(row)
            if row.status not in ("collecting", "validating", "ready"):
                return
            latest = await db.scalar(
                text(
                    "SELECT max(fencing_token) FROM industry_collection_runs WHERE dataset_key=:d AND trade_date=:t"
                ),
                {"d": row.dataset_key, "t": row.trade_date},
            )
            if (
                row.fencing_token != claim.fencing_token
                or latest != claim.fencing_token
            ):
                raise PublicationStateError("INDUSTRY_STALE_FENCING_TOKEN")
            row.status, row.reason_code, row.phase, row.finished_at = (
                status,
                reason,
                phase,
                await self.repo.clock(db),
            )
            log.info(
                "industry_run_terminal run_id=%s status=%s reason=%s",
                row.id,
                status,
                reason,
            )

    async def confirm_dead(
        self,
        claim: Claim,
        archive: PrivateSourceArchive,
        actor: str,
        *,
        _proc: Path = Path("/proc"),
    ) -> str:
        async with self.repo.sessions() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            if row is None or row.fencing_token != claim.fencing_token:
                raise PublicationStateError("INDUSTRY_RUN_NOT_FOUND")
            worker, now = row.requests.get("worker"), await self.repo.clock(db)
            if not worker or row.lease_expires_at > now:
                raise PublicationStateError("INDUSTRY_DEATH_CONFIRMATION_NOT_ALLOWED")
        # Namespace/boot identity must be independently observable here. A new
        # container namespace cannot certify that a different one has stopped.
        try:
            boot = (_proc / "sys/kernel/random/boot_id").read_text().strip()
            namespace = os.stat(_proc / "self/ns/pid").st_ino
            if (worker["host"], worker["boot_id"], worker["namespace"]) != (
                socket.gethostname(),
                boot,
                namespace,
            ):
                raise PublicationStateError("INDUSTRY_PROCESS_SCOPE_UNVERIFIABLE")
            process_file = _proc / str(worker["pid"]) / "stat"
            try:
                content = process_file.read_text()
                active_start = int(content[content.rindex(")") + 2 :].split()[19])
            except FileNotFoundError:
                active_start = None
            if active_start == worker["start_ticks"]:
                raise PublicationStateError("INDUSTRY_PROCESS_STILL_ALIVE")
        except PublicationStateError:
            raise
        except (OSError, ValueError, IndexError, KeyError) as exc:
            raise PublicationStateError("INDUSTRY_PROCESS_SCOPE_UNVERIFIABLE") from exc
        certificate = archive.write_signed(
            "bundle",
            {
                "kind": "process_death",
                "run_id": str(claim.run_id),
                "fencing_token": claim.fencing_token,
                "worker": worker,
                "observed_at": now.isoformat(),
                "actor": actor,
            },
        )
        async with self.repo.sessions.begin() as db:
            await self.repo._guard(db)
            row = await db.get(Run, claim.run_id)
            await job_lock(db, row.trade_date)
            await db.refresh(row)
            if (
                row.fencing_token != claim.fencing_token
                or row.lease_expires_at > await self.repo.clock(db)
            ):
                raise PublicationStateError("INDUSTRY_DEATH_CONFIRMATION_NOT_ALLOWED")
            await db.execute(
                text("""INSERT INTO industry_run_events(run_id,fencing_token,kind,actor,payload)
                VALUES(:id,:token,'death_confirmed',:actor,jsonb_build_object('certificate_ref',CAST(:ref AS text)))"""),
                {
                    "id": row.id,
                    "token": claim.fencing_token,
                    "actor": actor,
                    "ref": certificate,
                },
            )
        return certificate


async def inspect_run(
    repository: IndustryPublicationRepository, run_id: UUID
) -> dict[str, Any]:
    async with repository.sessions() as db:
        await repository._guard(db)
        row = await db.get(Run, run_id)
        if row is None:
            raise PublicationStateError("INDUSTRY_RUN_NOT_FOUND")
        root = row.requests.get("budget_root", str(row.id))
        usage = (
            (
                await db.execute(
                    text("""SELECT r.endpoint,count(*) AS reserved,
            count(*) FILTER(WHERE o.status='completed') AS completed,
            count(*) FILTER(WHERE o.status='failed') AS failed,
            count(*) FILTER(WHERE o.status IS NULL OR o.status='unknown') AS unknown
            FROM provider_requests r LEFT JOIN LATERAL(SELECT status FROM provider_request_outcomes
            WHERE request_id=r.id ORDER BY id DESC LIMIT 1) o ON true
            WHERE r.run_id=:id GROUP BY r.endpoint ORDER BY r.endpoint"""),
                    {"id": UUID(root)},
                )
            )
            .mappings()
            .all()
        )
        errors = (
            (
                await db.execute(
                    text("""SELECT r.endpoint,coalesce(o.status,'unknown') AS status,
            coalesce(o.category,'response_unconfirmed') AS category,count(*) AS attempts
            FROM provider_requests r LEFT JOIN LATERAL(SELECT status,category FROM provider_request_outcomes
            WHERE request_id=r.id ORDER BY id DESC LIMIT 1) o ON true
            WHERE r.run_id=:id GROUP BY r.endpoint,o.status,o.category ORDER BY r.endpoint"""),
                    {"id": UUID(root)},
                )
            )
            .mappings()
            .all()
        )
        return {
            "run_id": str(row.id),
            "status": row.status,
            "phase": row.phase,
            "reason_code": row.reason_code,
            "trade_date": row.trade_date.isoformat(),
            "fencing_token": row.fencing_token,
            "lease_expires_at": row.lease_expires_at.isoformat(),
            "budget_root": root,
            "requests": [dict(u) for u in usage],
            "request_outcomes": [dict(u) for u in errors],
            "quality": row.quality,
            "status_query_source_calls": 0,
            "status_query_model_calls": 0,
        }
