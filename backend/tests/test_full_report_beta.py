"""AI-only policy and protected publication mechanics; never a real AI acceptance."""
from __future__ import annotations

import hashlib
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.dependencies import get_current_user
from app.models.full_report_analysis import FullAnalysisArtifact, FullAnalysisRun
from app.models.full_report_beta import FullAnalysisBetaAssessment
from app.services.full_report import beta_store, analysis_store as store
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT
from app.services.full_report.beta_assurance import automated_assurance, draft_assurance
from app.services.full_report.beta_contracts import (
    RUNTIME_CHECKS, SCORE_DIMENSIONS, Candidate, RegisterAssessment, ReleaseChange, VerificationPackage,
)
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError
from tests.test_full_report_analysis import analysis_env, create  # noqa: F401
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def check(check_id, status="passed"):
    observation = "Synthetic test evidence only; not actual deployment, AI or professional approval."
    return {"check_id": check_id, "status": status, "observation": observation,
            "artifact_sha256": hashlib.sha256(observation.encode()).hexdigest()}


def package(bundle, result):
    reviews = []
    for discipline, prefix, count in (("technical", "I", 8), ("financial", "F", 10)):
        reviews.append({"discipline": discipline, "model": "synthetic-policy-fixture",
                        "context_sha256": digest(discipline), "input_sha256": digest(bundle),
                        "result_sha256": digest(result), "source_pdf_sha256": bundle["binding"]["pdf_sha256"],
                        "execution": "actual_ai_review", "isolation": "separate_context",
                        "issues": [check(f"{prefix}{i:02}") for i in range(1, count + 1)],
                        "topic_checks": [check(f"topic{i}") for i in range(23)] if discipline == "financial" else [],
                        "scores": {k: 4 for k in SCORE_DIMENSIONS} if discipline == "financial" else {}})
    return VerificationPackage.model_validate({
        "candidate": {"processor_sha256": PROCESSOR_AT_IMPORT, "image_digest": "sha256:" + "a" * 64,
                      "release_manifest_sha256": "b" * 64}, "reviews": reviews, "environment": "target",
        "runtime_checks": [check(k) for k in sorted(RUNTIME_CHECKS)],
        "followup_run_ids": [str(uuid4()) for _ in range(7)], "failure_run_id": str(uuid4()),
    })


def gate(**changes):
    bundle = {"binding": {"pdf_sha256": "c" * 64}}
    result = {"synthetic": True}
    verification = package(bundle, result)
    kwargs = dict(status="draft_ready", data_blockers=[], content_verified=True,
                  verification=verification, candidate=verification.candidate,
                  real_generation_verified=True, real_followups_verified=True, current=True)
    kwargs.update(changes)
    return automated_assurance(bundle, result, **kwargs)


def test_ai_only_complete_does_not_require_human_or_change_g1():
    result = gate()
    assert result["beta_release_eligible"] and result["analysis_completion_status"] == "complete"
    assert result["human_review_status"] == "not_performed"
    assert result["assurance_mode"] == "automated_only"
    assert "g1_accepted" not in result and "release_eligible" not in result


@pytest.mark.parametrize("change", [
    {"data_blockers": ["WRONG_PERIOD"]}, {"content_verified": False},
    {"real_generation_verified": False}, {"real_followups_verified": False},
    {"candidate": None}, {"current": False}, {"status": "partial"}, {"status": "failed"},
])
def test_ai_agreement_never_overrides_data_runtime_or_state_failure(change):
    assert gate(**change)["beta_release_eligible"] is False


@pytest.mark.parametrize("field,value", [
    ("context_sha256", digest("technical")), ("execution", "substitute"), ("isolation", "same_context"),
    ("result_sha256", "f" * 64), ("source_pdf_sha256", "d" * 64),
])
def test_review_independence_execution_and_bindings_are_required(field, value):
    bundle = {"binding": {"pdf_sha256": "c" * 64}}; result = {"synthetic": True}
    raw = package(bundle, result).model_dump(mode="json")
    raw["reviews"][1][field] = value
    assert gate(verification=VerificationPackage.model_validate(raw))["beta_release_eligible"] is False


def test_failed_issue_or_single_low_score_blocks_even_high_average():
    b = {"binding": {"pdf_sha256": "c" * 64}}; r = {"synthetic": True}
    for mutation in ("issue", "score"):
        raw = package(b, r).model_dump(mode="json")
        if mutation == "issue": raw["reviews"][0]["issues"][0]["status"] = "failed"
        else: raw["reviews"][1]["scores"]["accuracy"] = 3
        assert not gate(verification=VerificationPackage.model_validate(raw))["beta_release_eligible"]


