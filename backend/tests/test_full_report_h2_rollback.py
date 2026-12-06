"""App-code rollback/forward against real h2 data, not a proxy/Google acceptance."""
from __future__ import annotations
import asyncio,json,os
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import UUID,uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select,text
from app.models.chat import ChatSession,ChatMessage,ChatEvidenceSnapshot,ChatTurn
from app.models.full_report_user_job import FullAnalysisUserJob
from app.services import chat_evidence
from app.services.full_report import user_jobs
from app.core.full_analysis_h2_schema import valid
from tests.test_full_report_user_jobs import user_env,start  # noqa:F401
from tests.test_full_report_analysis import analysis_env  # noqa:F401
from tests.test_full_report_reviews import review_env  # noqa:F401
from tests.test_chat_review_r7 import isolated_pg  # noqa:F401


async def install_other_tables(e):
 async with e.sessions.kw['bind'].begin() as conn:
  def install(sync):
   with Operations.context(MigrationContext.configure(sync)):
    for version in ('x2y3z4a5b6c7','y3z4a5b6c7d8','f0a1b2c3d4e5','g1b2c3d4e5f6'):
     e.scripts.get_revision(version).module.upgrade()
  await conn.run_sync(install)
  await conn.execute(text('CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)'))
  await conn.execute(text("INSERT INTO alembic_version VALUES ('h2c3d4e5f6g7')"))


async def test_stable_h2_app_reads_legacy_history_and_retains_new_user_job(user_env,tmp_path):
 e=user_env;stable=Path(os.environ.get('FULL_REPORT_H2_STABLE_SOURCE','/private/tmp/panxiao-252-h2-stable-dual'))
 if not stable.is_dir():pytest.skip('explicit prepared stable h2 source required')
 await install_other_tables(e)
 job=await start(e)
 sid,mid,tid,uid=uuid4(),uuid4(),uuid4(),uuid4();body='仅用于隔离兼容性测试的合成正文。'
 payload={'version':1,'kind':'synthetic_compatibility_fixture','facts':[]}
 answer_sha=chat_evidence.answer_digest(body);payload_sha=chat_evidence.evidence_digest(payload)
 async with e.sessions.begin() as db:
  schema=await db.scalar(text('SELECT current_schema()'))
  db.add(ChatSession(id=sid,user_id=e.users['regular'],title='合成兼容测试',status='active'))
  await db.flush()
  db.add(ChatMessage(id=uid,session_id=sid,user_id=e.users['regular'],role='user',content='合成提问',message_type='text'))
  db.add(ChatMessage(id=mid,session_id=sid,user_id=e.users['regular'],role='assistant',content=body,
       message_type='text',msg_metadata={'evidence_available':True}))
  await db.flush()
  db.add(ChatEvidenceSnapshot(message_id=mid,payload=payload,payload_sha256=payload_sha,answer_sha256=answer_sha))
  db.add(ChatTurn(id=uuid4(),user_id=e.users['regular'],session_id=sid,client_turn_id=tid,request_sha256='a'*64,
       status='completed',version=1,deadline_at=datetime.now(timezone.utc)+timedelta(days=1),user_message_id=uid,assistant_message_id=mid))
  assert await valid(await db.connection())
 env={**os.environ,'PYTHONPATH':str(stable/'backend'),'DATABASE_URL':str(e.sessions.kw['bind'].url),
      'SECRET_KEY':'synthetic-h2-rollback-proof-only','GEMINI_API_KEY':'','OPENAI_API_KEY':'','DEEPSEEK_API_KEY':'',
      'TUSHARE_TOKEN':'','ENABLE_CREATE_ALL':'false','ENABLE_REPORT_RAG':'false','ENABLE_REPORT_PDF':'false'}
 data={'schema':schema,'actor':str(e.users['regular']),'session_id':str(sid),'message_id':str(mid),
       'client_turn_id':str(tid),'body':body,'answer_sha256':answer_sha,'payload_sha256':payload_sha}
 process=await asyncio.create_subprocess_exec(str(Path(__file__).parents[1]/'.venv/bin/python'),
     str(Path(__file__).with_name('h2_stable_probe.py')),cwd=str(stable),env=env,
     stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
 out,err=await asyncio.wait_for(process.communicate(json.dumps(data).encode()),30)
 assert process.returncode==0,err.decode()[-2000:]
 receipt=json.loads(out.decode().splitlines()[-1]);assert receipt['legacy_evidence'] and receipt['generation_disabled']
 # Forward to the new application's owner-scoped service: no re-registration.
 restored=await user_jobs.read(e.users['regular'],UUID(job['job_id']),sessions=e.sessions)
 assert restored['job_id']==job['job_id'] and restored['request_key']==job['request_key'] and restored['status']=='queued'
 async with e.sessions() as db:
  snapshot=await db.get(ChatEvidenceSnapshot,mid);assert snapshot.payload_sha256==payload_sha
  assert await db.get(FullAnalysisUserJob,UUID(job['job_id'])) is not None


@pytest.mark.parametrize('fault',["ALTER TABLE full_analysis_user_jobs DISABLE TRIGGER immutable_full_analysis",
 "ALTER TABLE full_analysis_user_jobs DROP CONSTRAINT full_analysis_user_jobs_run_id_key",
 "ALTER TABLE full_analysis_user_jobs ADD COLUMN unexpected text"])
async def test_known_h2_contract_never_accepts_weakened_structure(user_env,fault):
 e=user_env
 async with e.sessions.begin() as db:
  assert await valid(await db.connection())
  await db.execute(text(fault))
  assert not await valid(await db.connection())


@pytest.mark.parametrize('observed,expected_error',[('g1b2c3d4e5f6',None),('unknown_future_head','SCHEMA_VERSION_MISMATCH')])
async def test_stable_known_g1_bootstrap_and_unknown_version_rejection(analysis_env,observed,expected_error):
 e=analysis_env;stable=Path(os.environ.get('FULL_REPORT_H2_STABLE_SOURCE','/private/tmp/panxiao-252-h2-stable-dual'))
 if not stable.is_dir():pytest.skip('prepared dual-head stable source required')
 await install_other_tables(e)
 async with e.sessions.begin() as db:
  await db.execute(text('UPDATE alembic_version SET version_num=:head'),{'head':observed})
  schema=await db.scalar(text('SELECT current_schema()'))
 env={**os.environ,'PYTHONPATH':str(stable/'backend'),'DATABASE_URL':str(e.sessions.kw['bind'].url),
      'SECRET_KEY':'synthetic-h2-rollback-proof-only','GEMINI_API_KEY':'','OPENAI_API_KEY':'','DEEPSEEK_API_KEY':'',
      'TUSHARE_TOKEN':'','ENABLE_CREATE_ALL':'false','ENABLE_REPORT_RAG':'false','ENABLE_REPORT_PDF':'false'}
 process=await asyncio.create_subprocess_exec(str(Path(__file__).parents[1]/'.venv/bin/python'),
    str(Path(__file__).with_name('h2_stable_probe.py')),cwd=str(stable),env=env,
    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
 out,err=await asyncio.wait_for(process.communicate(json.dumps({'schema':schema,'schema_only':True,
                          'expected_schema':observed,'expected_error':expected_error}).encode()),30)
 assert process.returncode==0,err.decode()[-2000:]
 assert json.loads(out.decode().splitlines()[-1])['provider_calls']==0
