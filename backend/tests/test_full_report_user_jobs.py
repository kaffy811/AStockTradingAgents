"""Real PostgreSQL private-capability boundaries; synthetic source/LLM fixtures.

These tests prove plumbing and isolation, not financial content acceptance.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisRun
from app.models.full_report_user_job import FullAnalysisUserJob
from app.services.full_report import analysis_store as store, beta_store, phase_budget, user_jobs
from app.services.full_report.analysis_contracts import StartAnalysis
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT
from app.services.full_report.analysis_model import reserve, settle
from app.services.full_report.beta_contracts import Candidate
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_full_report_analysis import analysis_env  # noqa: F401


@pytest.fixture
async def user_env(analysis_env, monkeypatch):
    e = analysis_env
    async with e.sessions.kw['bind'].begin() as conn:
        def install(sync):
            with Operations.context(MigrationContext.configure(sync)):
                e.scripts.get_revision('h2c3d4e5f6g7').module.upgrade()
        await conn.run_sync(install)
    for name, value in {
        'full_analysis_user_enabled': True,
        'full_analysis_paid_execution_enabled': True,
        'full_analysis_user_ids': [str(e.users['regular']), str(e.users['reviewer'])],
        'full_analysis_user_build_ids': [e.build],
        'full_analysis_phase_id': 'isolated-synthetic-phase',
        'full_analysis_phase_initial_tokens': 0,
        'full_analysis_phase_token_cap': 10_000_000,
        'llm_provider': 'gemini',
    }.items():
        monkeypatch.setattr(settings, name, value)
    # Deliberately incomplete fixture is admitted only for security tests.
    # The untouched admission helper is tested separately below.
    e.source_gate = beta_store.generation_data_blockers
    monkeypatch.setattr(beta_store, 'generation_data_blockers', lambda *_: [])
    monkeypatch.setattr(beta_store, 'candidate', lambda: Candidate(processor_sha256=PROCESSOR_AT_IMPORT,
        image_digest='sha256:'+'a'*64, release_manifest_sha256='b'*64))
    from app.services.security_entity_resolver import security_entity_resolver
    monkeypatch.setattr(security_entity_resolver, 'resolve_cn_name_mentions', AsyncMock(return_value=set()))
    return e


async def start(e, actor='regular', key=None):
    return await user_jobs.start(e.users[actor], StartAnalysis(build_id=e.build, request_key=key or uuid4()), sessions=e.sessions)


async def parent(e, actor='regular'):
    created = await start(e, actor)
    run = await store.claim_job('private-fixture', sessions=e.sessions)
    result = {'audience': 'internal', 'release_eligible': False, 'full_analysis_complete': False,
              'identity': run.input_bundle['identity'], 'binding': run.input_bundle['binding'],
              'chapters': [{'module': f'M{i:02}', 'claims': [{'claim_id': 'synthetic', 'text': '合成测试断言', 'fact_ids': [], 'citations': [], 'unit_id': 'synthetic', 'modules': ['M02']}]} for i in range(1, 10)],
              'synthesis': {'groups': {g: {'claim_id': g, 'text': '合成测试综合', 'fact_ids': [], 'citations': [], 'unit_id': 'M10', 'modules': ['M10']} for g in ('operations', 'profit_quality', 'cash_capital', 'material_risks')}},
              'coverage': {'all_spans_processed': True}, 'private_metadata': 'do-not-expose'}
    await store.checkpoint(run.id, run.generation, 'result', result, sessions=e.sessions)
    await store.finish(run.id, run.generation, 'draft_ready', sessions=e.sessions)
    return created, run, result


async def ask(e, source, key=None, previous=None, question='解释本报告经营变化'):
    return await user_jobs.ask(e.users['regular'], user_jobs.UserQuestion(question=question,
        request_key=key or uuid4(), previous_job_id=previous), parent_job_id=UUID(source['job_id']), sessions=e.sessions)


async def test_same_key_parallel_only_one_private_job_and_no_admin_access(user_env):
    e = user_env; key = uuid4()
    a, b = await asyncio.gather(start(e, key=key), start(e, key=key))
    assert a['job_id'] == b['job_id'] and a['request_key'] == str(key)
    assert not a['full_analysis_complete'] and 'run_id' not in a
    async with e.sessions() as db:
        job = await db.get(FullAnalysisUserJob, UUID(a['job_id']))
        assert await db.scalar(select(func.count()).select_from(FullAnalysisUserJob)) == 1
        run = await db.get(FullAnalysisRun, job.run_id)
        assert run.audience == 'internal' and not run.release_eligible
    with pytest.raises(ReviewError, match='DEVELOPER_REQUIRED'):
        await store.get_run(e.users['regular'], run.id, sessions=e.sessions)


async def test_other_account_cannot_read_cancel_or_ask_private_job(user_env):
    e = user_env; a, _, _ = await parent(e)
    for operation in (
        user_jobs.read(e.users['reviewer'], UUID(a['job_id']), sessions=e.sessions),
        user_jobs.cancel(e.users['reviewer'], UUID(a['job_id']), sessions=e.sessions),
        user_jobs.ask(e.users['reviewer'], user_jobs.UserQuestion(question='解释本报告经营变化', request_key=uuid4()),
                      parent_job_id=UUID(a['job_id']), sessions=e.sessions),
    ):
        with pytest.raises(ReviewError, match='NOT_FOUND'):
            await operation


async def test_cancel_fences_late_checkpoint_and_refresh_keeps_cancelled(user_env):
    e = user_env; a = await start(e)
    run = await store.claim_job('cancel-fixture', sessions=e.sessions)
    cancelled = await user_jobs.cancel(e.users['regular'], UUID(a['job_id']), sessions=e.sessions)
    assert cancelled['status'] == 'cancelled'
    with pytest.raises(ReviewError, match='FENCED'):
        await store.checkpoint(run.id, run.generation, 'result', {'late': True}, sessions=e.sessions)
    assert (await user_jobs.read(e.users['regular'], UUID(a['job_id']), sessions=e.sessions))['status'] == 'cancelled'
    assert (await start(e, key=UUID(a['request_key'])))['job_id'] == a['job_id']


async def test_feature_revocation_stops_worker_but_retains_existing_owner_reads(user_env, monkeypatch):
    e = user_env; a = await start(e)
    monkeypatch.setattr(settings, 'full_analysis_user_enabled', False)
    assert await store.claim_job('revoked', sessions=e.sessions) is None
    value = await user_jobs.read(e.users['regular'], UUID(a['job_id']), sessions=e.sessions)
    assert value['status'] == 'failed'
    assert (await start(e, key=UUID(a['request_key'])))['job_id'] == a['job_id']
    with pytest.raises(ReviewError, match='DISABLED'):
        await start(e)


async def test_incomplete_real_admission_fixture_is_denied_before_job_or_model(user_env, monkeypatch):
    e = user_env
    monkeypatch.setattr(beta_store, 'generation_data_blockers', e.source_gate)
    with pytest.raises(ReviewError, match='SOURCE_NOT_READY'):
        await start(e)
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(FullAnalysisRun)) == 0
        assert await db.scalar(select(func.count()).select_from(FullAnalysisModelCall)) == 0


async def test_phase_remaining_insufficient_never_queues_generation(user_env, monkeypatch):
    e = user_env
    monkeypatch.setattr(settings, 'full_analysis_phase_initial_tokens', 9_526_235)
    with pytest.raises(ReviewError, match='BUDGET_INSUFFICIENT'):
        await start(e)
    async with e.sessions() as db:
        assert await phase_budget.remaining(db) == 473_765
        assert await db.scalar(select(func.count()).select_from(FullAnalysisUserJob)) == 0


async def test_open_enrollment_reads_catalog_but_paused_generation_never_creates_job(user_env, monkeypatch):
    e = user_env
    monkeypatch.setattr(settings, 'full_analysis_user_ids', [])
    monkeypatch.setattr(settings, 'full_analysis_user_open_enrollment', True)
    monkeypatch.setattr(settings, 'full_analysis_paid_execution_enabled', False)
    monkeypatch.setattr(settings, 'full_analysis_phase_initial_tokens', 9_526_235)
    reread = AsyncMock(side_effect=AssertionError('paused metadata listing must not scan PDF pages'))
    monkeypatch.setattr(user_jobs, 'freeze_bundle', reread)
    result = await user_jobs.catalog(e.users['regular'], sessions=e.sessions)
    assert result['enabled'] and result['generation_paused']
    assert result['pause_code'] == 'ANALYSIS_PHASE_BUDGET_INSUFFICIENT'
    assert result['items'] and all(not i['generation_allowed'] for i in result['items'])
    reread.assert_not_awaited()
    with pytest.raises(ReviewError, match='PAID_EXECUTION_DISABLED'):
        await start(e)
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(FullAnalysisUserJob)) == 0
        assert await db.scalar(select(func.count()).select_from(FullAnalysisModelCall)) == 0


async def test_open_enrollment_does_not_grant_administrator_or_inactive_access(user_env, monkeypatch):
    e = user_env
    monkeypatch.setattr(settings, 'full_analysis_user_ids', [])
    monkeypatch.setattr(settings, 'full_analysis_user_open_enrollment', True)
    with pytest.raises(ReviewError, match='DEVELOPER_REQUIRED'):
        async with e.sessions.begin() as db:
            await store.require_developer(db, e.users['regular'])
    from app.models.user import User
    async with e.sessions.begin() as db:
        actor = await db.get(User, e.users['regular'])
        actor.is_active = False
    with pytest.raises(ReviewError, match='UNAVAILABLE'):
        await user_jobs.catalog(e.users['regular'], sessions=e.sessions)


async def test_phase_parallel_cross_user_reservation_is_atomic_and_settles_once(user_env, monkeypatch):
    e = user_env
    monkeypatch.setattr(settings, 'full_analysis_user_run_tokens', 10_000)
    monkeypatch.setattr(settings, 'full_analysis_phase_token_cap', 10_000)
    monkeypatch.setattr(settings, 'full_analysis_phase_initial_tokens', 0)
    await start(e); await start(e, 'reviewer')
    one = await store.claim_job('one', sessions=e.sessions)
    two = await store.claim_job('two', sessions=e.sessions)
    request = {'max_tokens': 256, 'body': 'x'*4000}
    values = await asyncio.gather(*(reserve(r.id, r.generation, 'call', request, sessions=e.sessions)
                                  for r in (one, two)), return_exceptions=True)
    assert sum(isinstance(v, ReviewError) for v in values) == 1
    cid = next(v[0] for v in values if not isinstance(v, Exception))
    await settle(cid, {'payload': {}, 'usage_tokens': 100}, None, sessions=e.sessions)
    async with e.sessions.begin() as db:
        assert await phase_budget.remaining(db) == 9900
        call = await db.get(FullAnalysisModelCall, cid)
        from app.services.full_report.analysis_quota_settlement import reconcile
        assert await reconcile(db, call) is False
        assert len(call.provider_metadata['reservation_buckets']) == 4
        assert await db.scalar(select(func.count()).select_from(FullAnalysisEvent).where(
            FullAnalysisEvent.kind == 'phase_budget_initialized')) == 1


async def test_unknown_outcome_stops_whole_phase_and_never_refunds(user_env):
    e = user_env; await start(e)
    run = await store.claim_job('unknown', sessions=e.sessions)
    cid, _ = await reserve(run.id, run.generation, 'uncertain', {'max_tokens': 256}, sessions=e.sessions)
    await settle(cid, None, None, sessions=e.sessions)
    async with e.sessions() as db:
        quota = await db.get(FullAnalysisQuota, 'phase:isolated-synthetic-phase')
        assert quota.tokens > 0
    with pytest.raises(ReviewError, match='PHASE_PROVIDER_HALTED'):
        await start(e, 'reviewer')
    with pytest.raises(ReviewError, match='PHASE_PROVIDER_HALTED'):
        await reserve(run.id, run.generation, 'different', {'max_tokens': 256, 'new': True}, sessions=e.sessions)


async def test_registered_retry_is_idempotent_but_unknown_failure_cannot_retry(user_env):
    e = user_env; a = await start(e)
    run = await store.claim_job('retry-fixture', sessions=e.sessions)
    await store.finish(run.id, run.generation, 'failed', code='ANALYSIS_PROVIDER_RATE_LIMITED', retryable=True, sessions=e.sessions)
    body = user_jobs.RetryJob(request_key=uuid4(), expected_generation=run.generation)
    value = await user_jobs.retry(e.users['regular'], UUID(a['job_id']), body, sessions=e.sessions)
    assert value['status'] == 'queued'
    assert await user_jobs.retry(e.users['regular'], UUID(a['job_id']), body, sessions=e.sessions) == value
    running = await store.claim_job('retry-fixture', sessions=e.sessions)
    await store.finish(running.id, running.generation, 'failed', code='ANALYSIS_PROVIDER_OUTCOME_UNCERTAIN', sessions=e.sessions)
    with pytest.raises(ReviewError, match='RETRY_NOT_REGISTERED'):
        await user_jobs.retry(e.users['regular'], UUID(a['job_id']), user_jobs.RetryJob(
            request_key=uuid4(), expected_generation=running.generation), sessions=e.sessions)


async def test_private_result_redacts_internal_metadata_and_missing_archive_withholds_body(user_env):
    e = user_env; a, _, _ = await parent(e)
    value = await user_jobs.read(e.users['regular'], UUID(a['job_id']), sessions=e.sessions)
    assert value['result'] is not None and not value['full_analysis_complete']
    assert 'private_metadata' not in value['result'] and 'model_usage' not in value
    assert all('details' not in event for event in value['events'])
    archive = e.root / '.report-evidence' / '901' / f'{e.sha}.pdf'
    archive.unlink()
    unavailable = await user_jobs.read(e.users['regular'], UUID(a['job_id']), sessions=e.sessions)
    assert unavailable['source_status'] == 'unavailable' and unavailable['result'] is None


async def test_question_replays_same_job_and_rejects_cross_security_before_queue(user_env):
    e = user_env; source, _, _ = await parent(e)
    key = uuid4(); a = await ask(e, source, key)
    assert (await ask(e, source, key))['job_id'] == a['job_id']
    with pytest.raises(ReviewError, match='IDEMPOTENCY_CONFLICT'):
        await ask(e, source, key, question='解释另一个主题')
    with pytest.raises(ReviewError, match='REPORT_SECURITY_CONFLICT'):
        await ask(e, source, question='贵州茅台600519.SH的现金流')
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(FullAnalysisUserJob)) == 2


async def test_conversation_requires_same_owner_parent_snapshot_and_validated_previous_answer(user_env):
    e = user_env; source, _, _ = await parent(e)
    first = await ask(e, source)
    run = await store.claim_job('question-fixture', sessions=e.sessions)
    await store.checkpoint(run.id, run.generation, 'result', {'audience': 'internal', 'release_eligible': False, 'full_analysis_complete': False, 'claims': [{'text': '合成测试历史回答', 'fact_ids': []}], 'snapshot_sha256': run.input_bundle['followup']['snapshot_sha256']}, sessions=e.sessions)
    await store.finish(run.id, run.generation, 'draft_ready', sessions=e.sessions)
    second = await ask(e, source, previous=UUID(first['job_id']))
    async with e.sessions() as db:
        job = await db.get(FullAnalysisUserJob, UUID(second['job_id']))
        followup = (await db.get(FullAnalysisRun, job.run_id)).input_bundle['followup']
        assert len(followup['conversation']) == 1
        assert followup['conversation'][0]['question'] == '解释本报告经营变化'
    await user_jobs.cancel(e.users['regular'], UUID(second['job_id']), sessions=e.sessions)
    other, _, _ = await parent(e)
    with pytest.raises(ReviewError, match='CONVERSATION_SCOPE_MISMATCH'):
        await ask(e, other, previous=UUID(first['job_id']))


async def test_new_answer_cannot_inherit_parent_validation(user_env, monkeypatch):
    from app.services.full_report import analysis_engine as engine
    e = user_env; source, _, _ = await parent(e)
    a = await ask(e, source)
    run = await store.claim_job('answer-fixture', sessions=e.sessions)
    span = run.input_bundle['units'][0]['segments'][0]
    fake = {'modules': ['M02'], 'gaps': [], 'claims': [{'kind': 'reported', 'text': '营业收入为888.88元。',
        'reasoning': '这是未经证据支持的合成金额。', 'limitations': '仍需要核验原件。', 'fact_ids': [],
        'citations': [{'ref': span['ref'], 'quote': span['text'][:40]}],
        'depends_on': [run.input_bundle['followup']['snapshot_sha256']]}]}
    generate = AsyncMock(return_value=fake)
    monkeypatch.setattr(engine, 'generate', generate)
    await engine._followup(run, sessions=e.sessions)
    value = await user_jobs.read(e.users['regular'], UUID(a['job_id']), sessions=e.sessions)
    assert value['status'] == 'partial' and value['result']['claims'] == []
    assert '888.88' not in str(value) and generate.await_count == 1


@pytest.mark.parametrize('mutation', ['UPDATE full_analysis_user_jobs SET kind=\'followup\'',
    'DELETE FROM full_analysis_user_jobs', 'TRUNCATE full_analysis_user_jobs'])
async def test_admission_database_guards_are_append_only(user_env, mutation):
    e = user_env; await start(e)
    with pytest.raises(DBAPIError):
        async with e.sessions.begin() as db:
            await db.execute(text(mutation))


async def test_downgrade_refuses_audit_data(user_env):
    e = user_env; await start(e)
    with pytest.raises(DBAPIError, match='USER_JOB_AUDIT_PRESENT'):
        async with e.sessions.kw['bind'].begin() as conn:
            def downgrade(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    e.scripts.get_revision('h2c3d4e5f6g7').module.downgrade()
            await conn.run_sync(downgrade)


async def test_authenticated_http_write_uses_principal_not_client_identity(user_env, monkeypatch):
    from app.routers.full_report_user import router
    e = user_env
    app = FastAPI(); app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: AuthPrincipal(id=e.users['regular'], username='regular', email='regular@test.invalid', is_active=True)
    original = user_jobs.start
    async def private_start(actor, body):
        return await original(actor, body, sessions=e.sessions)
    monkeypatch.setattr(user_jobs, 'start', private_start)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://isolated') as client:
        body = {'build_id': e.build, 'request_key': str(uuid4())}
        good = await client.post('/api/v1/full-reports/jobs', json=body)
        assert good.status_code == 200 and good.headers['cache-control'] == 'no-store'
        bad = await client.post('/api/v1/full-reports/jobs', json={**body, 'owner_id': str(e.users['admin'])})
        assert bad.status_code == 422


@pytest.mark.parametrize('status,halted', [(402, True), (429, False), (503, True)])
async def test_provider_failure_halt_applies_across_accounts(user_env, status, halted):
    from app.llm.deepseek_client import NormalizedProviderError, ProviderErrorRecord
    e = user_env; await start(e)
    run = await store.claim_job('provider-halt', sessions=e.sessions)
    cid, _ = await reserve(run.id, run.generation, 'status', {'max_tokens': 256}, sessions=e.sessions)
    error = NormalizedProviderError(ProviderErrorRecord('http_status', status == 429, status, None, 'PROVIDER_HTTP_ERROR', 'APIStatusError'))
    await settle(cid, None, error, sessions=e.sessions)
    if halted:
        with pytest.raises(ReviewError, match='PHASE_PROVIDER_HALTED'):
            await start(e, 'reviewer')
    else:
        assert (await start(e, 'reviewer'))['status'] == 'queued'


async def test_cumulative_phase_never_resets_at_midnight_and_rejects_changed_anchor(user_env, monkeypatch):
    from datetime import timedelta
    from app.services.full_report import analysis_model
    e = user_env; await start(e)
    run = await store.claim_job('day-boundary', sessions=e.sessions)
    cid, _ = await reserve(run.id, run.generation, 'day-one', {'max_tokens': 256}, sessions=e.sessions)
    await settle(cid, {'payload': {}, 'usage_tokens': 123}, None, sessions=e.sessions)
    next_day = analysis_model.now() + timedelta(days=1)
    monkeypatch.setattr(analysis_model, 'now', lambda: next_day)
    cid, _ = await reserve(run.id, run.generation, 'day-two', {'max_tokens': 256, 'different': True}, sessions=e.sessions)
    await settle(cid, {'payload': {}, 'usage_tokens': 234}, None, sessions=e.sessions)
    async with e.sessions() as db:
        assert await phase_budget.remaining(db) == 10_000_000 - 357
    monkeypatch.setattr(settings, 'full_analysis_phase_initial_tokens', 1)
    with pytest.raises(ReviewError, match='PHASE_POLICY_CHANGED'):
        await start(e, 'reviewer')


async def test_deleted_phase_row_cannot_reinitialize_historical_budget(user_env):
    e = user_env; await start(e)
    run = await store.claim_job('conservation', sessions=e.sessions)
    await reserve(run.id, run.generation, 'hold', {'max_tokens': 256}, sessions=e.sessions)
    async with e.sessions.begin() as db:
        await db.execute(text("DELETE FROM full_analysis_quotas WHERE bucket='phase:isolated-synthetic-phase'"))
    with pytest.raises(ReviewError, match='PHASE_LEDGER_INCOMPLETE'):
        await start(e, 'reviewer')


async def test_processor_changed_private_history_withholds_old_answer(user_env, monkeypatch):
    e = user_env; source, _, _ = await parent(e)
    monkeypatch.setattr(user_jobs, 'PROCESSOR_AT_IMPORT', 'f'*64)
    value = await user_jobs.read(e.users['regular'], UUID(source['job_id']), sessions=e.sessions)
    assert value['requires_regeneration'] and value['result'] is None
    assert not value['retryable']


async def test_published_question_stops_worker_on_withdrawal(user_env, monkeypatch):
    """Publication selection is a stub here; real release gates have their own suite."""
    from types import SimpleNamespace
    e = user_env; _, root, _ = await parent(e)
    publication = uuid4()
    async def released(db, selected):
        assert selected == publication
        return None, await db.get(FullAnalysisRun, root.id), {}
    monkeypatch.setattr(beta_store, 'released', released)
    value = await user_jobs.ask(e.users['regular'], user_jobs.UserQuestion(
        request_key=uuid4(), question='解释本报告经营变化'), publication_id=publication, sessions=e.sessions)
    async def withdrawn(*args): return SimpleNamespace(action='withdraw')
    monkeypatch.setattr(beta_store, '_head', withdrawn)
    assert await store.claim_job('withdrawn-source', sessions=e.sessions) is None
    # Read is still scoped to the original account; the task records actual failure.
    result = await user_jobs.read(e.users['regular'], UUID(value['job_id']), sessions=e.sessions)
    assert result['status'] == 'failed' and result['error_code'] == 'USER_ANALYSIS_SOURCE_WITHDRAWN'
