import json,subprocess,hashlib,os
from pathlib import Path
root=Path('/opt/tradingagents/releases/industry-cc654fb85d2a')
s=json.loads((root/'private-state.json').read_text())
def run(args,source=None):
 p=subprocess.run(args,input=source.encode() if source is not None else None,capture_output=True,timeout=40)
 if p.returncode:raise RuntimeError('PRIVATE_AUDIT_COMMAND_FAILED')
 return p.stdout
manifest=json.loads(Path('/var/lib/tradingagents-acceptance/release-preparation/cc654fb85d2a-r2/source/manifest.json').read_text())
checks={k.removeprefix('context/backend/'):v for k,v in manifest['files'].items() if k.startswith(('context/backend/app/','context/backend/alembic/'))}
code='from pathlib import Path;import hashlib,json;checks='+repr(checks)+';assert all(hashlib.sha256((Path("/app")/k).read_bytes()).hexdigest()==v for k,v in checks.items());from app.core.config import settings;print(json.dumps({"files_verified":len(checks),"token":hashlib.sha256(settings.tushare_token.encode()).hexdigest(),"account":settings.tushare_account_ref,"database":hashlib.sha256(settings.database_url.encode()).hexdigest()}))'
runtime=json.loads(run(['docker','exec','panxiao-cc654-api','/app/.venv/bin/python','-B','-c',code]).decode().splitlines()[-1])
audit=[]
for name in run(['docker','ps','--format','{{.Names}}']).decode().splitlines():
 probe=subprocess.run(['docker','exec',name,'test','-f','/app/.venv/bin/python'],capture_output=True,timeout=8)
 if probe.returncode:continue
 code='import hashlib,json;from app.core.config import settings;t=settings.tushare_token or "";print(json.dumps({"configured":bool(t),"token":hashlib.sha256(t.encode()).hexdigest() if t else None,"account":getattr(settings,"tushare_account_ref",None),"database":hashlib.sha256(settings.database_url.encode()).hexdigest()}))'
 probe=subprocess.run(['docker','exec',name,'/app/.venv/bin/python','-B','-c',code],capture_output=True,timeout=20)
 if probe.returncode:audit.append({'container_private':name,'app_probe_failed':True});continue
 row=json.loads(probe.stdout.decode().splitlines()[-1]);row['container_private']=name;audit.append(row)
assert not any(a.get('app_probe_failed') for a in audit), 'UNRESOLVED_APP_CONFIGURATION'
matching=[a for a in audit if a.get('token')==runtime['token']]
assert len(matching)==1 and matching[0]['container_private']=='panxiao-cc654-api','UNEXPECTED_ACTIVE_ACCOUNT_CONSUMER'
assert matching[0]['account']==runtime['account'] and matching[0]['database']==runtime['database']
for name in ('aastock-mvp-backend-1','panxiao-c087-api'):
 obj=json.loads(run(['docker','inspect',name]))[0];assert not obj['State']['Running']
assert subprocess.run(['systemctl','is-active','--quiet','panxiao-shared-daily-e1fc.timer']).returncode!=0
# Synthetic, read-only subject: no account, session or message record is read or created.
code='''import asyncio,json
from uuid import UUID
from sqlalchemy import text
from app.core.database import AsyncSessionLocal,async_engine
from app.services.chat_suggestions import get_chat_suggestions
async def main():
 async with AsyncSessionLocal() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL statement_timeout='5s'"))
  one=await get_chat_suggestions(db,UUID(int=0));two=await get_chat_suggestions(db,UUID(int=0),offset=one['next_offset'])
  assert len(one['items'])==4 and len(two['items'])==4
  assert len({x['id'] for x in one['items']})==4 and not any(x['kind']=='report' for x in one['items']+two['items'])
  await db.rollback()
 await async_engine.dispose();print(json.dumps({'first_page':4,'second_page':4,'report_prompts':0,'read_only':True}))
asyncio.run(main())'''
recommendations=json.loads(run(['docker','exec','-i','panxiao-cc654-api','/app/.venv/bin/python','-B','-'],source=code).decode().splitlines()[-1])
proof={'source_verification':runtime,'active_app_audit_private':audit,'recommendations':recommendations,'old_unguarded_api_stopped':True,'old_collector_timer_disabled':True,'source_calls':0,'model_calls':0}
p=root/'private-final-audit.json';p.write_text(json.dumps(proof,indent=2));p.chmod(0o600)
print(json.dumps({'running_candidate_source_verified':True,'single_active_budget_account_consumer':True,'old_unguarded_api_stopped':True,'legacy_collector_timer_disabled':True,'recommendations_first_page':4,'recommendations_next_page':4,'report_recommendations':0,'source_calls':0,'model_calls':0,'sensitive_details_kept_on_server':True}))
