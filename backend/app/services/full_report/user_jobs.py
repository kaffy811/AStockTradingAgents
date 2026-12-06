"""Ordinary-user private jobs; never grant access to internal administrator APIs."""
from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4
import hashlib
import hmac

from pydantic import Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisRun
from app.models.full_report_evidence import ReportEvidenceBuild, ReportRevision
from app.models.full_report_user_job import FullAnalysisUserJob
from app.models.user import User
from app.services.full_report import analysis_store as store, beta_store, phase_budget, reviews
from app.services.full_report.analysis_contracts import Followup, StartAnalysis, StrictModel
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, check_archived_sources, freeze_bundle, redact_contacts
from app.services.full_report.analysis_validation import VALIDATOR_VERSION
from app.services.full_report.parser import digest
from app.services.full_report.question_scope import QuestionScopeError, validate_snapshot_question
from app.services.full_report.readiness import g1_readiness

POLICY = 'private-fixed-pilot-v1'


def enrolled(actor: UUID) -> bool:
    """Explicit rollout switch; authentication and source admission still apply."""
    return settings.full_analysis_user_open_enrollment or str(actor) in settings.full_analysis_user_ids


class RetryJob(StrictModel):
    request_key: UUID
    expected_generation: int = Field(ge=0)


class UserQuestion(Followup):
    previous_job_id: UUID | None = None


async def bounded(db: AsyncSession) -> None:
    await store.bounded(db)
    count = await db.scalar(text("""SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal
        AND tgenabled IN ('O','A') AND tgrelid=to_regclass('full_analysis_user_jobs')
        AND tgname IN ('immutable_full_analysis','immutable_full_analysis_truncate')"""))
    if count != 2:
        raise reviews.ReviewError('USER_ANALYSIS_AUDIT_GUARDS_MISSING', 503)


async def member(db: AsyncSession, actor: UUID, *, create: bool = False, lock: bool = False) -> User:
    query = select(User).where(User.id == actor).execution_options(populate_existing=True)
    user = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    if user is None or not user.is_active:
        raise reviews.ReviewError('USER_ANALYSIS_UNAVAILABLE', 403)
    if create and (not settings.full_analysis_user_enabled or not enrolled(actor)):
        raise reviews.ReviewError('USER_ANALYSIS_DISABLED', 403)
    return user


async def require_executor(db: AsyncSession, run: FullAnalysisRun, *, dispatch: bool) -> None:
    await bounded(db)
    access = run.input_bundle.get('user_access', {})
    try:
        job_id = UUID(access['job_id'])
    except (ValueError, KeyError, TypeError):
        raise reviews.ReviewError('USER_ANALYSIS_ADMISSION_INVALID', 403) from None
    job = await db.get(FullAnalysisUserJob, job_id)
    if (job is None or job.owner_id != run.owner_id or job.run_id != run.id
            or job.request_key != run.request_key or job.input_sha256 != run.input_sha256
            or digest(job.payload) != job.payload_sha256 or access.get('policy') != POLICY
            or job.kind != ('followup' if run.input_bundle.get('followup') else 'generation')
            or digest(run.input_bundle) != run.input_sha256):
        raise reviews.ReviewError('USER_ANALYSIS_ADMISSION_INVALID', 403)
    if dispatch:
        await member(db, run.owner_id, create=True)
        if job.payload.get('source_publication_id'):
            publication = UUID(job.payload['source_publication_id'])
            head = await beta_store._head(db, publication)
            if head is None or head.action != 'publish':
                raise reviews.ReviewError('USER_ANALYSIS_SOURCE_WITHDRAWN', 403)


async def owned(db: AsyncSession, actor: UUID, job_id: UUID, *, lock: bool = False) -> tuple[FullAnalysisUserJob, FullAnalysisRun]:
    await member(db, actor)
    job = await db.scalar(select(FullAnalysisUserJob).where(
        FullAnalysisUserJob.id == job_id, FullAnalysisUserJob.owner_id == actor))
    if job is None:
        raise reviews.ReviewError('USER_ANALYSIS_NOT_FOUND', 404)
    query = select(FullAnalysisRun).where(FullAnalysisRun.id == job.run_id, FullAnalysisRun.owner_id == actor)
    run = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    if run is None:
        raise reviews.ReviewError('USER_ANALYSIS_NOT_FOUND', 404)
    await require_executor(db, run, dispatch=False)
    return job, run


