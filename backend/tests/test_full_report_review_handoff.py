"""Handoff export must preserve identity, originals and the no-signature boundary."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.models.full_report_review import EvidenceReviewRecord, EvidenceReviewRoleEvent
from app.models.user import User
from app.services.full_report.reviews import ReviewError
from scripts.export_full_report_review_handoff import account_status, build_packet, fixed_selection, private_database
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def frozen_inputs():
    catalog = json.loads((Path(__file__).parent / "fixtures/full_report_sample_plan.json").read_text())
    baseline = {"samples": [{**p, "build_id": "a" * 64} for p in catalog["samples"]]}
    return baseline, catalog


@pytest.mark.parametrize("mutation", ["omit", "duplicate", "hash", "no_build"])
def test_fixed_corpus_cannot_drop_or_replace_hard_samples(mutation):
    baseline, catalog = frozen_inputs()
    if mutation == "omit":
        baseline["samples"].pop()
    elif mutation == "duplicate":
        baseline["samples"][-1] = baseline["samples"][0]
    elif mutation == "hash":
        baseline["samples"][0]["sha256"] = "0" * 64
    else:
        del baseline["samples"][0]["build_id"]
    with pytest.raises(ValueError, match="FIXED_40"):
        fixed_selection(baseline, catalog)


def test_fixed_selection_retains_all_40_build_bindings():
    baseline, catalog = frozen_inputs()
    assert len(fixed_selection(baseline, catalog)) == 40


@pytest.mark.parametrize("url", ["sqlite://", "postgresql+asyncpg://user@production/db", ""])
def test_private_database_rejects_other_environments(url):
    with pytest.raises(ValueError):
        private_database(url)


@pytest.mark.asyncio
async def test_account_preflight_is_case_insensitive_without_grant_or_creation(review_env):
    e = review_env
    async with e.sessions.begin() as db:
        roles_before = await db.scalar(select(func.count()).select_from(EvidenceReviewRoleEvent))
        user_before = await db.scalar(select(func.count()).select_from(User))
        ready = await account_status(db, "  OPERATOR@test.invalid ", "operator")
        missing_role = await account_status(db, "regular@test.invalid", "reviewer")
        missing = await account_status(db, "absent@test.invalid", "reviewer")
        assert ready["ready"] and ready["user_id"] == str(e.users["operator"])
        assert not missing_role["ready"] and missing["reason"] == "ACCOUNT_NOT_FOUND"
        assert "email" not in ready and "OPERATOR" not in json.dumps(ready)
        assert await db.scalar(select(func.count()).select_from(EvidenceReviewRoleEvent)) == roles_before
        assert await db.scalar(select(func.count()).select_from(User)) == user_before


def fixture_plan(e):
    return {"sample_id": "synthetic", "build_id": e.build, "sha256": e.sha,
            "ts_code": "600036.SH", "report_year": 2026, "report_type": "q1", "template": "bank"}


@pytest.mark.asyncio
async def test_handoff_read_only_packet_preserves_pending_gates_and_archive_hash(review_env):
    e = review_env
    async with e.sessions.begin() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        before = await db.scalar(select(func.count()).select_from(EvidenceReviewRecord))
        packet = await build_packet(db, fixture_plan(e))
        assert packet["pages_checked"] == 1 and not packet["signature_created"]
        assert e.sha in packet["original_archive_url"]
        assert not packet["readiness"]["g1_accepted"]
        assert "FORMAL_TEMPLATE_NOT_ACTIVATED" in packet["readiness"]["blockers"]
        assert {t["kind"] for t in packet["tasks"]} >= {"field", "template", "section", "alignment", "publication"}
        assert all("/targets/" in t["fresh_pack_path"] for t in packet["tasks"])
        assert await db.scalar(select(func.count()).select_from(EvidenceReviewRecord)) == before


@pytest.mark.asyncio
async def test_handoff_rejects_changed_security_and_missing_original(review_env):
    e = review_env
    async with e.sessions.begin() as db:
        with pytest.raises(ReviewError, match="FROZEN_SAMPLE_MISMATCH"):
            await build_packet(db, {**fixture_plan(e), "ts_code": "600519.SH"})
    archive = e.root / f".report-evidence/901/{e.sha}.pdf"
    archive.rename(archive.with_suffix(".hold"))
    async with e.sessions.begin() as db:
        with pytest.raises(ReviewError, match="ORIGINAL_UNAVAILABLE"):
            await build_packet(db, fixture_plan(e))


@pytest.mark.parametrize("change", [{"report_year": 2025}, {"report_type": "q3"},
                                    {"sha256": "0" * 64}, {"template": "non_financial"}])
@pytest.mark.asyncio
async def test_handoff_rejects_frozen_identity_changes(review_env, change):
    async with review_env.sessions.begin() as db:
        with pytest.raises(ReviewError, match="FROZEN_SAMPLE_MISMATCH"):
            await build_packet(db, {**fixture_plan(review_env), **change})


@pytest.mark.asyncio
async def test_database_read_only_transaction_rejects_accidental_write(review_env):
    e = review_env
    async with e.sessions() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE app_users SET is_admin = true"))
        await db.rollback()
