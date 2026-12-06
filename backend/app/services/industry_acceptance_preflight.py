"""Read-only preparation checks. Never approves collection or production release."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
from typing import Any

from app.services.industry_collector import CollectorManifest, verify_independent_scope
from app.services.industry_source_admission import ArchivedInputAdmission
from app.services.industry_source_archive import PrivateSourceArchive, decode_json
from app.services.industry_publication_quality import digest


def private_bytes(path: Path) -> bytes:
    if any(p.is_symlink() for p in (path, *path.absolute().parents)):
        raise ValueError("PRIVATE_FILE_SYMLINK_FORBIDDEN")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 8 * 1024 * 1024
        ):
            raise ValueError("PRIVATE_FILE_REQUIRED")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read(8 * 1024 * 1024 + 1)
    finally:
        os.close(fd)


def preflight(
    *,
    manifest_path: Path | None = None,
    expected_sha256: str | None = None,
    archive_path: Path | None = None,
    key_path: Path | None = None,
    inventory_path: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("AWARE_PREFLIGHT_TIME_REQUIRED")
    checks = []

    def add(name, status, reason):
        checks.append({"check": name, "status": status, "reason": reason})

    manifest = None
    plan = []
    if manifest_path is None:
        add("manifest", "blocked", "MANIFEST_NOT_PROVIDED")
    else:
        try:
            raw = private_bytes(manifest_path)
            if (
                not expected_sha256
                or hashlib.sha256(raw).hexdigest() != expected_sha256
            ):
                raise ValueError("MANIFEST_PIN_MISMATCH")
            manifest = CollectorManifest.model_validate(decode_json(raw))
            plan = manifest.plan()
            if (
                len({s[0] for s in plan}) != len(plan)
                or len(plan) > manifest.max_requests
            ):
                raise ValueError("REQUEST_PLAN_EXCEEDS_BUDGET")
            add("manifest", "passed", "PINNED_FINITE_REQUEST_PLAN")
            add(
                "window",
                "passed"
                if manifest.window_start <= now < manifest.window_end
                else "blocked",
                "IN_WINDOW"
                if manifest.window_start <= now < manifest.window_end
                else "WINDOW_NOT_CURRENT",
            )
        except Exception:
            manifest = None
            add("manifest", "blocked", "MANIFEST_OR_REQUEST_PLAN_INVALID")
    if manifest is not None and archive_path is not None and key_path is not None:
        try:
            if not archive_path.is_dir():
                raise ValueError("ARCHIVE_NOT_INITIALIZED")
            with PrivateSourceArchive(archive_path, private_bytes(key_path)) as archive:
                ArchivedInputAdmission(
                    archive,
                    manifest.profile,
                    account_ref=manifest.account_ref,
                    release_id=manifest.release_id,
                    image_sha256=manifest.image_sha256,
                    manifest_sha256=digest(manifest.model_dump(mode="json")),
                )
                verify_independent_scope(archive, manifest)
            add(
                "source_materials",
                "passed",
                "REGISTERED_FILES_AND_SCOPE_STRUCTURE_CHECKED",
            )
        except Exception:
            add("source_materials", "blocked", "ARCHIVE_PROFILE_OR_SCOPE_UNVERIFIED")
    else:
        add("source_materials", "blocked", "SOURCE_MATERIAL_PATHS_NOT_PROVIDED")
    if inventory_path is None:
        add("runtime_inventory", "blocked", "SERVER_PRIVATE_INVENTORY_NOT_PROVIDED")
    else:
        try:
            inventory = decode_json(private_bytes(inventory_path))
            if (
                inventory.get("version") != 1
                or inventory.get("configuration_changes") is not False
            ):
                raise ValueError("INVENTORY_INVALID")
            applications = [
                c.get("application")
                for c in inventory["containers"]
                if c.get("running")
                and c.get("service")
                in ("backend", "candidate-api", "worker", "collector")
            ]
            if not applications or any(
                not isinstance(a, dict)
                or not a.get("transaction_read_only")
                or a.get("schema_revisions") != ["j4e5f6g7h8i9"]
                or not a.get("budget_tables_present")
                or not a.get("credential_bound_to_configured_scope")
                or not a.get("active_budget_policy")
                for a in applications
            ):
                add("runtime_inventory", "blocked", "J4_BUDGET_OR_BINDING_NOT_VERIFIED")
            else:
                identities = {a.get("authority_identity_tag") for a in applications}
                if None in identities or len(identities) != 1:
                    add(
                        "runtime_inventory",
                        "blocked",
                        "SHARED_AUTHORITY_NOT_ESTABLISHED",
                    )
                else:
                    add(
                        "runtime_inventory",
                        "needs_review",
                        "ONE_HOST_OBSERVATIONS_REQUIRE_SCOPE_REVIEW",
                    )
        except Exception:
            add("runtime_inventory", "blocked", "PRIVATE_INVENTORY_INVALID")
    add(
        "independent_material_review",
        "needs_review",
        "SIGNATURE_AND_ROW_MAPPING_NEED_REAL_REVIEW",
    )
    add(
        "target_recovery_and_rollback",
        "not_run",
        "FIXED_TARGET_IMAGES_AND_PLATFORM_PROOF_REQUIRED",
    )
    add("real_supplier_and_login", "not_run", "NO_REAL_COLLECTION_OR_LOGIN_PERFORMED")
    return {
        "version": 1,
        "kind": "industry_acceptance_preflight",
        "observed_at": now.isoformat(),
        "status": "blocked"
        if any(c["status"] == "blocked" for c in checks)
        else "needs_review",
        "checks": checks,
        "planned_requests": len(plan) if manifest is not None else None,
        "canonical_manifest_hash": digest(manifest.model_dump(mode="json"))
        if manifest
        else None,
        "collection_approved": False,
        "production_release_approved": False,
        "provider_calls": 0,
        "model_calls": 0,
        "configuration_changes": False,
    }