def view(job: FullAnalysisUserJob, run: FullAnalysisRun) -> dict[str, Any]:
    stale = (run.input_bundle.get('processor_sha256') != PROCESSOR_AT_IMPORT
             or run.input_bundle.get('validator_version') != VALIDATOR_VERSION)
    return {'job_id': str(job.id), 'request_key': str(job.request_key), 'build_id': run.build_id,
            'kind': job.kind, 'status': run.status, 'stage': run.stage,
            'generation': run.generation, 'error_code': run.error_code,
            'retryable': not stale and run.status == 'failed' and (run.retryable or run.error_code == 'ANALYSIS_QUOTA_EXCEEDED'),
            'requires_regeneration': stale, 'identity': run.input_bundle['identity'],
            'pdf_sha256': run.input_bundle['binding']['pdf_sha256'],
            'total_units': len(run.input_bundle['units']), 'full_analysis_complete': False,
            'notice': '本人私有 AI 草稿，未经独立验收或人工复核，不会自动发布。',
            'source_publication_id': job.payload.get('source_publication_id'),
            'source_job_id': job.payload.get('source_job_id'),
            'question': run.input_bundle.get('followup', {}).get('question'),
            'snapshot_sha256': run.input_bundle.get('followup', {}).get('snapshot_sha256'),
            'created_at': run.created_at.isoformat() if run.created_at else None,
            'updated_at': run.updated_at.isoformat() if run.updated_at else None}


