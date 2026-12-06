"""Check-only source/budget review; no HTTP, database writes, or approvals.

Run with private server artifacts. This tool cannot dispatch the proposed calls.
Unknown source material remains unknown; an expired active policy is reported
separately from the validity of a proposed renewal.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from zoneinfo import ZoneInfo

MARKET_ZONE = ZoneInfo("Asia/Shanghai")
HASH = re.compile(r"[a-f0-9]{64}")


def aware(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("AWARE_TIME_REQUIRED")
    return result


def read_private(path: Path) -> tuple[dict[str, Any], str]:
    if not path.is_absolute() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("PRIVATE_ABSOLUTE_FILE_REQUIRED")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1
                or info.st_size > 8 * 1024 * 1024):
            raise ValueError("PRIVATE_FILE_REQUIRED")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("PRIVATE_FILE_TOO_LARGE")
    finally:
        os.close(fd)

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def invalid(value: str) -> None:
        raise ValueError("NONFINITE_JSON")

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("JSON_OBJECT_REQUIRED")
    return value, hashlib.sha256(raw).hexdigest()


def preparation_plan(day: date) -> list[dict[str, Any]]:
    """Four metadata slots, not a source-admitted CollectorManifest."""
    return [
        {"slot": "calendar", "endpoint": "trade_cal", "params": {
            "exchange": "SSE", "start_date": (day - timedelta(days=14)).strftime("%Y%m%d"),
            "end_date": day.strftime("%Y%m%d")}},
        {"slot": "listed_master", "endpoint": "stock_basic", "params": {"list_status": "L"}},
        {"slot": "classification_l1", "endpoint": "index_classify", "params": {"level": "L1", "src": "SW2021"}},
        {"slot": "classification_l2", "endpoint": "index_classify", "params": {"level": "L2", "src": "SW2021"}},
    ]


def build_review(
    *, budget: dict[str, Any], readiness: dict[str, Any], inventory: dict[str, Any] | None,
    day: date, window_start: datetime, window_end: datetime, now: datetime,
    manifest: dict[str, Any] | None = None,
    archive_root: str | None = None,
) -> dict[str, Any]:
    if any(t.utcoffset() is None for t in (window_start, window_end, now)):
        raise ValueError("AWARE_TIME_REQUIRED")
    if not (now <= window_start < window_end <= window_start + timedelta(minutes=15)
            and window_start.astimezone(MARKET_ZONE).date() == day
            and window_end.astimezone(MARKET_ZONE).date() == day
            and window_start.astimezone(MARKET_ZONE).hour >= 16):
        raise ValueError("FUTURE_BOUNDED_EOD_WINDOW_REQUIRED")
    checks: list[dict[str, str]] = []

    def add(name: str, ok: bool, yes: str, no: str) -> None:
        checks.append({"check": name, "status": "checked" if ok else "blocked",
                       "reason": yes if ok else no})

    db = readiness.get("database", {})
    scope = db.get("private_account_ref")
    add("account_binding", bool(isinstance(scope, str) and HASH.fullmatch(scope)
        and budget.get("account_ref") == scope and db.get("credential_scope_bound") is True),
        "DRAFT_MATCHES_OBSERVED_ACCOUNT", "DRAFT_ACCOUNT_NOT_BOUND")
    try:
        start, end = aware(budget["valid_from"]), aware(budget["valid_until"])
        limits_ok = (type(budget["daily_limit"]) is int and 1 <= budget["daily_limit"] <= 8000
            and type(budget["minute_limit"]) is int and 1 <= budget["minute_limit"] <= 50)
        proposed_ok = (budget.get("kind") == "provider_budget_renewal_draft.v1"
            and budget.get("activate_policy") is False
            and budget.get("approval_state") == "pending_user_approval"
            and budget.get("approval_actor") is None
            and timedelta(0) < end - start <= timedelta(days=7)
            and start <= window_start < window_end <= end and limits_ok)
    except (KeyError, TypeError, ValueError):
        proposed_ok = False
    add("renewal_draft", proposed_ok, "PROPOSED_LIMITS_AND_WINDOW_CHECKED_NOT_APPROVED",
        "DRAFT_LIMITS_OR_WINDOW_INVALID")
    counts = db.get("existing_counts", {})
    headroom_ok = (proposed_ok and type(counts.get("daily")) is int
        and type(counts.get("minute")) is int and counts["daily"] >= 0 and counts["minute"] >= 0
        and counts["daily"] + 4 <= budget["daily_limit"]
        and counts["minute"] < budget["minute_limit"])
    add("observed_preparation_headroom", headroom_ok,
        "FOUR_CALLS_FIT_OBSERVED_DAY_RECHECK_AT_DISPATCH", "HEADROOM_UNKNOWN_OR_EXHAUSTED")
    policies = db.get("budget_policies", [])
    active = any(p.get("active") is True for p in policies)
    checks.append({"check": "current_policy", "status": "not_activated",
                   "reason": "OBSERVED_ACTIVE_REQUIRES_DISPATCH_RECHECK" if active
                   else "NO_ACTIVE_POLICY_OBSERVED_NO_RENEWAL_PERFORMED"})

    inventory_ok = False
    if inventory:
        try:
            age = now - aware(inventory["observed_at"])
            apps = [c.get("application", {}) for c in inventory["containers"]
                    if c.get("running") and ("application" in c or c.get("service") in
                    {"backend", "candidate-api", "worker", "collector"})]
            identities = {a.get("authority_identity_tag") for a in apps}
            inventory_ok = (timedelta(0) <= age <= timedelta(minutes=30)
                and inventory.get("configuration_changes") is False
                and bool(apps) and len(identities) == 1 and None not in identities
                and all(a.get("transaction_read_only") is True
                    and a.get("schema_revisions") == ["j4e5f6g7h8i9"]
                    and a.get("budget_tables_present") is True
                    and a.get("credential_bound_to_configured_scope") is True for a in apps))
        except (KeyError, TypeError, ValueError):
            pass
    add("caller_inventory", inventory_ok, "RECENT_ONE_HOST_DB_OBSERVATION_ONLY",
        "FRESH_SHARED_AUTHORITY_OR_CALLER_PROOF_MISSING")
    checks.append({"check": "all_callers", "status": "needs_review",
                   "reason": "CONTAINERS_JOBS_OLD_IMAGES_AND_FILE_CONFIG_REQUIRE_SCOPE_REVIEW"})

    formal_count, formal_breakdown = None, None
    if manifest is not None:
        try:
            # Use the actual collector planner; never duplicate its count formula.
            from app.services.industry_collector import CollectorManifest
            m = CollectorManifest.model_validate(manifest)
            slots = m.plan()
            if (m.account_ref != scope or m.trade_date != day
                    or m.window_start != window_start or m.window_end != window_end
                    or len({s[0] for s in slots}) != len(slots) or len(slots) > m.max_requests):
                raise ValueError("MANIFEST_SCOPE_OR_CAP_MISMATCH")
            formal_count = len(slots)
            formal_breakdown = dict(Counter(s[1] for s in slots))
        except (ImportError, KeyError, TypeError, ValueError):
            pass
    add("formal_manifest", formal_count is not None, "ACTUAL_COLLECTOR_PLAN_COUNTED",
        "PINNED_FORMAL_PROFILE_AND_MANIFEST_REQUIRED")
    checks.append({"check": "source_admission", "status": "blocked",
                   "reason": "SIGNED_ARCHIVE_INDEPENDENT_SCOPE_AND_ENTITLEMENT_REVIEW_REQUIRED"})
    if archive_root is not None and (not Path(archive_root).is_absolute()
            or any(p.is_symlink() for p in (Path(archive_root), *Path(archive_root).parents))):
        raise ValueError("ABSOLUTE_NON_SYMLINK_ARCHIVE_PROPOSAL_REQUIRED")
    plan = preparation_plan(day)
    return {
        "version": 1, "kind": "source_budget_joint_review.check_only",
        "observed_at": now.isoformat(), "status": "blocked", "checks": checks,
        "preparation": {"purpose": "metadata_discovery_only_not_formal_admission",
            "target_date": day.isoformat(), "trade_date_verified": False,
            "window_start": window_start.isoformat(), "window_end": window_end.isoformat(),
            "slots": plan, "planned_requests": len(plan), "max_total_sends": len(plan),
            "parallelism": 1, "automatic_retries": 0, "timeout_unknown": "count_and_stop",
            "archive_root_proposal": archive_root, "archive_initialized": False,
            "required_archive_records": ["raw_response_bytes", "sanitized_request_parameters",
                "response_sha256", "observed_at_utc", "request_id", "account_bound_receipt"],
            "stop_on": ["permission_denied", "rate_limit", "timeout_unknown", "archive_failure",
                        "row_limit_reached", "schema_mismatch", "invalid_calendar"],
            "executable_by_this_tool": False},
        "formal": {"planned_requests": formal_count, "by_endpoint": formal_breakdown,
            "unknown_count_formula": "22 + selected_L2_count_under_nine_pilot_L1",
            "profile_approved": False, "source_admission_passed": False},
        "shared_counting": {"preserve_existing_counters": True,
            "reserve_before_every_send": True, "recheck_at_dispatch": True,
            "daily_timezone": "Asia/Shanghai", "minute_window": "rolling_60_seconds",
            "no_separate_batch_or_policy_counter_reset": True},
        "budget_activated": False, "collection_approved": False,
        "provider_calls": 0, "model_calls": 0, "configuration_changes": False,
        "production_entry_changed": False,
    }


def save_private(path: Path, value: dict[str, Any]) -> str:
    if not path.is_absolute() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("PRIVATE_ABSOLUTE_OUTPUT_REQUIRED")
    info = path.parent.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("PRIVATE_PARENT_REQUIRED")
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return hashlib.sha256(raw).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("budget-draft", "readiness", "inventory", "manifest"):
        parser.add_argument("--" + name, type=Path, required=name in {"budget-draft", "readiness"})
    parser.add_argument("--target-date", type=date.fromisoformat, required=True)
    parser.add_argument("--window-start", type=aware, required=True)
    parser.add_argument("--window-end", type=aware, required=True)
    parser.add_argument("--private-output", type=Path, required=True)
    parser.add_argument("--archive-root", type=str, required=True)
    args = parser.parse_args()
    try:
        records, pins = {}, {}
        for name in ("budget_draft", "readiness", "inventory", "manifest"):
            path = getattr(args, name)
            records[name], pins[name] = read_private(path) if path else (None, None)
        result = build_review(budget=records["budget_draft"], readiness=records["readiness"],
            inventory=records["inventory"], manifest=records["manifest"], day=args.target_date,
            window_start=args.window_start, window_end=args.window_end, now=datetime.now(timezone.utc),
            archive_root=args.archive_root)
        result["input_sha256"] = pins
        fingerprint = save_private(args.private_output, result)
        print(json.dumps({"saved_on_server": True, "path": str(args.private_output),
            "sha256": fingerprint, "status": result["status"],
            "preparation_requests": result["preparation"]["planned_requests"],
            "formal_requests": result["formal"]["planned_requests"],
            "provider_calls": 0, "model_calls": 0, "budget_activated": False}))
        return 0  # A successfully saved BLOCKED review is not dispatch approval.
    except Exception:
        print(json.dumps({"saved_on_server": False, "error": "JOINT_REVIEW_FAILED_NO_CALLS"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
