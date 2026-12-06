"""Test-only stable application process; synthetic owner, no auth/model claims."""
from __future__ import annotations
import asyncio,json,os,sys
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.core import release_readiness
from app.services import chat_service,chat_evidence
from app.services.chat_turn_service import ChatTurnService
from app.services.full_report import analysis_model,analysis_store
from app.services.full_report.reviews import ReviewError

async def main():
 data=json.load(sys.stdin)
 engine=create_async_engine(os.environ['DATABASE_URL'],connect_args={'server_settings':{'search_path':data['schema']}})
 sessions=async_sessionmaker(engine,expire_on_commit=False);release_readiness.async_engine=engine
 try:
  assert release_readiness.image_head()=='g1b2c3d4e5f6'
  release_readiness.settings.enable_create_all=False
  release_readiness.settings.enable_report_chat_rate_limit=False
  release_readiness.settings.google_client_id=None
  release_readiness.settings.email_login_enabled=False
  release_readiness.settings.analysis_run_registry='local'
  if data.get('schema_only'):
   release_readiness.settings.enable_create_all=False
   release_readiness.settings.enable_report_chat_rate_limit=False
   release_readiness.settings.google_client_id=None
   release_readiness.settings.email_login_enabled=False
   release_readiness.settings.analysis_run_registry='local'
   observed,error=await release_readiness.readiness()
   assert error==data.get('expected_error'),(observed,error)
   if error is None:assert observed==data['expected_schema']
   print(json.dumps({'observed_schema':observed,'error':error,'provider_calls':0}))
   return
  assert await release_readiness.schema_error('h2c3d4e5f6g7') is None
  assert await release_readiness.readiness()==('h2c3d4e5f6g7',None)
  actor,sid,mid,tid=map(UUID,[data['actor'],data['session_id'],data['message_id'],data['client_turn_id']])
  async with sessions() as db:
   _,messages=await chat_service.get_session_with_messages(db,sid,actor)
   replay=await chat_evidence.replay_evidence(db,sid,mid,actor)
  turn=await ChatTurnService(sessions).read(sid,actor,tid)
  assert any(m.role=='assistant' and m.content==data['body'] for m in messages) and turn.result.answer==data['body']
  assert replay['answer_sha256']==data['answer_sha256'] and replay['payload_sha256']==data['payload_sha256']
  assert await analysis_store.claim_job('must-not-claim',sessions=sessions) is None
  try:
   await analysis_model.generate(None,'blocked',[],sessions=sessions)
   raise AssertionError('stable generation was enabled')
  except ReviewError as error:assert error.code=='ANALYSIS_STABLE_H2_GENERATION_DISABLED'
  print(json.dumps({'schema':'h2c3d4e5f6g7','legacy_history':True,'legacy_turn':True,'legacy_evidence':True,
                    'generation_disabled':True,'provider_calls':0,'target_google_login':False}))
 finally:await engine.dispose()

if __name__=='__main__':asyncio.run(main())