def test_untrusted_schema_cannot_coerce_pass_or_duplicate_sources():
    b = {"binding": {"pdf_sha256": "c" * 64}}
    for key in ("status", "hash", "duplicates", "flag"):
        raw = package(b, {}).model_dump(mode="json")
        if key == "status": raw["runtime_checks"][0]["status"] = True
        elif key == "hash": raw["runtime_checks"][0]["observation"] = "Replaced evidence bytes."
        elif key == "duplicates": raw["followup_run_ids"][1] = raw["followup_run_ids"][0]
        else: raw["beta_release_eligible"] = True
        with pytest.raises(ValidationError): VerificationPackage.model_validate(raw)


def test_draft_progress_cannot_grant_beta_or_full_completion():
    result = draft_assurance({}, {"content_readiness": "ready"}, "draft_ready")
    assert result["automated_data_status"] == "not_verified" and not result["beta_release_eligible"]
    assert result["analysis_completion_status"] == "partial"


def test_fixed_pilot_is_unchanged_and_reference_answers_not_in_registry():
    import json
    from pathlib import Path
    registry = json.loads(Path(beta_store.__file__).with_name("beta_pilot_cases.json").read_text())
    original = json.loads((Path(__file__).parent / "fixtures/full_analysis_pilot_v1.json").read_text())
    assert {s["sample_id"]: s["pdf_sha256"] for s in registry["samples"]} == {s["sample_id"]: s["sha256"] for s in original["samples"]}
    assert sum(len(s["followups"]) for s in registry["samples"]) == 56
    assert all(set(s) == {"sample_id", "ts_code", "report_year", "report_type", "pdf_sha256", "template", "followups", "reference_topic_ids"} for s in registry["samples"])


