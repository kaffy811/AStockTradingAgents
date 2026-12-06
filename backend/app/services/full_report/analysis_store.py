"""Short-transaction job operations with ownership checks and worker fencing."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.full_report_analysis import FullAnalysisArtifact, FullAnalysisEvent, FullAnalysisModelCall, FullAnalysisRun
from app.models.user import User
from app.services.full_report.analysis_contracts import ANALYSIS_VERSION, Followup, StartAnalysis
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, freeze_bundle, processor_fingerprint, redact_contacts
from app.services.full_report.parser import digest
from app.services.full_report.readiness import g1_readiness
from app.services.full_report.reviews import ReviewError
from app.services.full_report.analysis_validation import VALIDATOR_VERSION

Sessions = async_sessionmaker[AsyncSession]
TERMINAL = {"failed", "cancelled", "draft_ready", "partial"}
LEASE_SECONDS = 150


def now() -> datetime:
    return datetime.now(timezone.utc)


async def bounded(db: AsyncSession) -> None:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise ReviewError("ANALYSIS_REQUIRES_POSTGRESQL", 503)
    await db.execute(text("SET LOCAL lock_timeout='3s'"))
    await db.execute(text("SET LOCAL statement_timeout='15s'"))
    guards = await db.scalar(text("""SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal
        AND tgenabled IN ('O','A') AND tgrelid IN (
          to_regclass('full_analysis_runs'),to_regclass('full_analysis_artifacts'),to_regclass('full_analysis_events'),
          to_regclass('full_analysis_model_calls'),to_regclass('full_report_template_releases'),to_regclass('full_analysis_quota_settlements'))
        AND tgname IN ('immutable_full_analysis','immutable_full_analysis_truncate','immutable_full_analysis_input',
                      'immutable_full_analysis_call','immutable_full_analysis_call_truncate')"""))
    if guards != 12:
        raise ReviewError("ANALYSIS_AUDIT_GUARDS_MISSING", 503)


async def require_developer(db: AsyncSession, actor: UUID, *, lock: bool = False) -> User:
    query = select(User).where(User.id == actor).execution_options(populate_existing=True)
    user = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    # Existing administrative capability is used, not assigned here. Review
    # roles and ordinary user flags cannot open this development-only feature.
    if user is None or not user.is_active or not user.is_admin:
        raise ReviewError("INTERNAL_ANALYSIS_DEVELOPER_REQUIRED", 403)
    return user


async def owned(db: AsyncSession, actor: UUID, run_id: UUID, *, lock: bool = False) -> FullAnalysisRun:
    await require_developer(db, actor)
    query = select(FullAnalysisRun).where(FullAnalysisRun.id == run_id, FullAnalysisRun.owner_id == actor)
    run = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    if run is None:
        raise ReviewError("ANALYSIS_NOT_FOUND", 404)
    if (run.audience != "internal" or run.release_eligible or digest(run.input_bundle) != run.input_sha256
            or run.input_bundle.get("analysis_version") != ANALYSIS_VERSION):
        raise ReviewError("ANALYSIS_INPUT_INTEGRITY_FAILURE")
    return run


def event(db: AsyncSession, run: FullAnalysisRun, kind: str, **details: Any) -> None:
    db.add(FullAnalysisEvent(run_id=run.id, generation=run.generation, kind=kind, details=details))
    run.updated_at = now()


async def create_run(actor: UUID, request: StartAnalysis, *, sessions: Sessions = AsyncSessionLocal,
                     diagnostic: bool = False) -> dict[str, Any]:
    # Serialize same-account registration. No model invocation or nested database
    # acquisition occurs while this connection is held.
    async with sessions.begin() as db:
        await bounded(db)
        await require_developer(db, actor, lock=True)
        existing = await db.scalar(select(FullAnalysisRun).where(
            FullAnalysisRun.owner_id == actor, FullAnalysisRun.request_key == request.request_key))
        if existing:
            if (existing.build_id != request.build_id or existing.input_bundle.get("followup")
                    or bool(existing.input_bundle.get('diagnostic_probe')) != diagnostic):
                raise ReviewError("ANALYSIS_IDEMPOTENCY_CONFLICT")
            return run_view(existing)
        active = await db.scalar(select(func.count()).select_from(FullAnalysisRun).where(
            FullAnalysisRun.owner_id == actor, FullAnalysisRun.status.in_(["queued", "running"])))
        if active >= 2:
            raise ReviewError("ANALYSIS_ACTIVE_LIMIT", 429)
        bundle = await freeze_bundle(db, request.build_id)
        bundle["readiness"] = await g1_readiness(db, request.build_id)
        from app.services.full_report.beta_store import candidate
        execution_candidate = candidate()
        if execution_candidate:
            bundle["execution_candidate"] = execution_candidate.model_dump(mode="json")
        from app.services.full_report.phase_budget import policy
        from app.services.full_report.execution_limits import output_limits
        from app.services.full_report.analysis_model import _limit
        bundle['execution_limits'] = {'output_tokens': output_limits(),
            'run_tokens': _limit('FULL_ANALYSIS_RUN_TOKENS',2_000_000)}
        if policy() is not None:
            bundle['execution_limits']['phase_policy'] = policy()
        if diagnostic:
            # Server-only capability: absent from StartAnalysis/API request schema.
            bundle['diagnostic_probe'] = True
        provider = settings.llm_provider.lower()
        if provider != "gemini":
            raise ReviewError("ANALYSIS_CONFIGURED_PROVIDER_UNSUPPORTED", 503)
        run = FullAnalysisRun(id=uuid4(), owner_id=actor, request_key=request.request_key,
                              build_id=request.build_id, input_bundle=bundle, input_sha256=digest(bundle),
                              provider=provider, model=settings.gemini_model, audience="internal", release_eligible=False,
                              status="queued", stage="queued", generation=0, cancel_requested=False,
                              retryable=False, attempts=0)
        db.add(run)
        await db.flush()
        event(db, run, "queued", total_units=len(bundle["units"]), total_pages=len(bundle["page_ledger"]))
        return run_view(run)


async def create_followup(actor: UUID, parent_id: UUID, request: Followup, *,
                          sessions: Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await require_developer(db, actor, lock=True)
        parent = await owned(db, actor, parent_id)
        if parent.status not in {"partial", "draft_ready"} or parent.input_bundle.get("followup"):
            raise ReviewError("ANALYSIS_PARENT_SNAPSHOT_REQUIRED")
        if parent.input_bundle.get("validator_version") != VALIDATOR_VERSION:
            raise ReviewError("ANALYSIS_SNAPSHOT_RULES_CHANGED_REGENERATE")
        from app.services.full_report.question_scope import QuestionScopeError, validate_snapshot_question
        try:
            allowed_fact_ids = await validate_snapshot_question(db, request.question, parent.input_bundle['identity'],parent.input_bundle['facts'])
        except QuestionScopeError as exc:
            raise ReviewError(exc.code,exc.status) from None
        from app.services.full_report import reviews
        context = await reviews._context(db, parent.build_id, lock=False)
        if context.binding.model_dump(mode="json") != parent.input_bundle["binding"]:
            raise ReviewError("ANALYSIS_INPUT_CHANGED")
        artifact = await db.scalar(select(FullAnalysisArtifact).where(
            FullAnalysisArtifact.run_id == parent_id, FullAnalysisArtifact.artifact_key == "result"))
        if artifact is None or digest(artifact.payload) != artifact.payload_sha256:
            raise ReviewError("ANALYSIS_RESULT_INTEGRITY_FAILURE")
        followup = {"parent_run_id": str(parent_id), "snapshot_sha256": artifact.payload_sha256,
                    "question": redact_contacts(request.question), "snapshot": artifact.payload,
                    "allowed_fact_ids": sorted(allowed_fact_ids or [])}
        existing = await db.scalar(select(FullAnalysisRun).where(
            FullAnalysisRun.owner_id == actor, FullAnalysisRun.request_key == request.request_key))
        if existing:
            if existing.input_bundle.get("followup") != followup:
                raise ReviewError("ANALYSIS_IDEMPOTENCY_CONFLICT")
            return run_view(existing)
        active = await db.scalar(select(func.count()).select_from(FullAnalysisRun).where(
            FullAnalysisRun.owner_id == actor, FullAnalysisRun.status.in_(["queued", "running"])))
        if active >= 2:
            raise ReviewError("ANALYSIS_ACTIVE_LIMIT", 429)
        bundle = {**parent.input_bundle, "followup": followup}
        run = FullAnalysisRun(id=uuid4(), owner_id=actor, request_key=request.request_key, build_id=parent.build_id,
                              input_bundle=bundle, input_sha256=digest(bundle), provider=parent.provider, model=parent.model,
                              audience="internal", release_eligible=False, status="queued", stage="queued", generation=0,
                              cancel_requested=False, retryable=False, attempts=0)
        db.add(run)
        await db.flush()
        event(db, run, "followup_queued", parent_run_id=str(parent_id), snapshot_sha256=artifact.payload_sha256)
        return run_view(run)


def run_view(run: FullAnalysisRun) -> dict[str, Any]:
    bundle = run.input_bundle
    stale = (bundle.get("validator_version") != VALIDATOR_VERSION or
             (bundle.get("processor_sha256") is not None and bundle["processor_sha256"] != PROCESSOR_AT_IMPORT))
    from app.services.full_report.beta_assurance import draft_assurance
    return {"run_id": str(run.id), "build_id": run.build_id, "input_sha256": run.input_sha256,
            "status": run.status, "stage": run.stage, "generation": run.generation,
            "cancel_requested": run.cancel_requested, "error_code": run.error_code,
            "retryable": not stale and (run.retryable or run.error_code == "ANALYSIS_QUOTA_EXCEEDED"),
            "requires_regeneration": bool(stale),
            "audience": "internal", "release_eligible": False, "full_analysis_complete": False,
            "notice": "内部 AI 分析草稿，未经人工复核", "identity": bundle["identity"],
            "assurance": draft_assurance(bundle, None, run.status),
            "total_units": len(bundle["units"]), "total_pages": len(bundle["page_ledger"]),
            "provider": run.provider, "model": run.model,
            "processor_sha256": bundle.get("processor_sha256"),
            "versions": {key: bundle.get(key) for key in ("analysis_version", "bundle_version", "prompt_version", "validator_version")},
            "mode": "followup" if bundle.get("followup") else "full_report",
            "parent_run_id": bundle.get("followup", {}).get("parent_run_id"),
            "readiness": bundle["readiness"], "gaps": bundle["gaps"],
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "updated_at": run.updated_at.isoformat() if run.updated_at else None}


async def get_run(actor: UUID, run_id: UUID, *, after: int = 0, sessions: Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        run = await owned(db, actor, run_id)
        return await run_detail(db, run, after=after)


async def run_detail(db: AsyncSession, run: FullAnalysisRun, *, after: int = 0) -> dict[str, Any]:
    """Trusted reader helper; callers must first enforce the proper owner boundary."""
    artifacts = (await db.scalars(select(FullAnalysisArtifact).where(FullAnalysisArtifact.run_id == run.id))).all()
    for artifact in artifacts:
        if artifact.input_sha256 != run.input_sha256 or digest(artifact.payload) != artifact.payload_sha256:
            raise ReviewError("ANALYSIS_RESULT_INTEGRITY_FAILURE")
    events = (await db.scalars(select(FullAnalysisEvent).where(FullAnalysisEvent.run_id == run.id,
                              FullAnalysisEvent.id > after).order_by(FullAnalysisEvent.id).limit(100))).all()
    unit_artifacts = [a for a in artifacts if a.artifact_key.startswith("unit:")]
    result = next((a for a in artifacts if a.artifact_key == "result"), None)
    if run.status in {"draft_ready", "partial"} and result is None:
        raise ReviewError("ANALYSIS_TERMINAL_RESULT_MISSING")
    calls = (await db.scalars(select(FullAnalysisModelCall).options(defer(FullAnalysisModelCall.response)).where(FullAnalysisModelCall.run_id == run.id)
                              .order_by(FullAnalysisModelCall.created_at))).all()
    from app.models.full_report_analysis import FullAnalysisQuotaSettlement
    settlements = (await db.scalars(select(FullAnalysisQuotaSettlement).where(
        FullAnalysisQuotaSettlement.call_id.in_([c.id for c in calls])))).all() if calls else []
    charges = {s.call_id:s.charged_tokens for s in settlements}
    failure = await db.scalar(select(FullAnalysisEvent).where(FullAnalysisEvent.run_id == run.id,
                              FullAnalysisEvent.kind == 'failed').order_by(FullAnalysisEvent.id.desc()).limit(1))
    from app.services.full_report.analysis_contracts import CONTENT_VERSION
    payload = result.payload if result else {}
    content_status = (payload.get("content_readiness", "partial")
                      if payload.get("content_contract_version") == CONTENT_VERSION else "unassessed")
    from app.services.full_report.beta_assurance import draft_assurance
    return {**run_view(run), "processed_units": len(unit_artifacts),
            "assurance": draft_assurance(run.input_bundle, result.payload if result else None, run.status),
            "content_assessment": {"status": content_status, "expected_version": CONTENT_VERSION,
                                   "recorded_version": payload.get("content_contract_version")},
            "failure_detail": failure.details if failure else None,
            "model_usage": {"registered_calls": len(calls),
                "cached_responses": sum(bool((c.provider_metadata or {}).get("cache_from_call_id")) for c in calls),
                "reserved_tokens": sum(c.reserved_tokens for c in calls if not (c.provider_metadata or {}).get("cache_from_call_id")),
                "reported_tokens": sum(c.used_tokens or 0 for c in calls),
                "budget_charged_tokens": sum(charges.get(c.id,c.reserved_tokens) for c in calls
                                               if not (c.provider_metadata or {}).get("cache_from_call_id")),
                "unknown_usage_calls": sum(c.used_tokens is None for c in calls),
                "calls": [{"key": c.call_key, "status": c.status, "used_tokens": c.used_tokens,
                           "metadata": c.provider_metadata} for c in calls]},
            "result": result.payload if result else None, "result_sha256": result.payload_sha256 if result else None,
            "events": [{"id": e.id, "kind": e.kind, "details": e.details,
                        "created_at": e.created_at.isoformat()} for e in events],
            "next_after": events[-1].id if events else after}


async def cancel_run(actor: UUID, run_id: UUID, *, sessions: Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        run = await owned(db, actor, run_id, lock=True)
        if run.status not in TERMINAL:
            run.cancel_requested = True
            run.status, run.stage = "cancelled", "cancelled"
            run.generation += 1  # invalidates every outstanding worker write immediately
            run.lease_until = None
            event(db, run, "cancelled")
        return run_view(run)


async def retry_run(actor: UUID, run_id: UUID, *, sessions: Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        run = await owned(db, actor, run_id, lock=True)
        if run.input_bundle.get('diagnostic_probe'):
            raise ReviewError('ANALYSIS_DIAGNOSTIC_NO_RETRY')
        if run_view(run)["requires_regeneration"]:
            raise ReviewError("ANALYSIS_SNAPSHOT_RULES_CHANGED_REGENERATE")
        registered = run.retryable or run.error_code == "ANALYSIS_QUOTA_EXCEEDED"
        if run.status != "failed" or not registered or run.attempts >= 3:
            raise ReviewError("ANALYSIS_RETRY_NOT_REGISTERED")
        # Revalidate current original/rules before resuming a frozen input.
        from app.services.full_report import reviews
        context = await reviews._context(db, run.build_id, lock=False)
        if context.binding.model_dump(mode="json") != run.input_bundle["binding"]:
            raise ReviewError("ANALYSIS_INPUT_CHANGED")
        run.status, run.stage, run.error_code, run.retryable = "queued", "queued", None, False
        event(db, run, "retry_queued")
        return run_view(run)


async def claim_job(worker: str, *, sessions: Sessions = AsyncSessionLocal,
                    only_run_id: UUID | None = None) -> FullAnalysisRun | None:
    if processor_fingerprint() != PROCESSOR_AT_IMPORT:
        raise ReviewError("ANALYSIS_PROCESS_RESTART_REQUIRED",503)
    async with sessions.begin() as db:
        await bounded(db)
        query = select(FullAnalysisRun).where(or_(FullAnalysisRun.status == "queued",
            and_(FullAnalysisRun.status == "running", FullAnalysisRun.lease_until < now())))
        # During a rollout an old worker must not claim/fail a new worker's job.
        query = query.where(FullAnalysisRun.input_bundle['processor_sha256'].astext == PROCESSOR_AT_IMPORT)
        if only_run_id is not None:
            query = query.where(FullAnalysisRun.id == only_run_id)
        else:
            query = query.where(FullAnalysisRun.input_bundle['diagnostic_probe'].astext.is_(None))
        run = await db.scalar(query.order_by(FullAnalysisRun.created_at)
                             .with_for_update(skip_locked=True, key_share=True).limit(1))
        if run is None:
            return None
        if (run.input_bundle.get("validator_version") != VALIDATOR_VERSION or
            (run.input_bundle.get("processor_sha256") and (run.input_bundle["processor_sha256"] != PROCESSOR_AT_IMPORT
                                                          or processor_fingerprint() != PROCESSOR_AT_IMPORT))):
            run.status, run.stage, run.error_code, run.lease_until = "failed", "failed", "ANALYSIS_PROCESSOR_CHANGED_REGENERATE", None
            event(db, run, "failed", error_code=run.error_code)
            return None
        try:
            await require_execution_owner(db, run)
        except ReviewError as exc:
            if exc.status != 403:
                raise
            run.status, run.stage, run.error_code = "failed", "failed", exc.code
            run.lease_until = None
            event(db, run, "failed", error_code=exc.code)
            return None
        if digest(run.input_bundle) != run.input_sha256 or run.attempts >= 3:
            run.status, run.error_code = "failed", "ANALYSIS_INPUT_OR_ATTEMPT_LIMIT"
            return None
        run.status, run.stage, run.worker_id = "running", "chapters", worker
        run.generation += 1
        run.attempts += 1
        run.heartbeat_at, run.lease_until = now(), now() + timedelta(seconds=LEASE_SECONDS)
        event(db, run, "claimed", worker=worker, attempt=run.attempts)
        await db.flush()
        return run


async def fenced(db: AsyncSession, run_id: UUID, generation: int, *, verify_processor: bool = True) -> FullAnalysisRun:
    run = await db.scalar(select(FullAnalysisRun).where(FullAnalysisRun.id == run_id).with_for_update(key_share=True))
    if (run is None or run.status != "running" or run.cancel_requested or run.generation != generation
            or run.lease_until is None or run.lease_until < now()):
        raise ReviewError("ANALYSIS_WORKER_FENCED")
    await require_execution_owner(db, run, dispatch=verify_processor)
    if verify_processor and (run.input_bundle.get("validator_version") != VALIDATOR_VERSION or
        (run.input_bundle.get("processor_sha256") and (run.input_bundle["processor_sha256"] != PROCESSOR_AT_IMPORT
                                                     or processor_fingerprint() != PROCESSOR_AT_IMPORT))):
        raise ReviewError("ANALYSIS_PROCESSOR_CHANGED_REGENERATE")
    return run


async def require_execution_owner(db: AsyncSession, run: FullAnalysisRun, *, dispatch: bool = True) -> None:
    if run.input_bundle.get('user_access'):
        from app.services.full_report.user_jobs import require_executor
        await require_executor(db, run, dispatch=dispatch)
    else:
        await require_developer(db, run.owner_id)


async def checkpoint(run_id: UUID, generation: int, key: str, payload: dict[str, Any], *,
                     sessions: Sessions = AsyncSessionLocal) -> None:
    async with sessions.begin() as db:
        await bounded(db)
        run = await fenced(db, run_id, generation)
        old = await db.scalar(select(FullAnalysisArtifact).where(FullAnalysisArtifact.run_id == run_id,
                                                               FullAnalysisArtifact.artifact_key == key))
        if old:
            if old.input_sha256 != run.input_sha256 or old.payload_sha256 != digest(payload):
                raise ReviewError("ANALYSIS_CHECKPOINT_CONFLICT")
            return
        db.add(FullAnalysisArtifact(run_id=run_id, artifact_key=key, input_sha256=run.input_sha256,
                                   payload_sha256=digest(payload), payload=payload))
        run.stage = key.split(":")[0]
        event(db, run, "checkpoint", artifact_key=key)


async def saved(run_id: UUID, key: str, *, sessions: Sessions = AsyncSessionLocal) -> dict[str, Any] | None:
    async with sessions() as db:
        artifact = await db.scalar(select(FullAnalysisArtifact).where(FullAnalysisArtifact.run_id == run_id,
                                                                     FullAnalysisArtifact.artifact_key == key))
        if artifact and digest(artifact.payload) != artifact.payload_sha256:
            raise ReviewError("ANALYSIS_CHECKPOINT_INTEGRITY_FAILURE")
        return artifact.payload if artifact else None


async def heartbeat(run_id: UUID, generation: int, *, sessions: Sessions = AsyncSessionLocal) -> None:
    async with sessions.begin() as db:
        await bounded(db)
        run = await fenced(db, run_id, generation)
        run.heartbeat_at, run.lease_until = now(), now() + timedelta(seconds=LEASE_SECONDS)


async def finish(run_id: UUID, generation: int, status: str, *, code: str | None = None,
                 retryable: bool = False, sessions: Sessions = AsyncSessionLocal,
                 details: dict[str, Any] | None = None) -> None:
    async with sessions.begin() as db:
        await bounded(db)
        run = await fenced(db, run_id, generation, verify_processor=status in {"draft_ready", "partial"})
        if status in {"draft_ready", "partial"}:
            artifact = await db.scalar(select(FullAnalysisArtifact).where(
                FullAnalysisArtifact.run_id == run_id, FullAnalysisArtifact.artifact_key == "result"))
            if (artifact is None or artifact.input_sha256 != run.input_sha256
                    or digest(artifact.payload) != artifact.payload_sha256):
                raise ReviewError("ANALYSIS_TERMINAL_RESULT_MISSING")
            payload = artifact.payload
            if payload.get("audience") != "internal" or payload.get("release_eligible") is not False or payload.get("full_analysis_complete") is not False:
                raise ReviewError("ANALYSIS_PUBLICATION_BOUNDARY_INVALID")
            if status == "draft_ready":
                if run.input_bundle.get("followup"):
                    from app.services.full_report.followup_boundaries import decision
                    boundary = decision(run.input_bundle, at=run.created_at)
                    ready = ((bool(payload.get("claims")) and not payload.get('boundary_response')) or
                             (boundary is not None and payload.get('boundary_response') == boundary and payload.get('claims') == []))
                    ready &= payload.get("snapshot_sha256") == run.input_bundle["followup"]["snapshot_sha256"]
                else:
                    from app.services.full_report.quarter_scope import limitations
                    from app.services.full_report.content_readiness import TOPICS
                    scope = limitations(run.input_bundle)
                    limited_modules = {m for m in {t.module for t in TOPICS}
                                       if all(f'{t.module}.{t.key}' in scope for t in TOPICS if t.module == m)}
                    ready = (len(payload.get("synthesis", {}).get("groups", {})) == 4
                             and len(payload.get("chapters", [])) == 9
                             and all(c.get("claims") or c.get('module') in limited_modules for c in payload["chapters"])
                             and payload.get("coverage", {}).get("all_spans_processed") is True)
                if not ready:
                    raise ReviewError("ANALYSIS_DRAFT_NOT_READY")
        run.status, run.stage, run.error_code = status, status, code
        run.retryable, run.lease_until = retryable, None
        detail_kind = 'quota' if code == 'ANALYSIS_QUOTA_EXCEEDED' else 'provider' if (code or '').startswith('ANALYSIS_PROVIDER_') else 'diagnostic'
        event(db, run, status, error_code=code, **({detail_kind:details} if details else {}))
