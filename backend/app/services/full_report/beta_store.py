"""Fail-closed Beta publication of explicitly selected, immutable snapshots.

No generation, role grants or professional approvals. Admin verification
imports are private attestations; ordinary readers cannot submit pass flags.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.full_report_analysis import FullAnalysisArtifact, FullAnalysisModelCall, FullAnalysisRun
from app.models.full_report_beta import FullAnalysisBetaAssessment, FullAnalysisBetaReleaseEvent
from app.models.user import User
from app.services.full_report import analysis_store as store, reviews
from app.services.full_report.analysis_contracts import CONTENT_VERSION
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, freeze_bundle, processor_fingerprint
from app.services.full_report.beta_assurance import automated_assurance
from app.services.full_report.beta_contracts import (
    POLICY_VERSION, Candidate, RegisterAssessment, ReleaseChange, VerificationPackage,
)
from app.services.full_report.content_readiness import content_assessment
from app.services.full_report.diagnostics import KEY_FIELD_REQUIREMENTS
from app.services.full_report.parser import digest
from app.services.full_report.templates import TEMPLATE_VERSION, module_requirements

log = logging.getLogger(__name__)


def candidate() -> Candidate | None:
    try:
        return Candidate(processor_sha256=PROCESSOR_AT_IMPORT,
                         image_digest=settings.full_analysis_beta_image_digest,
                         release_manifest_sha256=settings.full_analysis_beta_manifest_sha256)
    except ValidationError:
        return None


def pilot_sample(bundle: dict[str, Any]) -> dict[str, Any] | None:
    from app.services.report_period import canonical_report_type
    registry = json.loads(Path(__file__).with_name("beta_pilot_cases.json").read_text())
    identity = bundle.get("identity", {})
    return next((s for s in registry["samples"] if
                 s["pdf_sha256"] == bundle.get("binding", {}).get("pdf_sha256")
                 and all(s[k] == identity.get(k) for k in ("ts_code", "report_year"))
                 and canonical_report_type(s['report_type']) == canonical_report_type(identity.get('report_type'))
                 and s["template"] == bundle.get("template")), None)


async def bounded(db: AsyncSession) -> None:
    await store.bounded(db)
    count = await db.scalar(text("""SELECT count(*) FROM pg_trigger
        WHERE NOT tgisinternal AND tgenabled IN ('O','A')
          AND tgrelid IN (to_regclass('full_analysis_beta_assessments'),to_regclass('full_analysis_beta_release_events'))
          AND tgname IN ('immutable_full_analysis_beta','immutable_full_analysis_beta_truncate')"""))
    if count != 4:
        raise reviews.ReviewError("BETA_AUDIT_GUARDS_MISSING", 503)


async def reader(db: AsyncSession, actor: UUID) -> None:
    user = await db.get(User, actor, populate_existing=True)
    if user is None or not user.is_active:
        raise reviews.ReviewError("BETA_ACTIVE_ACCOUNT_REQUIRED", 403)


async def _result(db: AsyncSession, run: FullAnalysisRun) -> FullAnalysisArtifact | None:
    if (run.audience != "internal" or run.release_eligible
            or digest(run.input_bundle) != run.input_sha256):
        raise reviews.ReviewError("ANALYSIS_INPUT_INTEGRITY_FAILURE")
    row = await db.scalar(select(FullAnalysisArtifact).where(
        FullAnalysisArtifact.run_id == run.id, FullAnalysisArtifact.artifact_key == "result"))
    if row and (row.input_sha256 != run.input_sha256 or digest(row.payload) != row.payload_sha256):
        raise reviews.ReviewError("ANALYSIS_RESULT_INTEGRITY_FAILURE")
    return row


async def _real_calls(db: AsyncSession, run: FullAnalysisRun) -> bool:
    calls = (await db.scalars(select(FullAnalysisModelCall).where(FullAnalysisModelCall.run_id == run.id))).all()
    if not calls:
        return False
    required_keys = ({"followup:answer"} if run.input_bundle.get("followup") else
                     {f"unit:{unit['unit_id']}" for unit in run.input_bundle.get("units", [])}
                     | {f"chapter:M{i:02}" for i in range(1, 10)} | {"synthesis:M10"})
    if not run.input_bundle.get('followup'):
        from app.services.full_report.quarter_scope import limitations
        from app.services.full_report.content_readiness import TOPICS
        scope = limitations(run.input_bundle)
        for module in {t.module for t in TOPICS}:
            if all(f'{t.module}.{t.key}' in scope for t in TOPICS if t.module == module):
                required_keys.discard(f'chapter:{module}')
    if not required_keys <= {c.call_key for c in calls}:
        return False
    for call in calls:
        metadata = call.provider_metadata or {}
        transport = metadata.get("transport") or {}
        if (call.status != "succeeded" or call.used_tokens is None or call.used_tokens <= 0
                or call.response is None or digest(call.response) != call.response_sha256
                or metadata.get("cache_from_call_id") or metadata.get("upstream_model") != run.model
                or transport.get("request_host") != "generativelanguage.googleapis.com"
                or not transport.get("occurred_at_utc") or not transport.get("credential_fingerprint")):
            return False
    return True


async def _runtime(db: AsyncSession, run: FullAnalysisRun, artifact: FullAnalysisArtifact | None,
                   package: VerificationPackage | None, current_candidate: Candidate | None,
                   sample: dict[str, Any] | None) -> tuple[bool, bool]:
    if not package or not artifact or not current_candidate or not sample:
        return False, False
    execution = current_candidate.model_dump(mode="json")
    generation = (run.status == "draft_ready" and run.provider == "gemini"
                  and run.input_bundle.get("execution_candidate") == execution and await _real_calls(db, run))
    if not generation:
        return False, False
    questions = set(sample["followups"].values())
    for followup_id in package.followup_run_ids:
        child = await db.get(FullAnalysisRun, followup_id)
        if (child is None or child.owner_id != run.owner_id or child.build_id != run.build_id
                or child.provider != run.provider or child.model != run.model):
            return bool(generation), False
        followup = child.input_bundle.get("followup", {})
        result = await _result(db, child)
        from app.services.full_report.followup_boundaries import inherits_snapshot
        if (child.status != "draft_ready" or child.input_bundle.get("execution_candidate") != execution
                or followup.get("parent_run_id") != str(run.id)
                or followup.get("snapshot_sha256") != artifact.payload_sha256
                or not inherits_snapshot(run.input_bundle, child.input_bundle, artifact.payload_sha256)
                or followup.get("question") not in questions or result is None
                or result.payload.get('snapshot_sha256') != artifact.payload_sha256
                or result.payload.get('parent_run_id') != str(run.id)):
            return bool(generation), False
        from app.services.full_report.followup_boundaries import decision
        boundary = decision(child.input_bundle, at=child.created_at)
        if boundary is not None:
            if result.payload.get('boundary_response') != boundary or result.payload.get('claims') != []:
                return True, False
            call = await db.scalar(select(FullAnalysisModelCall.id).where(FullAnalysisModelCall.run_id == child.id).limit(1))
            from app.models.full_report_analysis import FullAnalysisEvent
            terminal = await db.scalar(select(FullAnalysisEvent.id).where(
                FullAnalysisEvent.run_id == child.id, FullAnalysisEvent.kind == 'draft_ready').limit(1))
            if call is not None or terminal is None:
                return True, False
        elif (result.payload.get('boundary_response') or not result.payload.get('claims')
              or not await _real_calls(db, child)):
            return True, False
        questions.remove(followup["question"])
    failure = await db.get(FullAnalysisRun, package.failure_run_id)
    if (failure is None or failure.owner_id != run.owner_id or failure.status != "failed"
            or failure.build_id != run.build_id or failure.input_bundle.get("execution_candidate") != execution
            or not failure.error_code):
        return bool(generation), False
    # An actual failed target job is required, with an immutable error event.
    from app.models.full_report_analysis import FullAnalysisEvent
    event = await db.scalar(select(FullAnalysisEvent.id).where(
        FullAnalysisEvent.run_id == failure.id, FullAnalysisEvent.kind == "failed").limit(1))
    return bool(generation), bool(not questions and event)


def generation_data_blockers(context: reviews.ReviewContext, bundle: dict[str, Any]) -> list[str]:
    """The same deterministic source/template admission for generation and release."""
    blockers: list[str] = []
    from app.services.full_report.source_quality import machine_ready
    manifest = context.build.manifest
    coverage = manifest.get("key_field_coverage", {}).get("items", [])
    fields = {row["field"]: row for row in coverage}
    if (len(fields) != len(coverage) or set(fields) != set(KEY_FIELD_REQUIREMENTS)
            or any(row.get("status") != "covered" or not row.get("fact_ids")
                   or not set(row["fact_ids"]) <= bundle.get("facts", {}).keys()
                   or set(row.get("accepted_metrics", [])) != set(KEY_FIELD_REQUIREMENTS[field])
                   or any(bundle.get("facts", {}).get(fid, {}).get("metric") not in KEY_FIELD_REQUIREMENTS[field]
                          or bundle.get("facts", {}).get(fid, {}).get("period_end") != bundle.get("identity", {}).get("period_end")
                          for fid in row.get("fact_ids", [])) for field, row in fields.items()
                   if field in KEY_FIELD_REQUIREMENTS)):
        blockers.append("REQUIRED_FIELD_MAPPING_INCOMPLETE")
    if manifest.get("conflicts") or bundle.get("conflicts"):
        blockers.append("UNRESOLVED_FACT_CONFLICTS")
    if bundle.get("gaps"):
        blockers.append("FROZEN_SOURCE_GAPS_UNRESOLVED")
    inventory = manifest.get("page_inventory", [])
    if (len(inventory) != context.build.physical_pages
            or any(p.get("classification") not in {"substantive", "blank"}
                   or not machine_ready(p, bundle.get('binding',{}).get('pdf_sha256'))
                   or (p.get("classification") == "blank") != (p.get("quality_status") == "blank")
                   for p in inventory)
            or any(p.section_id == "unclassified" and p.quality_status != "blank" for p in context.pages.values())):
        blockers.append("PAGE_QUALITY_OR_CLASSIFICATION_UNRESOLVED")
    from app.services.full_report.template_releases import formal_version
    expected = formal_version(context.build.template, bundle['identity']['report_type'], bundle.get('requirements', {})) \
        if manifest.get('template_release_id') else TEMPLATE_VERSION
    # _context already verifies the live independent approval for formal releases.
    if (context.build.template_version != expected
            or digest(bundle.get("requirements")) != digest(module_requirements(context.build.template))):
        blockers.append("AUTOMATED_TEMPLATE_RULES_NOT_CURRENT")
    sample = pilot_sample(bundle)
    if sample is None:
        blockers.append("OUTSIDE_FIXED_PILOT_SCOPE")
    return blockers


async def compute(db: AsyncSession, run: FullAnalysisRun, package: VerificationPackage | None) -> dict[str, Any]:
    artifact = await _result(db, run)
    bundle, result = run.input_bundle, artifact.payload if artifact else {}
    current_candidate = candidate()
    current = bool(bundle.get("processor_sha256") == PROCESSOR_AT_IMPORT
                   and processor_fingerprint() == PROCESSOR_AT_IMPORT
                   and (package is None or current_candidate == package.candidate))
    blockers: list[str] = []
    context = await reviews._context(db, run.build_id, lock=False)
    fresh = await freeze_bundle(db, run.build_id)
    for key in ("readiness", "execution_candidate", "execution_limits"):
        if key in bundle:
            fresh[key] = bundle[key]
    if digest(fresh) != run.input_sha256 or bundle.get("followup") or bundle.get("diagnostic_probe") or bundle.get('user_access'):
        blockers.append("FROZEN_INPUT_NOT_CURRENT_FULL_REPORT")
    blockers.extend(generation_data_blockers(context, bundle))
    sample = pilot_sample(bundle)
    coverage_result = result.get("coverage", {})
    segments = [segment for unit in bundle.get("units", []) for segment in unit["segments"]]
    if (result.get("input_sha256") != run.input_sha256 or result.get("identity") != bundle.get("identity")
            or result.get("binding") != bundle.get("binding")
            or result.get("processor_sha256") != bundle.get("processor_sha256")):
        blockers.append("RESULT_BINDING_NOT_CURRENT")
    if (coverage_result.get("source_denominator_verified") is not True
            or coverage_result.get("all_spans_processed") is not True
            or coverage_result.get("physical_pages") != len(bundle.get("page_ledger", []))
            or coverage_result.get("processed_pages") != len({segment["page"] for segment in segments})
            or coverage_result.get("work_units") != len(bundle.get("units", []))
            or coverage_result.get("processed_spans") != len(segments)
            or coverage_result.get("page_ledger") != bundle.get("page_ledger")):
        blockers.append("RESULT_SOURCE_COVERAGE_NOT_VERIFIED")
    content_ok = False
    if result.get("content_contract_version") == CONTENT_VERSION and not bundle.get("followup"):
        assessment = content_assessment(bundle, result.get("chapters", []), result.get("synthesis", {}))
        content_ok = (assessment["content_readiness"] == "ready"
                      and result.get("content_readiness") == "ready"
                      and assessment["topic_coverage"] == result.get("topic_coverage")
                      and assessment["synthesis_coverage"] == result.get("synthesis_coverage")
                      and not result.get("content_gaps") and not result.get("gaps"))
    if package and sample:
        financial = next(r for r in package.reviews if r.discipline == "financial")
        if {c.check_id for c in financial.topic_checks} != set(sample["reference_topic_ids"]):
            blockers.append("FIXED_REFERENCE_TOPICS_NOT_ALL_CHECKED")
        expected_followups = set(sample["followups"])
        technical = next(r for r in package.reviews if r.discipline == "technical")
        checks = {c.check_id for c in technical.issues if c.status == "passed"}
        if not expected_followups <= checks:
            blockers.append("FIXED_FOLLOWUP_REVIEW_INCOMPLETE")
    generation_ok, followups_ok = await _runtime(db, run, artifact, package, current_candidate, sample)
    return automated_assurance(bundle, result, status=run.status, data_blockers=blockers,
                               content_verified=content_ok, verification=package, candidate=current_candidate,
                               real_generation_verified=generation_ok, real_followups_verified=followups_ok, current=current)


async def register(actor: UUID, request: RegisterAssessment, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await store.require_developer(db, actor, lock=True)
        run = await store.owned(db, actor, request.run_id)
        artifact = await _result(db, run)
        if run.status not in {"draft_ready", "partial"} or artifact is None:
            raise reviews.ReviewError("BETA_FINISHED_SNAPSHOT_REQUIRED")
        previous = await db.scalar(select(FullAnalysisBetaAssessment).where(
            FullAnalysisBetaAssessment.actor_id == actor, FullAnalysisBetaAssessment.request_key == request.request_key))
        material = request.model_dump(mode="json")
        if previous:
            if previous.payload.get("request") != material or digest(previous.payload) != previous.payload_sha256:
                raise reviews.ReviewError("BETA_ASSESSMENT_IDEMPOTENCY_CONFLICT")
            return {"assessment_id": str(previous.id), **await compute(db, run, request.verification)}
        assurance = await compute(db, run, request.verification)
        payload = {"request": material, "assurance": assurance, "input_sha256": run.input_sha256,
                   "result_sha256": artifact.payload_sha256 if artifact else None,
                   "scope": {"build_id": run.build_id, "binding": run.input_bundle["binding"],
                             "identity": run.input_bundle["identity"], "template": run.input_bundle["template"],
                             "requirements_sha256": digest(run.input_bundle["requirements"]),
                             "template_version": TEMPLATE_VERSION, "policy_version": POLICY_VERSION}}
        row = FullAnalysisBetaAssessment(id=uuid4(), actor_id=actor, request_key=request.request_key,
                                         run_id=run.id, payload=payload, payload_sha256=digest(payload))
        db.add(row)
        await db.flush()
        log.info("Automatic Beta assessment recorded id=%s eligible=%s", row.id, assurance["beta_release_eligible"])
        return {"assessment_id": str(row.id), **assurance}


async def assessment(db: AsyncSession, assessment_id: UUID, *, lock: bool = False) -> tuple[FullAnalysisBetaAssessment, FullAnalysisRun]:
    query = select(FullAnalysisBetaAssessment).where(FullAnalysisBetaAssessment.id == assessment_id)
    row = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    if row is None:
        raise reviews.ReviewError("BETA_REPORT_UNAVAILABLE", 404)
    if digest(row.payload) != row.payload_sha256:
        raise reviews.ReviewError("BETA_ASSESSMENT_INTEGRITY_FAILURE")
    run = await db.get(FullAnalysisRun, row.run_id)
    artifact = await _result(db, run) if run else None
    if (run is None or run.input_sha256 != row.payload["input_sha256"] or artifact is None
            or artifact.payload_sha256 != row.payload["result_sha256"]):
        raise reviews.ReviewError("BETA_SNAPSHOT_CHANGED")
    return row, run


async def _head(db: AsyncSession, assessment_id: UUID) -> FullAnalysisBetaReleaseEvent | None:
    head = await db.scalar(select(FullAnalysisBetaReleaseEvent).where(
        FullAnalysisBetaReleaseEvent.assessment_id == assessment_id).order_by(FullAnalysisBetaReleaseEvent.sequence.desc()).limit(1))
    if head and digest(head.payload) != head.payload_sha256:
        raise reviews.ReviewError("BETA_RELEASE_INTEGRITY_FAILURE")
    return head


async def change_release(actor: UUID, assessment_id: UUID, request: ReleaseChange, *,
                         sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await store.require_developer(db, actor, lock=True)
        row, run = await assessment(db, assessment_id, lock=True)
        if row.actor_id != actor or run.owner_id != actor:
            raise reviews.ReviewError("BETA_REPORT_UNAVAILABLE", 404)
        old = await db.scalar(select(FullAnalysisBetaReleaseEvent).where(
            FullAnalysisBetaReleaseEvent.actor_id == actor, FullAnalysisBetaReleaseEvent.request_key == request.request_key))
        material = {"assessment_id": str(assessment_id), **request.model_dump(mode="json")}
        head = await _head(db, assessment_id)
        if old:
            if old.payload != material or digest(old.payload) != old.payload_sha256:
                raise reviews.ReviewError("BETA_RELEASE_IDEMPOTENCY_CONFLICT")
            return {"event_id": str(old.id), "action": old.action, "current_action": head.action if head else None}
        if request.expected_previous_id != (head.id if head else None):
            raise reviews.ReviewError("BETA_RELEASE_VERSION_CONFLICT")
        if request.action == "publish":
            package = VerificationPackage.model_validate(row.payload["request"]["verification"])
            if not row.payload["assurance"]["beta_release_eligible"] or not (await compute(db, run, package))["beta_release_eligible"]:
                raise reviews.ReviewError("BETA_REPORT_NOT_ELIGIBLE")
        event = FullAnalysisBetaReleaseEvent(id=uuid4(), actor_id=actor, request_key=request.request_key,
            assessment_id=assessment_id, sequence=(head.sequence + 1 if head else 1), action=request.action,
            payload=material, payload_sha256=digest(material))
        db.add(event)
        await db.flush()
        return {"event_id": str(event.id), "action": event.action, "current_action": event.action}


async def released(db: AsyncSession, assessment_id: UUID) -> tuple[FullAnalysisBetaAssessment, FullAnalysisRun, dict[str, Any]]:
    if not settings.full_analysis_beta_enabled:
        raise reviews.ReviewError("BETA_ANALYSIS_DISABLED", 503)
    row, run = await assessment(db, assessment_id)
    head = await _head(db, assessment_id)
    if not head or head.action != "publish" or not row.payload["assurance"]["beta_release_eligible"]:
        raise reviews.ReviewError("BETA_REPORT_UNAVAILABLE", 404)
    package = VerificationPackage.model_validate(row.payload["request"]["verification"])
    assurance = await compute(db, run, package)
    if not assurance["beta_release_eligible"]:
        raise reviews.ReviewError("BETA_REPORT_UNAVAILABLE", 404)
    latest = await _head(db, assessment_id)
    if latest is None or latest.id != head.id or latest.action != "publish":
        raise reviews.ReviewError("BETA_REPORT_UNAVAILABLE", 404)
    return row, run, assurance


def public_result(result: dict[str, Any]) -> dict[str, Any]:
    # An allowlist, never the internal run/event/model payload or user question.
    value = {key: result[key] for key in ("chapters", "synthesis", "topic_coverage", "synthesis_coverage",
            "calculations", "coverage", "content_contract_version", "content_readiness") if key in result}
    value['scope_limitations'] = {key: {name: row[name] for name in ('reason', 'checked_pages', 'evidence_refs') if name in row}
                                  for key, row in result.get('scope_limitations', {}).items()}
    return value


async def read_release(actor: UUID, assessment_id: UUID, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await reader(db, actor)
        row, run, assurance = await released(db, assessment_id)
        artifact = await _result(db, run)
        return {"publication_id": str(row.id), "identity": run.input_bundle["identity"],
                "pdf_sha256": run.input_bundle["binding"]["pdf_sha256"],
                "assurance": assurance, "result": public_result(artifact.payload)}


async def catalog(actor: UUID, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await reader(db, actor)
        if not settings.full_analysis_beta_enabled:
            return {"enabled": False, "items": [], "evaluation_policy_version": POLICY_VERSION}
        rows = (await db.scalars(select(FullAnalysisBetaAssessment).order_by(
            FullAnalysisBetaAssessment.created_at.desc()).limit(100))).all()
        items = []
        for row in rows:
            if not row.payload.get("assurance", {}).get("beta_release_eligible"):
                continue
            try:
                _, run, assurance = await released(db, row.id)
            except reviews.ReviewError:
                continue
            items.append({"publication_id": str(row.id), "identity": run.input_bundle["identity"], "assurance": assurance})
        return {"enabled": True, "items": items, "evaluation_policy_version": POLICY_VERSION}
