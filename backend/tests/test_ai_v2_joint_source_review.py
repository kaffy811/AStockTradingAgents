"""Offline review inputs are synthetic, never formal supplier evidence."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "joint_source_review", Path(__file__).resolve().parents[2] / "scripts/ai_v2_joint_source_review.py"
)
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)


@pytest.fixture
def inputs():
    now = datetime(2026, 11, 29, 20, tzinfo=timezone.utc)
    scope = "a" * 64
    return dict(
        now=now, day=date(2026, 11, 30),
        window_start=datetime(2026, 11, 30, 8, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 11, 30, 8, 20, tzinfo=timezone.utc),
        budget={"kind": "provider_budget_renewal_draft.v1", "account_ref": scope,
            "valid_from": now.isoformat(), "valid_until": (now + timedelta(days=7)).isoformat(),
            "daily_limit": 8000, "minute_limit": 50, "activate_policy": False,
            "approval_state": "pending_user_approval", "approval_actor": None},
        readiness={"database": {"private_account_ref": scope, "credential_scope_bound": True,
            "budget_policies": [{"active": False}], "existing_counts": {"daily": 0, "minute": 0}}},
        inventory={"observed_at": now.isoformat(), "configuration_changes": False,
            "containers": [{"running": True, "service": "candidate-api", "application": {
                "transaction_read_only": True, "schema_revisions": ["j4e5f6g7h8i9"],
                "budget_tables_present": True, "credential_bound_to_configured_scope": True,
                "authority_identity_tag": "private-synthetic-tag"}}]},
    )


def statuses(result):
    return {c["check"]: c["status"] for c in result["checks"]}


def test_expired_policy_does_not_force_activation_before_joint_review(inputs):
    result = review.build_review(**inputs)
    assert statuses(result)["renewal_draft"] == "checked"
    assert statuses(result)["current_policy"] == "not_activated"
    assert statuses(result)["caller_inventory"] == "checked"
    assert result["status"] == "blocked"
    assert result["formal"]["planned_requests"] is None
    assert result["formal"]["profile_approved"] is False
    assert result["collection_approved"] is result["budget_activated"] is False
    assert result["preparation"]["planned_requests"] == 4
    assert result["preparation"]["automatic_retries"] == 0
    assert result["preparation"]["trade_date_verified"] is False
    assert inputs["readiness"]["database"]["private_account_ref"] not in json.dumps(result)


@pytest.mark.parametrize("change", [
    {"daily_limit": 8001}, {"minute_limit": 51}, {"minute_limit": True},
    {"valid_until": "2026-12-09T20:00:00+00:00"},
    {"valid_until": "2026-11-30T08:15:00+00:00"},
    {"valid_from": "2026-11-29T20:00:00"}, {"activate_policy": True},
])
def test_invalid_budget_scope_never_becomes_reviewable(inputs, change):
    inputs["budget"].update(change)
    assert statuses(review.build_review(**inputs))["renewal_draft"] == "blocked"


def test_account_mismatch_and_stale_or_split_authority_are_not_approved(inputs):
    inputs["budget"]["account_ref"] = "b" * 64
    inputs["inventory"]["observed_at"] = (inputs["now"] - timedelta(minutes=31)).isoformat()
    result = review.build_review(**inputs)
    assert statuses(result)["account_binding"] == "blocked"
    assert statuses(result)["caller_inventory"] == "blocked"
    inputs["inventory"]["observed_at"] = inputs["now"].isoformat()
    other = deepcopy(inputs["inventory"]["containers"][0])
    other["application"]["authority_identity_tag"] = "different-database"
    inputs["inventory"]["containers"].append(other)
    assert statuses(review.build_review(**inputs))["caller_inventory"] == "blocked"


def test_existing_counts_are_preserved_and_cannot_be_reset_by_a_new_policy(inputs):
    inputs["readiness"]["database"]["existing_counts"]["daily"] = 7997
    original = deepcopy(inputs)
    result = review.build_review(**inputs)
    assert statuses(result)["observed_preparation_headroom"] == "blocked"
    assert inputs == original
    assert result["shared_counting"]["preserve_existing_counters"] is True


def test_observed_api_db_probe_counts_even_when_compose_uses_a_different_role_name(inputs):
    inputs["inventory"]["containers"][0]["service"] = "api"
    assert statuses(review.build_review(**inputs))["caller_inventory"] == "checked"
    assert statuses(review.build_review(**inputs))["all_callers"] == "needs_review"
    del inputs["inventory"]["containers"][0]["application"]
    assert statuses(review.build_review(**inputs))["caller_inventory"] == "blocked"


def test_formal_count_comes_from_actual_collector_not_master_row_count(inputs):
    from app.services.industry_publication_quality import L1
    profile = {
        "catalogue_l1": [{"index_code": code + ".SI", "industry_name": name,
            "level": "L1", "parent_code": "0"} for code, name in L1.items()],
        "catalogue_l2": [{"index_code": f"{880000 + i}.SI", "industry_name": "合成分类",
            "level": "L2", "parent_code": code + ".SI"} for i, code in enumerate(L1)],
        "minimum_listed_per_exchange": {"SSE": 1, "SZSE": 1, "BSE": 1},
    }
    inputs["manifest"] = {
        "account_ref": inputs["budget"]["account_ref"], "release_id": "synthetic-offline",
        "image_sha256": "b" * 64, "trade_date": inputs["day"].isoformat(),
        "window_start": inputs["window_start"].isoformat(),
        "window_end": inputs["window_end"].isoformat(), "max_requests": 50,
        "max_seconds": 600, "profile": profile, "independent_scope_ref": "c" * 64,
    }
    result = review.build_review(**inputs)
    assert result["formal"]["planned_requests"] == 31
    assert result["formal"]["by_endpoint"]["index_member_all"] == 18
    assert statuses(result)["source_admission"] == "blocked"
    inputs["manifest"]["max_requests"] = 30
    assert review.build_review(**inputs)["formal"]["planned_requests"] is None


def test_past_window_and_cross_date_are_rejected_before_any_activity(inputs):
    inputs["now"] = inputs["window_start"] + timedelta(seconds=1)
    with pytest.raises(ValueError, match="FUTURE_BOUNDED"):
        review.build_review(**inputs)


def test_private_files_reject_duplicate_keys_symlinks_and_overwrite(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    path = root / "one.json"
    review.save_private(path, {"fixture": True})
    assert review.read_private(path)[0] == {"fixture": True}
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        review.save_private(path, {"fixture": False})
    alias = root / "alias"
    alias.symlink_to(path)
    with pytest.raises(ValueError):
        review.read_private(alias)
    path.write_bytes(b'{"scope":1,"scope":2}')
    with pytest.raises(ValueError, match="DUPLICATE_JSON"):
        review.read_private(path)
