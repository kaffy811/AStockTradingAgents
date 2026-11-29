"""Plan or run a finite shadow collector. Execution never promotes production."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services.industry_collector import CollectorManifest, IndustryCollector
from app.services.industry_source_archive import PrivateSourceArchive, decode_json
from app.services.industry_publication_repository import (
    IndustryPublicationRepository,
    Claim,
)
from app.services.industry_run_lifecycle import inspect_run, RunLifecycle
from app.models.industry_publication import IndustryCollectionRun as Run
from app.services.industry_publication_quality import digest


def private_bytes(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 8 * 1024 * 1024
        ):
            raise ValueError("PRIVATE_CONFIG_REQUIRED")
        return os.read(fd, 8 * 1024 * 1024 + 1)
    finally:
        os.close(fd)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--status-run", type=UUID)
    parser.add_argument("--cancel-run", type=UUID)
    parser.add_argument("--confirm-dead-run", type=UUID)
    parser.add_argument("--actor")
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--request-id", type=UUID)
    parser.add_argument("--resume-run", type=UUID)
    parser.add_argument("--retry-slot")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--signing-key-file", type=Path)
    args = parser.parse_args()
    control = args.status_run or args.cancel_run or args.confirm_dead_run
    if control:
        if (
            sum(
                bool(x)
                for x in (args.status_run, args.cancel_run, args.confirm_dead_run)
            )
            != 1
        ):
            parser.error("ONE_CONTROL_REQUIRED")

        async def operate():
            repo = IndustryPublicationRepository(AsyncSessionLocal, enabled=True)
            if args.status_run:
                return await inspect_run(repo, control)
            async with AsyncSessionLocal() as db:
                await repo._guard(db)
                row = await db.get(Run, control)
                if row is None:
                    raise ValueError("RUN_NOT_FOUND")
                claim = Claim(row.id, row.fencing_token, row.status, False)
            if args.cancel_run:
                return {"status": await repo.cancel(claim)}
            if not args.actor or not args.archive or not args.signing_key_file:
                parser.error("DEATH_CONFIRMATION_CONFIG_REQUIRED")
            with PrivateSourceArchive(
                args.archive, private_bytes(args.signing_key_file)
            ) as archive:
                return {
                    "certificate_ref": await RunLifecycle(repo).confirm_dead(
                        claim, archive, args.actor
                    )
                }

        print(json.dumps(asyncio.run(operate()), ensure_ascii=False))
        return
    if not args.manifest or not args.manifest_sha256:
        parser.error("MANIFEST_REQUIRED")
    raw = private_bytes(args.manifest)
    if hashlib.sha256(raw).hexdigest() != args.manifest_sha256:
        parser.error("MANIFEST_DIGEST_MISMATCH")
    manifest = CollectorManifest.model_validate(decode_json(raw))
    if not args.execute:
        print(
            json.dumps(
                {
                    "execute": False,
                    "planned_requests": len(manifest.plan()),
                    "max_requests": manifest.max_requests,
                    "schema": manifest.schema_version,
                    "canonical_manifest_hash": digest(manifest.model_dump(mode="json")),
                    "trade_date": manifest.trade_date.isoformat(),
                    "promote_production": False,
                    "provider_calls": 0,
                }
            )
        )
        return
    if not settings.industry_collection_v2_enabled:
        parser.error("INDUSTRY_COLLECTION_V2_DISABLED")
    if (
        not args.request_id
        or not args.archive
        or not args.signing_key_file
        or settings.tushare_account_ref != manifest.account_ref
        or os.environ.get("APP_IMAGE_SHA256") != manifest.image_sha256
        or os.environ.get("RELEASE_ID") != manifest.release_id
    ):
        parser.error("FIXED_EXECUTION_IDENTITY_REQUIRED")
    with PrivateSourceArchive(
        args.archive, private_bytes(args.signing_key_file)
    ) as archive:
        collector = IndustryCollector(
            AsyncSessionLocal, archive, manifest, settings.tushare_token or ""
        )
        try:
            result = asyncio.run(
                collector.execute(
                    args.request_id,
                    resume_run=args.resume_run,
                    retry_slot=args.retry_slot,
                )
            )
            print(json.dumps(result, ensure_ascii=False))
        except Exception as exc:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "error_class": type(exc).__name__,
                        "detail": "See private request/run ledger; no automatic retry.",
                    }
                )
            )
            raise SystemExit(1)


if __name__ == "__main__":
    main()