async def test_administration_rejects_bad_input_and_closes_actual_engine(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.core import database
    from scripts.manage_full_analysis_beta import main
    dispose = AsyncMock()
    monkeypatch.setattr(database, 'async_engine', SimpleNamespace(dispose=dispose))
    with pytest.raises(SystemExit) as exc:
        await main(SimpleNamespace(command='assess', input=tmp_path / 'missing.json', actor=uuid4()))
    assert exc.value.code == 1
    dispose.assert_awaited_once()


@pytest.fixture
async def beta_env(analysis_env, monkeypatch):
    e = analysis_env
    async with e.sessions.kw['bind'].begin() as conn:
        def install(sync):
            with Operations.context(MigrationContext.configure(sync)):
                e.scripts.get_revision('f0a1b2c3d4e5').module.upgrade()
                migration = e.scripts.get_revision('g1b2c3d4e5f6').module
                migration.upgrade(); migration.downgrade(); migration.upgrade()
        await conn.run_sync(install)
    monkeypatch.setattr(settings, 'full_analysis_beta_image_digest', 'sha256:' + 'a' * 64)
    monkeypatch.setattr(settings, 'full_analysis_beta_manifest_sha256', 'b' * 64)
    monkeypatch.setattr(settings, 'full_analysis_beta_enabled', True)
    created = await create(e)
    e.run_id = UUID(created['run_id'])
    async with e.sessions.begin() as db:
        run = await db.get(FullAnalysisRun, e.run_id)
        run.status = 'partial'; run.stage = 'partial'
        e.result = {"identity": run.input_bundle["identity"], "chapters": [], "synthesis": {"groups": {}},
                    "internal_secret": "must not be published", "model_usage": {"owner": str(e.users['admin'])}}
        db.add(FullAnalysisArtifact(run_id=run.id, artifact_key='result', input_sha256=run.input_sha256,
                                   payload=e.result, payload_sha256=digest(e.result)))
        e.bundle = deepcopy(run.input_bundle)
    return e


async def test_database_assessment_fails_closed_for_real_source_gaps_and_no_calls(beta_env):
    e = beta_env
    request = RegisterAssessment(request_key=uuid4(), run_id=e.run_id, verification=package(e.bundle, e.result))
    first = await beta_store.register(e.users['admin'], request, sessions=e.sessions)
    assert not first['beta_release_eligible']
    assert 'REQUIRED_FIELD_MAPPING_INCOMPLETE' in first['blockers']
    assert first['runtime_verification_status'] != 'passed'
    repeated = await beta_store.register(e.users['admin'], request, sessions=e.sessions)
    assert repeated['assessment_id'] == first['assessment_id']
    with pytest.raises(ReviewError, match='NOT_ELIGIBLE'):
        await beta_store.change_release(e.users['admin'], UUID(first['assessment_id']), ReleaseChange(
            request_key=uuid4(), expected_previous_id=None, action='publish', reason='Synthetic negative gate test'), sessions=e.sessions)
    assert not (await beta_store.catalog(e.users['regular'], sessions=e.sessions))['items']
    with pytest.raises(ReviewError, match='DEVELOPER_REQUIRED'):
        await beta_store.register(e.users['regular'], request, sessions=e.sessions)


async def test_explicit_publication_auth_ownership_withdrawal_and_private_fields(beta_env, monkeypatch):
    # Isolates publication mechanics: the financial/runtime gate is replaced ONLY
    # in this test. This does not provide a real passing report or verification.
    e = beta_env
    async def eligible(*args, **kwargs): return gate()
    monkeypatch.setattr(beta_store, 'compute', eligible)
    registered = await beta_store.register(e.users['admin'], RegisterAssessment(
        request_key=uuid4(), run_id=e.run_id, verification=package(e.bundle, e.result)), sessions=e.sessions)
    aid = UUID(registered['assessment_id'])
    with pytest.raises(ReviewError, match='UNAVAILABLE'):
        await beta_store.read_release(e.users['regular'], aid, sessions=e.sessions)
    change = ReleaseChange(request_key=uuid4(), expected_previous_id=None, action='publish', reason='Synthetic publication mechanics test')
    pub = await beta_store.change_release(e.users['admin'], aid, change, sessions=e.sessions)
    assert (await beta_store.change_release(e.users['admin'], aid, change, sessions=e.sessions))['event_id'] == pub['event_id']
    data = await beta_store.read_release(e.users['regular'], aid, sessions=e.sessions)
    assert 'internal_secret' not in data['result'] and 'model_usage' not in data['result']
    assert not {'run_id', 'owner_id', 'events', 'input_bundle'} & data.keys()
    with pytest.raises(ReviewError, match='DEVELOPER_REQUIRED'):
        await store.get_run(e.users['regular'], e.run_id, sessions=e.sessions)
    with pytest.raises(ReviewError, match='VERSION_CONFLICT'):
        await beta_store.change_release(e.users['admin'], aid, ReleaseChange(
            request_key=uuid4(), expected_previous_id=None, action='withdraw', reason='Wrong version must never withdraw'), sessions=e.sessions)
    await beta_store.change_release(e.users['admin'], aid, ReleaseChange(
        request_key=uuid4(), expected_previous_id=UUID(pub['event_id']), action='withdraw', reason='Synthetic rollback mechanics test'), sessions=e.sessions)
    with pytest.raises(ReviewError, match='UNAVAILABLE'):
        await beta_store.read_release(e.users['regular'], aid, sessions=e.sessions)


async def test_append_only_guards_and_non_destructive_downgrade(beta_env):
    e = beta_env
    registered = await beta_store.register(e.users['admin'], RegisterAssessment(
        request_key=uuid4(), run_id=e.run_id, verification=package(e.bundle, e.result)), sessions=e.sessions)
    for sql in ("UPDATE full_analysis_beta_assessments SET payload_sha256='fake'",
                "DELETE FROM full_analysis_beta_assessments", "TRUNCATE full_analysis_beta_assessments"):
        with pytest.raises(DBAPIError):
            async with e.sessions.begin() as db: await db.execute(text(sql))
    with pytest.raises(DBAPIError):
        async with e.sessions.kw['bind'].begin() as conn:
            def down(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    e.scripts.get_revision('g1b2c3d4e5f6').module.downgrade()
            await conn.run_sync(down)
    async with e.sessions() as db:
        assert (await db.get(FullAnalysisBetaAssessment, UUID(registered['assessment_id']))) is not None


async def test_http_is_authenticated_read_only_and_disabled_stays_empty(beta_env, monkeypatch):
    from app.routers import full_report_beta as api
    e = beta_env; app = FastAPI(); app.include_router(api.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/api/v1/full-analysis-beta')).status_code in {401, 403}
    # Authentication substitution is explicit; active status is still read from PG.
    app.dependency_overrides[get_current_user] = lambda: type('P', (), {'id': e.users['regular']})()
    original_catalog = beta_store.catalog
    async def local_catalog(actor): return await original_catalog(actor, sessions=e.sessions)
    monkeypatch.setattr(beta_store, 'catalog', local_catalog)
    monkeypatch.setattr(settings, 'full_analysis_beta_enabled', False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/api/v1/full-analysis-beta')
        assert response.status_code == 200 and response.json()['items'] == []
        assert response.headers['cache-control'] == 'no-store'
        assert (await client.post('/api/v1/full-analysis-beta', json={'beta_release_eligible': True})).status_code == 405