async def catalog(actor: UUID, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await member(db, actor)
        enabled = settings.full_analysis_user_enabled and enrolled(actor)
        pause_code = None if settings.full_analysis_paid_execution_enabled else 'ANALYSIS_PAID_EXECUTION_DISABLED'
        items = []
        if enabled:
            try:
                available = await phase_budget.remaining(db)
            except reviews.ReviewError as exc:
                available = 0
                pause_code = exc.code
            if available < settings.full_analysis_user_run_tokens:
                pause_code = 'ANALYSIS_PHASE_BUDGET_INSUFFICIENT'
            rows = (await db.execute(select(ReportEvidenceBuild, ReportRevision).join(
                ReportRevision, ReportRevision.revision_id == ReportEvidenceBuild.revision_id).where(
                ReportEvidenceBuild.build_id.in_(settings.full_analysis_user_build_ids)))).all()
            for build, revision in rows:
                # A paused entrance only lists metadata. Re-reading every page
                # cannot make an already forbidden generation admissible, and
                # used to hold the request while scanning all eight originals.
                # The POST and resumed worker retain full fresh source checks.
                blockers = []
                if settings.full_analysis_paid_execution_enabled:
                    try:
                        context = await reviews._context(db, build.build_id, lock=False)
                        bundle = await freeze_bundle(db, build.build_id)
                        blockers = beta_store.generation_data_blockers(context, bundle)
                    except reviews.ReviewError as exc:
                        blockers = [exc.code]
                if available < settings.full_analysis_user_run_tokens:
                    blockers.append('ANALYSIS_PHASE_BUDGET_INSUFFICIENT')
                if not settings.full_analysis_paid_execution_enabled:
                    blockers.append('ANALYSIS_PAID_EXECUTION_DISABLED')
                items.append({'build_id': build.build_id, 'identity': revision.metadata_snapshot,
                              'generation_allowed': not blockers, 'blockers': blockers})
        jobs = (await db.scalars(select(FullAnalysisUserJob).where(FullAnalysisUserJob.owner_id == actor)
                                .order_by(FullAnalysisUserJob.created_at.desc()).limit(50))).all()
        own = []
        for job in jobs:
            _, run = await owned(db, actor, job.id)
            own.append(view(job, run))
        owner_scope = hmac.new(settings.secret_key.encode(), actor.bytes, hashlib.sha256).hexdigest()
        return {'enabled': enabled, 'generation_paused': pause_code is not None, 'pause_code': pause_code,
                'scope': 'private_fixed_pilot', 'owner_scope': owner_scope, 'items': items, 'jobs': own,
                'generation_run_token_limit': settings.full_analysis_user_run_tokens,
                'followup_run_token_limit': settings.full_analysis_user_followup_tokens}


async def _existing(db: AsyncSession, actor: UUID, key: UUID, material: dict[str, Any]) -> dict[str, Any] | None:
    job = await db.scalar(select(FullAnalysisUserJob).where(
        FullAnalysisUserJob.owner_id == actor, FullAnalysisUserJob.request_key == key))
    if job:
        if job.payload != material or digest(job.payload) != job.payload_sha256:
            raise reviews.ReviewError('ANALYSIS_IDEMPOTENCY_CONFLICT', 409)
        _, run = await owned(db, actor, job.id)
        return view(job, run)
    if await db.scalar(select(FullAnalysisRun.id).where(FullAnalysisRun.owner_id == actor, FullAnalysisRun.request_key == key)):
        raise reviews.ReviewError('ANALYSIS_IDEMPOTENCY_CONFLICT', 409)
    return None


async def _admit(db: AsyncSession, actor: UUID, tokens: int) -> None:
    await member(db, actor, create=True)
    if not settings.full_analysis_paid_execution_enabled:
        raise reviews.ReviewError('ANALYSIS_PAID_EXECUTION_DISABLED',503)
    if await phase_budget.remaining(db) < tokens:
        raise reviews.ReviewError('ANALYSIS_PHASE_BUDGET_INSUFFICIENT', 429)
    active = await db.scalar(select(func.count()).select_from(FullAnalysisRun).where(
        FullAnalysisRun.owner_id == actor, FullAnalysisRun.status.in_(['queued', 'running'])))
    if active >= 2:
        raise reviews.ReviewError('ANALYSIS_ACTIVE_LIMIT', 429)


async def _register(db: AsyncSession, actor: UUID, key: UUID, build_id: str, bundle: dict[str, Any],
                    material: dict[str, Any], tokens: int) -> dict[str, Any]:
    if settings.llm_provider != 'gemini':
        raise reviews.ReviewError('ANALYSIS_CONFIGURED_PROVIDER_UNSUPPORTED', 503)
    job_id, run_id = uuid4(), uuid4()
    from app.services.full_report.execution_limits import output_limits
    bundle = {**bundle, 'user_access': {'job_id': str(job_id), 'policy': POLICY},
              'execution_limits': {'run_tokens': tokens, 'phase_policy': phase_budget.policy(),
                                   'output_tokens': output_limits()}}
    selected = beta_store.candidate()
    if selected is None:
        raise reviews.ReviewError('ANALYSIS_FIXED_CANDIDATE_REQUIRED', 503)
    bundle['execution_candidate'] = selected.model_dump(mode='json')
    run = FullAnalysisRun(id=run_id, owner_id=actor, request_key=key, build_id=build_id,
        input_bundle=bundle, input_sha256=digest(bundle), provider='gemini', model=settings.gemini_model,
        audience='internal', release_eligible=False, status='queued', stage='queued', generation=0,
        cancel_requested=False, retryable=False, attempts=0)
    db.add(run)
    await db.flush()
    job = FullAnalysisUserJob(id=job_id, owner_id=actor, request_key=key, run_id=run_id,
        kind=material['kind'], input_sha256=run.input_sha256, payload=material, payload_sha256=digest(material))
    db.add(job)
    await db.flush()
    store.event(db, run, 'user_job_registered', job_id=str(job_id), job_kind=job.kind)
    return view(job, run)


async def start(actor: UUID, request: StartAnalysis, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    material = {'kind': 'generation', 'build_id': request.build_id, 'policy': POLICY}
    async with sessions.begin() as db:
        await bounded(db)
        await member(db, actor, lock=True)
        existing = await _existing(db, actor, request.request_key, material)
        if existing:
            return existing
        await _admit(db, actor, settings.full_analysis_user_run_tokens)
        if request.build_id not in settings.full_analysis_user_build_ids:
            raise reviews.ReviewError('USER_ANALYSIS_SAMPLE_NOT_AVAILABLE', 404)
        context = await reviews._context(db, request.build_id, lock=False)
        bundle = await freeze_bundle(db, request.build_id)
        if beta_store.generation_data_blockers(context, bundle):
            raise reviews.ReviewError('USER_ANALYSIS_SOURCE_NOT_READY', 409)
        bundle['readiness'] = await g1_readiness(db, request.build_id)
        return await _register(db, actor, request.request_key, request.build_id, bundle, material,
                               settings.full_analysis_user_run_tokens)


async def ask(actor: UUID, request: Followup, *, publication_id: UUID | None = None,
              parent_job_id: UUID | None = None, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    if (publication_id is None) == (parent_job_id is None):
        raise reviews.ReviewError('USER_ANALYSIS_SOURCE_REQUIRED', 422)
    question = redact_contacts(request.question)
    previous_id = getattr(request, 'previous_job_id', None)
    material = {'kind': 'followup', 'question_sha256': digest(question), 'policy': POLICY,
                'previous_job_id': str(previous_id) if previous_id else None,
                'source_publication_id': str(publication_id) if publication_id else None,
                'source_job_id': str(parent_job_id) if parent_job_id else None}
    async with sessions.begin() as db:
        await bounded(db)
        await member(db, actor, lock=True)
        existing = await _existing(db, actor, request.request_key, material)
        if existing:
            return existing
        await _admit(db, actor, settings.full_analysis_user_followup_tokens)
        if publication_id:
            await beta_store.reader(db, actor)
            _, parent, _ = await beta_store.released(db, publication_id)
        else:
            _, parent = await owned(db, actor, parent_job_id)
            if parent.status != 'draft_ready' or parent.input_bundle.get('followup'):
                raise reviews.ReviewError('ANALYSIS_PARENT_SNAPSHOT_REQUIRED', 409)
        if (parent.input_bundle.get('processor_sha256') != PROCESSOR_AT_IMPORT
                or parent.input_bundle.get('validator_version') != VALIDATOR_VERSION):
            raise reviews.ReviewError('ANALYSIS_SNAPSHOT_RULES_CHANGED_REGENERATE', 409)
        context = await reviews._context(db, parent.build_id, lock=False)
        if context.binding.model_dump(mode='json') != parent.input_bundle['binding']:
            raise reviews.ReviewError('ANALYSIS_INPUT_CHANGED', 409)
        artifact = await beta_store._result(db, parent)
        if artifact is None:
            raise reviews.ReviewError('ANALYSIS_PARENT_SNAPSHOT_REQUIRED', 409)
        try:
            allowed = await validate_snapshot_question(db, request.question, parent.input_bundle['identity'], parent.input_bundle['facts'])
        except QuestionScopeError as exc:
            raise reviews.ReviewError(exc.code, exc.status) from None
        conversation = []
        previous = previous_id
        for _ in range(3):
            if previous is None:
                break
            previous_job, previous_run = await owned(db, actor, previous)
            old_followup = previous_run.input_bundle.get('followup', {})
            if (previous_job.kind != 'followup' or previous_run.status != 'draft_ready'
                    or old_followup.get('snapshot_sha256') != artifact.payload_sha256
                    or previous_run.build_id != parent.build_id
                    or previous_run.input_bundle.get('processor_sha256') != PROCESSOR_AT_IMPORT
                    or previous_job.payload.get('source_publication_id') != material['source_publication_id']
                    or previous_job.payload.get('source_job_id') != material['source_job_id']):
                raise reviews.ReviewError('USER_ANALYSIS_CONVERSATION_SCOPE_MISMATCH', 409)
            answer = await beta_store._result(db, previous_run)
            if answer is None:
                raise reviews.ReviewError('ANALYSIS_RESULT_INTEGRITY_FAILURE', 409)
            conversation.append({'question': old_followup['question'], 'claims': [
                {'text': c['text'], 'fact_ids': c.get('fact_ids', [])} for c in answer.payload.get('claims', [])[:3]]})
            previous = UUID(previous_job.payload['previous_job_id']) if previous_job.payload.get('previous_job_id') else None
        bundle = {**parent.input_bundle, 'followup': {'parent_run_id': str(parent.id),
            'snapshot_sha256': artifact.payload_sha256, 'snapshot': artifact.payload,
            'question': question, 'allowed_fact_ids': sorted(allowed or []),
            'conversation': list(reversed(conversation))}}
        return await _register(db, actor, request.request_key, parent.build_id, bundle, material,
                               settings.full_analysis_user_followup_tokens)


async def read(actor: UUID, job_id: UUID, *, after: int = 0,
               sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        job, run = await owned(db, actor, job_id)
        detail = await store.run_detail(db, run, after=after)
        result = detail.get('result')
        value = view(job, run)
        published = None
        if result and not value['requires_regeneration']:
            try:
                context = await reviews._context(db, run.build_id, lock=False)
                if context.binding.model_dump(mode='json') != run.input_bundle['binding']:
                    raise reviews.ReviewError('ANALYSIS_INPUT_CHANGED')
                await check_archived_sources(run.input_bundle, context)
                if job.payload.get('source_publication_id'):
                    await beta_store.released(db, UUID(job.payload['source_publication_id']))
            except reviews.ReviewError as exc:
                return {**value, 'result': None, 'processed_units': detail['processed_units'],
                        'source_status': 'unavailable', 'error_code': exc.code,
                        'result_sha256': detail.get('result_sha256'), 'events': [], 'next_after': after}
            if job.kind == 'generation':
                published = beta_store.public_result(result)
            else:
                published = {k: result[k] for k in ('claims', 'snapshot_sha256') if k in result}
                if result.get('boundary_response'):
                    published['boundary_response'] = {k: result['boundary_response'][k] for k in
                        ('type', 'text', 'evidence_status', 'model_dispatched') if k in result['boundary_response']}
                published['gaps'] = [{'code': g.get('code', 'EVIDENCE_GAP')} for g in result.get('gaps', []) if isinstance(g, dict)]
        return {**value, 'result': published, 'result_sha256': detail.get('result_sha256'),
                'processed_units': detail['processed_units'],
                'events': [{'id': e['id'], 'kind': e['kind'], 'created_at': e['created_at']} for e in detail['events']],
                'next_after': detail['next_after']}


async def cancel(actor: UUID, job_id: UUID, *, sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        job, run = await owned(db, actor, job_id, lock=True)
        if run.status in {'queued', 'running'}:
            run.cancel_requested = True
            run.generation += 1
            run.status = run.stage = 'cancelled'
            run.lease_until = None
            store.event(db, run, 'cancelled')
        return view(job, run)


async def retry(actor: UUID, job_id: UUID, request: RetryJob, *,
                sessions: store.Sessions = AsyncSessionLocal) -> dict[str, Any]:
    async with sessions.begin() as db:
        await bounded(db)
        await member(db, actor, lock=True)
        job, run = await owned(db, actor, job_id, lock=True)
        key = str(request.request_key)
        old = await db.scalar(select(FullAnalysisEvent).where(FullAnalysisEvent.run_id == run.id,
            FullAnalysisEvent.kind == 'user_retry_requested', FullAnalysisEvent.details['request_key'].astext == key))
        if old:
            if old.details.get('expected_generation') != request.expected_generation:
                raise reviews.ReviewError('ANALYSIS_IDEMPOTENCY_CONFLICT', 409)
            return view(job, run)
        if (run.generation != request.expected_generation or view(job, run)['requires_regeneration']
                or run.status != 'failed' or not (run.retryable or run.error_code == 'ANALYSIS_QUOTA_EXCEEDED')
                or run.attempts >= 3):
            raise reviews.ReviewError('ANALYSIS_RETRY_NOT_REGISTERED', 409)
        await _admit(db, actor, run.input_bundle['execution_limits']['run_tokens'])
        context = await reviews._context(db, run.build_id, lock=False)
        if context.binding.model_dump(mode='json') != run.input_bundle['binding']:
            raise reviews.ReviewError('ANALYSIS_INPUT_CHANGED', 409)
        run.status = run.stage = 'queued'
        run.error_code, run.retryable = None, False
        store.event(db, run, 'user_retry_requested', request_key=key, expected_generation=request.expected_generation)
        return view(job, run)
