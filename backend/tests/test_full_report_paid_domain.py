"""Single-host file fencing + real isolated PG; never a real model call."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID,uuid4
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func,select,text

from app.core.config import settings
from app.models.full_report_analysis import FullAnalysisModelCall,FullAnalysisQuota,FullAnalysisRun
from app.services.full_report import analysis_store as store,paid_domain,phase_budget
from app.services.full_report.analysis_model import reserve,settle,generate
from app.services.full_report.analysis_contracts import StartAnalysis
from app.services.full_report.reviews import ReviewError
from tests.test_chat_review_r7 import isolated_pg  # noqa:F401
from tests.test_full_report_reviews import review_env  # noqa:F401
from tests.test_full_report_analysis import analysis_env  # noqa:F401

REAL_LEASE=paid_domain.dispatch_lease


@pytest.fixture
async def domain_env(analysis_env,monkeypatch):
 e=analysis_env
 for name,value in {'full_analysis_paid_execution_enabled':True,'full_analysis_paid_domain_id':'synthetic-one-host',
  'full_analysis_phase_id':'synthetic-phase','full_analysis_phase_initial_tokens':100,
  'full_analysis_phase_token_cap':10000000,'gemini_api_key':'synthetic-not-a-real-key','llm_provider':'gemini'}.items():
  monkeypatch.setattr(settings,name,value)
 e.authority=e.root/'authority.json';monkeypatch.setattr(settings,'full_analysis_paid_authority_file',str(e.authority))
 await paid_domain.initialize(e.authority,e.users['admin'],sessions=e.sessions,audit_sha256='a'*64)
 monkeypatch.setattr(paid_domain,'dispatch_lease',REAL_LEASE)
 value=await store.create_run(e.users['admin'],StartAnalysis(build_id=e.build,request_key=uuid4()),sessions=e.sessions)
 e.run=await store.claim_job('domain-synthetic',sessions=e.sessions)
 return e


async def test_missing_default_dispatch_authority_never_reserves_or_calls_model(domain_env,monkeypatch):
 e=domain_env;monkeypatch.setattr(settings,'full_analysis_paid_execution_enabled',False)
 from app.services.full_report import analysis_model
 client=AsyncMock();monkeypatch.setattr(analysis_model,'get_llm_client',client)
 with pytest.raises(ReviewError,match='PAID_EXECUTION_DISABLED'):
  await generate(e.run,'unit:blocked',[],sessions=e.sessions)
 client.assert_not_called()
 async with e.sessions() as db:assert await db.scalar(select(func.count()).select_from(FullAnalysisModelCall))==0


async def test_same_authority_serializes_workers_and_settles_single_ledger(domain_env):
 e=domain_env
 async with REAL_LEASE(e.run,sessions=e.sessions) as lease:
  with pytest.raises(ReviewError,match='DOMAIN_BUSY'):
   async with REAL_LEASE(e.run,sessions=e.sessions):pass
  cid,_=await reserve(e.run.id,e.run.generation,'one',{'max_tokens':256},sessions=e.sessions)
  await lease.reserved(cid)
  assert paid_domain.read_state(e.authority)['pending']['reservation_id']==str(cid)
  await settle(cid,{'payload':{},'usage_tokens':123},None,sessions=e.sessions)
  await lease.settled(cid)
 state=paid_domain.read_state(e.authority)
 assert state['charged_or_held']==223 and not state['halted'] and state['pending'] is None
 async with REAL_LEASE(e.run,sessions=e.sessions):pass


async def test_process_loss_after_reservation_cannot_start_another_call(domain_env):
 e=domain_env
 with pytest.raises(RuntimeError):
  async with REAL_LEASE(e.run,sessions=e.sessions) as lease:
   cid,_=await reserve(e.run.id,e.run.generation,'crash',{'max_tokens':256},sessions=e.sessions)
   await lease.reserved(cid)
   raise RuntimeError('synthetic process loss')
 with pytest.raises(ReviewError,match='UNCERTAIN_STOP'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass
 async with e.sessions() as db:assert (await db.get(FullAnalysisModelCall,cid)).status=='reserved'


async def test_commit_before_file_intent_stops_on_ledger_difference(domain_env):
 e=domain_env
 await reserve(e.run.id,e.run.generation,'between',{'max_tokens':256},sessions=e.sessions)
 with pytest.raises(ReviewError,match='LEDGER_CHANGED'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass


async def test_confirmed_response_with_unknown_usage_stops_entire_domain(domain_env):
 e=domain_env
 async with REAL_LEASE(e.run,sessions=e.sessions) as lease:
  cid,_=await reserve(e.run.id,e.run.generation,'unknown-usage',{'max_tokens':256},sessions=e.sessions)
  await lease.reserved(cid)
  await settle(cid,{'payload':{},'usage_tokens':None},None,sessions=e.sessions)
  with pytest.raises(ReviewError,match='USAGE_OR_OUTCOME_UNKNOWN'):
   await lease.settled(cid)
 assert paid_domain.read_state(e.authority)['halted']
 async with e.sessions() as db:
  with pytest.raises(ReviewError,match='PHASE_PROVIDER_HALTED'):await phase_budget.remaining(db)


async def test_foreign_database_binding_and_credential_change_rejected(domain_env,monkeypatch):
 e=domain_env
 monkeypatch.setattr(paid_domain,'database_identity',AsyncMock(return_value='f'*64))
 with pytest.raises(ReviewError,match='BINDING_MISMATCH'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass


async def test_changed_credential_requires_new_explicit_authority(domain_env,monkeypatch):
 e=domain_env;monkeypatch.setattr(settings,'gemini_api_key','different-synthetic-key')
 with pytest.raises(ReviewError,match='BINDING_MISMATCH'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass


async def test_authority_is_not_automatically_reinitialized(domain_env):
 e=domain_env
 with pytest.raises(ReviewError,match='ALREADY_EXISTS'):
  await paid_domain.initialize(e.authority,e.users['admin'],sessions=e.sessions,audit_sha256='b'*64)


async def test_state_audit_tail_cannot_be_dropped(domain_env):
 e=domain_env
 Path(str(e.authority)+'.audit').write_bytes(b'')
 with pytest.raises(ReviewError,match='AUDIT_CHAIN_INVALID'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass


async def test_weak_permissions_and_symlink_never_authorize_dispatch(domain_env):
 e=domain_env;e.authority.chmod(0o644)
 with pytest.raises(ReviewError,match='PERMISSIONS_INVALID'):
  async with REAL_LEASE(e.run,sessions=e.sessions):pass
 e.authority.chmod(0o600)
 shadow=e.root/'copied-authority.json';shadow.symlink_to(e.authority)
 from app.core.config import settings
 previous=settings.full_analysis_paid_authority_file
 settings.full_analysis_paid_authority_file=str(shadow)
 try:
  with pytest.raises(ReviewError,match='DOMAIN_UNAVAILABLE'):
   async with REAL_LEASE(e.run,sessions=e.sessions):pass
 finally:settings.full_analysis_paid_authority_file=previous


async def test_real_second_schema_cannot_copy_balance_and_handoff_keeps_history(domain_env,monkeypatch):
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.models.user import User
 e=domain_env;schema='domain_target_'+uuid4().hex
 async with e.sessions.begin() as db:
  source_schema=await db.scalar(text('SELECT current_schema()'))
  await db.execute(text(f'CREATE SCHEMA {schema}'))
  for table in ('app_users','full_analysis_runs','full_analysis_model_calls','full_analysis_quotas','full_analysis_events'):
   await db.execute(text(f'CREATE TABLE {schema}.{table} (LIKE {source_schema}.{table} INCLUDING ALL)'))
  await db.execute(text(f'INSERT INTO {schema}.app_users SELECT * FROM {source_schema}.app_users'))
 engine=create_async_engine(e.sessions.kw['bind'].url,connect_args={'server_settings':{'search_path':schema}})
 target=async_sessionmaker(engine,expire_on_commit=False)
 try:
  with pytest.raises(ReviewError,match='BINDING_MISMATCH'):
   async with REAL_LEASE(e.run,sessions=target):pass
  async with REAL_LEASE(e.run,sessions=e.sessions) as lease:
   cid,_=await reserve(e.run.id,e.run.generation,'handoff',{'max_tokens':256},sessions=e.sessions)
   await lease.reserved(cid);await settle(cid,{'payload':{},'usage_tokens':123},None,sessions=e.sessions);await lease.settled(cid)
  await store.finish(e.run.id,e.run.generation,'failed',code='SYNTHETIC_CLOSED_FOR_HANDOFF',sessions=e.sessions)
  with pytest.raises(ReviewError,match='TARGET_BASELINE_MISMATCH'):
   await paid_domain.handoff(e.authority,e.users['admin'],e.users['admin'],source_sessions=e.sessions,
                            target_sessions=target,audit_sha256='b'*64)
  monkeypatch.setattr(settings,'full_analysis_phase_initial_tokens',223)
  state=await paid_domain.handoff(e.authority,e.users['admin'],e.users['admin'],source_sessions=e.sessions,
                                  target_sessions=target,audit_sha256='b'*64)
  assert state['charged_or_held']==223 and len(state['handoffs'])==1
  frozen=SimpleNamespace(provider=e.run.provider,model=e.run.model,
    input_bundle={'execution_limits':{'phase_policy':phase_budget.policy()}})
  async with REAL_LEASE(frozen,sessions=target):pass
  with pytest.raises(ReviewError,match='BINDING_MISMATCH'):
   async with REAL_LEASE(frozen,sessions=e.sessions):pass
  async with e.sessions() as db:assert (await db.get(FullAnalysisQuota,'phase:synthetic-phase')).tokens==223
  async with target() as db:assert await db.get(FullAnalysisQuota,'phase:synthetic-phase') is None
 finally:
  await engine.dispose()
  async with e.sessions.begin() as db:await db.execute(text(f'DROP SCHEMA {schema} CASCADE'))
