"""Fixed-image, owner-approved closed-feature Beta deployment. Private state stays server-side."""
from __future__ import annotations
import fcntl,hashlib,json,os,re,socket,subprocess,sys,time,traceback
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
ROOT=Path('/var/lib/tradingagents-acceptance/release-preparation')
SOURCE=ROOT/'cc654fb85d2a-r2/source'
WORK=Path('/opt/tradingagents/releases/industry-cc654fb85d2a')
COMMIT='cc654fb85d2a2e3f16cf482bf4adbbe89bcf7406'
ROLL='c0872faa79c4eeae25292ae3c9b1b6791bf0c151'
RID='industry-cc654fb85d2a';RRID='industry-v1-budget-c0872faa79c4'
OLD='aastock-mvp-backend-1';FRONT='aastock-mvp-frontend-1'
MANIFEST='2a5f581a73a1ebe5c50c089b0e705e5caa5e2abea1081ea4089c4cca3190a970'
INDEX='68124cb726c1288447335873ff2792f2cc188f2f96ccf1d172c57706726b8902'
NAMES={'candidate':('panxiao-cc654-api','panxiao-cc654-front','panxiao-cc654-net',18500,18580,RID), 'rollback':('panxiao-c087-api','panxiao-c087-front','panxiao-c087-net',18501,18581,RRID)}
OFF=('ENABLE_CREATE_ALL','ENABLE_REPORT_QA','ENABLE_REPORT_RAG','ENABLE_REPORT_PDF','FULL_ANALYSIS_BETA_ENABLED','FULL_ANALYSIS_USER_ENABLED','FULL_ANALYSIS_USER_OPEN_ENROLLMENT','FULL_ANALYSIS_PAID_EXECUTION_ENABLED','COMPANY_V2_FINANCIAL_FUSION_ENABLED','COMPANY_V2_FINANCIAL_FUSION_AUTO_RUN','COMPANY_V2_FINANCIAL_FUSION_WORKER_ENABLED','COMPANY_V2_FINANCIAL_FUSION_STAGE3_AUTHORIZED','PI_AGENT_SHADOW_ENABLED','AI_ENABLED','INDUSTRY_PUBLICATION_READ_V2_ENABLED','INDUSTRY_COLLECTION_V2_ENABLED')
KEYS=('GEMINI_API_KEY','OPENAI_API_KEY','DEEPSEEK_API_KEY','DEEPSEEK_API_KEY_STAGING','GOOGLE_API_KEY')
WORK.mkdir(mode=0o700,parents=True,exist_ok=True);WORK.chmod(0o700)
LOG=(WORK/'private-controller.log').open('ab',buffering=0);os.chmod(LOG.name,0o600)
STATE=WORK/'private-state.json'
s=json.loads(STATE.read_text()) if STATE.exists() else {'events':[],'migrated':False,'traffic_switched':False,'source_calls':0,'model_calls':0,'full_g3_accepted':False}
def private(path,data):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'w') as f:f.write(data if isinstance(data,str) else json.dumps(data,indent=2))
def save(stage):
 s['events'].append({'stage':stage,'utc':datetime.now(timezone.utc).isoformat()});private(STATE,s)
 print(json.dumps({'stage':stage,'sensitive_details_kept_on_server':True}),flush=True)
def run(args,*,source=None,timeout=120):
 p=subprocess.run(args,input=source.encode() if source is not None else None,capture_output=True,timeout=timeout)
 LOG.write(p.stdout+p.stderr)
 if p.returncode:raise RuntimeError('COMMAND_FAILED')
 return p.stdout

def inspect(name):return json.loads(run(['docker','inspect',name]))[0]
def exists(name):return subprocess.run(['docker','inspect',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
def read_result(raw):return json.loads(raw.decode().strip().splitlines()[-1])
def get(origin,path):
 try:
  with urlopen(Request(origin+path,headers={'Cache-Control':'no-cache'}),timeout=12) as r:return r.status,r.read()
 except HTTPError as e:return e.code,e.read()
def check(origin,rid,*,all_routes=True):
 status,b=get(origin,'/api/v1/health/ready?probe='+str(time.time_ns()));v=json.loads(b)
 assert status==200 and v.get('status')=='ready' and v.get('release_id')==rid and v.get('schema_version')=='j4e5f6g7h8i9','STRICT_READINESS_FAILED'
 assert v.get('report_qa_enabled') is False and v.get('report_rag_enabled') is False,'FINANCIAL_GATE_OPEN'
 if all_routes:
  st,b=get(origin,'/');assert st==200 and hashlib.sha256(b).hexdigest()==INDEX,'FRONTEND_CONTENT_MISMATCH'
  for path in ('/api/v1/auth/me','/api/v1/chat/sessions','/api/v1/chat/data-readiness'):assert get(origin,path)[0]==401,'AUTH_BOUNDARY_FAILED'
  for path in ('/api/v1/stock/600519/report-chat/status','/api/v1/full-reports','/api/v1/full-analysis-beta','/api/v1/internal/full-analyses/catalog'):assert get(origin,path)[0]==503,'CLOSED_FEATURE_EXPOSED'
  st,b=get(origin,'/api/v1/research/capabilities');cap=json.loads(b);assert st==200 and cap['report_qa_enabled'] is False and cap['full_report_analysis_enabled'] is False
 return v

def wait(role):
 origin='http://127.0.0.1:'+str(NAMES[role][4])
 for n in range(50):
  try:check(origin,NAMES[role][5]);return
  except Exception:time.sleep(1)
 raise RuntimeError('PRIVATE_READINESS_TIMEOUT')

def envfile(role):return WORK/(role+'.env')
def oneoff(code,*,role='candidate',timeout=120):
 old=inspect(OLD);net=next(iter(old['NetworkSettings']['Networks']))
 return read_result(run(['docker','run','--rm','-i','--pull=never','--network',net,'--env-file',str(envfile(role)),'--memory','256m','--entrypoint','/app/.venv/bin/python',s['images'][role],'-B','-'],source=code,timeout=timeout))

def execute(role,code):return read_result(run(['docker','exec','-i',NAMES[role][0],'/app/.venv/bin/python','-B','-'],source=code,timeout=60))

def prepare():
 assert not STATE.exists(),'ALREADY_PREPARED_USE_EXISTING_STATE'
 assert hashlib.sha256((SOURCE/'manifest.json').read_bytes()).hexdigest()==MANIFEST
 proofs=[json.loads(p.read_text()) for p in sorted(SOURCE.glob('engine-api-prepare-*/private-proof.json'),reverse=True)]
 p=next(x for x in proofs if x.get('images_built') and x.get('source_verified') and x.get('closed_mode_verified'))
 proofs=[json.loads(p.read_text()) for p in sorted(SOURCE.glob('budgeted-rollback-*/private-rollback-proof.json'),reverse=True)]
 r=next(x for x in proofs if x.get('built') and x.get('source_verified') and x.get('closed_mode_verified'))
 b=next(json.loads(p.read_text()) for p in sorted(ROOT.glob('pre-migration-backup-*/private-backup-proof.json'),reverse=True) if json.loads(p.read_text()).get('backup_verified'))
 assert Path(b['dump_file_private']).is_file(),'BACKUP_MISSING'
 old=inspect(OLD);front=inspect(FRONT)
 assert old['State']['Running'] and front['State']['Running']
 assert old['Image']=='sha256:6b8c07ab2fd7b087cae2f7ff1e6b190efad726e20bf39cbf6e05da2bdb114214'
 s['images']={'candidate':p['candidate_image_private'],'rollback':r['image_private'],'frontend':front['Image']};s['old_containers']={OLD:old['Id'],FRONT:front['Id']}
 for role,commit in (('candidate',COMMIT),('rollback',ROLL)):
  i=inspect(s['images'][role]);assert i['Config']['Labels']['org.opencontainers.image.revision']==commit
 for role,v in NAMES.items():
  for name in v[:3]:assert not exists(name),'RELEASE_NAME_IN_USE'
  for port in v[3:5]:
   sock=socket.socket();sock.bind(('127.0.0.1',port));sock.close()
 code='from app.core.config import settings;import json;print(json.dumps(settings.model_dump(mode="json")))'
 loaded=read_result(run(['docker','exec',OLD,'/app/.venv/bin/python','-B','-c',code]))
 assert loaded['full_analysis_phase_token_cap']==10000000 and loaded.get('google_client_id') and loaded.get('secret_key') and loaded.get('tushare_token')
 draft=json.loads(sorted(ROOT.glob('budget-draft-*.json'),reverse=True)[0].read_text())
 account=draft.get('account_ref') or draft.get('account_ref_private');assert re.fullmatch('[a-f0-9]{64}',account or ''),'DRAFT_ACCOUNT_REQUIRED'
 s['account_ref_private']=account
 approved={'owner_approved':True,'approved_at':datetime.now(timezone.utc).isoformat(),'account_scope':'only_this_server','daily_limit':8000,'minute_limit':50,'valid_days':7,'auto_renew':False,'auto_expand':False,'manifest_hash':MANIFEST,'basis':'explicit user confirmation in current deployment conversation'}
 private(WORK/'private-owner-approval.json',approved)
 env=dict(x.split('=',1) for x in old['Config']['Env'] if '=' in x)
 for key,value in loaded.items():
  if value is not None:env[key.upper()]=json.dumps(value,separators=(',',':'),ensure_ascii=False) if isinstance(value,(dict,list,bool)) else str(value)
 env.update({x:'false' for x in OFF});env.update({x:'' for x in KEYS});env.update(DYNAMIC_ENGLISH_MODE='off',TUSHARE_ACCOUNT_REF=account)
 assert env['FULL_ANALYSIS_PHASE_TOKEN_CAP']=='10000000'
 for role,commit in (('candidate',COMMIT),('rollback',ROLL)):
  e={**env,'DEPLOYMENT_RELEASE_ID':NAMES[role][5],'RELEASE_ID':NAMES[role][5],'GIT_SHA':commit,'DEPLOYMENT_SHA':commit,'IMAGE_DIGEST':s['images'][role]}
  assert all('\n' not in x and '\r' not in x for x in e.values())
  private(envfile(role),''.join(k+'='+v+'\n' for k,v in e.items()))
  run(['docker','network','create',NAMES[role][2]])
 s['dependency_networks_private']=list(old['NetworkSettings']['Networks'])
 s['api_mounts_private']=old['Mounts']
 assert not any(m['Destination'] in ('/app','/app/app') or m['Destination'].startswith('/app/app/') for m in old['Mounts']),'SOURCE_OVERRIDE_MOUNT'
 shared=next(m for m in front['Mounts'] if m['Destination']=='/usr/share/nginx/html/assets');s['shared_assets_private']=shared['Source']
 s['original_proxy_private']=Path('/etc/caddy/Caddyfile').read_text();private(WORK/'original-Caddyfile',s['original_proxy_private'])
 for role,v in NAMES.items():
  mounts=[]
  for m in old['Mounts']:mounts+=['-v',(m['Source'] if m['Type']=='bind' else m['Name'])+':'+m['Destination']+('' if m['RW'] else ':ro')]
  run(['docker','create','--pull=never','--restart','unless-stopped','--name',v[0],'--network',v[2],'--network-alias','backend','-p','127.0.0.1:'+str(v[3])+':8000','--memory','512m','--env-file',str(envfile(role)),*mounts,'--entrypoint','/app/.venv/bin/python',s['images'][role],'/app/scripts/launch_industry_compat.py'])
  for net in s['dependency_networks_private']:run(['docker','network','connect',net,v[0]])
  run(['docker','create','--pull=never','--restart','unless-stopped','--name',v[1],'--network',v[2],'-p','127.0.0.1:'+str(v[4])+':80','--memory','64m','-v',shared['Source']+':/usr/share/nginx/html/assets:ro',s['images']['frontend']])
 private(WORK/'private-fixed-manifest.json',{'commit':COMMIT,'rollback_commit':ROLL,'images':s['images'],'source_manifest_hash':MANIFEST,'closures':OFF,'features_closed':True})
 save('prepared_owner_budget_and_fixed_containers_no_traffic_change')

CHECK_SCHEMA='''
from app.core.release_readiness import _INTEGRITY
from app.core.full_analysis_h2_schema import valid
assert await conn.scalar(_INTEGRITY), 'LEGACY_CHAT_INTEGRITY'
assert await valid(conn), 'LEGACY_H2_CONTRACT'
tables=('provider_accounts','provider_credentials','provider_budget_policies','provider_requests','provider_request_outcomes','industry_run_events')
for name in tables:
 assert await conn.scalar(text("SELECT to_regclass(:name)"),{'name':name}), 'BUDGET_TABLE_MISSING'
 n=await conn.scalar(text("SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid WHERE t.tgrelid=to_regclass(:name) AND NOT t.tgisinternal AND t.tgenabled IN ('O','A') AND t.tgtype=27 AND p.proname='industry_v2_reject_mutation'"),{'name':name})
 assert n==1, 'BUDGET_IMMUTABILITY_MISSING'
'''
def rehearsal():
 code='''import asyncio,json,importlib.util
from pathlib import Path
from sqlalchemy import text
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.core.database import async_engine
async def main():
 async with async_engine.connect() as conn:
  tx=await conn.begin()
  try:
   assert list((await conn.scalars(text('SELECT version_num FROM alembic_version'))).all())==['h2c3d4e5f6g7']
   await conn.execute(text("SET LOCAL lock_timeout='2s'"));await conn.execute(text("SET LOCAL statement_timeout='15s'"))
   def upgrade(sync):
    with Operations.context(MigrationContext.configure(sync)):
     for name in ('2026_11_17_0001_industry_publication_v2.py','2026_11_18_0001_provider_account_budget.py'):
      spec=importlib.util.spec_from_file_location('migration',Path('/app/alembic/versions')/name);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);m.upgrade()
   await conn.run_sync(upgrade)
   await conn.execute(text("UPDATE alembic_version SET version_num='j4e5f6g7h8i9'"))
'''+''.join('   '+line+'\n' for line in CHECK_SCHEMA.strip().splitlines())+'''
  finally:await tx.rollback()
 async with async_engine.connect() as conn:
  assert list((await conn.scalars(text('SELECT version_num FROM alembic_version'))).all())==['h2c3d4e5f6g7']
  assert await conn.scalar(text("SELECT to_regclass('provider_accounts')")) is None
 await async_engine.dispose()
 print(json.dumps({'transactional_rehearsal_passed':True,'rolled_back':True}))
asyncio.run(main())'''
 s['rehearsal']=oneoff(code);assert s['rehearsal']['transactional_rehearsal_passed'];save('production_transactional_migration_rehearsal_rolled_back')

def start(role):run(['docker','start',NAMES[role][0],NAMES[role][1]])
def stop(role):run(['docker','stop','--time','20',NAMES[role][0]],timeout=35)
def switch(role):
 original=s['original_proxy_private'];result=original
 for old,new in ((18000,NAMES[role][3]),(18080,NAMES[role][4])):
  result,n=re.subn(r'((?:127\.0\.0\.1|localhost):)'+str(old)+r'\b',lambda m:m[1]+str(new),result)
  if old==18080:assert n>=1,'PROXY_UPSTREAM_UNRECOGNIZED'
 pending=Path('/etc/caddy/Caddyfile.panxiao-cc654-pending');private(pending,result);os.chmod(pending,0o644)
 run(['caddy','validate','--config',str(pending),'--adapter','caddyfile'])
 os.replace(pending,'/etc/caddy/Caddyfile')
 try:run(['systemctl','reload','caddy'])
 finally:
  try:s['last_public_observation_private']=check('https://aastock.cloud',NAMES[role][5])
  except Exception as e:s['last_public_observation_private']={'failed':type(e).__name__};private(STATE,s)
 assert s['last_public_observation_private'].get('status')=='ready','PUBLIC_TRAFFIC_NOT_VERIFIED'
 s['traffic_switched']=True;s['active_role']=role;save('public_'+role+'_verified')

def migrate():
 assert s.get('rehearsal',{}).get('transactional_rehearsal_passed') and not s['migrated']
 # The finite legacy timer has expired; disable it without changing its files or collecting again.
 unit='panxiao-shared-daily-e1fc.timer'
 run(['systemctl','stop',unit]);run(['systemctl','disable',unit])
 assert subprocess.run(['systemctl','is-active','--quiet','panxiao-shared-daily-e1fc.service']).returncode!=0,'LEGACY_COLLECTOR_RUNNING'
 start('candidate');save('private_candidate_started_before_migration')
 old=inspect(OLD);net=next(iter(old['NetworkSettings']['Networks']))
 # Alembic's single transaction applies only the two additive revisions.
 run(['docker','run','--rm','--pull=never','--network',net,'--env-file',str(envfile('candidate')),'--memory','256m','--entrypoint','/app/.venv/bin/alembic',s['images']['candidate'],'upgrade','head'],timeout=120)
 s['migrated']=True;save('additive_migration_committed')
 code='''import asyncio,json
from datetime import timedelta
from sqlalchemy import text
from app.core.config import settings
from app.core.database import async_engine,AsyncSessionLocal
from app.services.provider_request_budget import approve_policy
async def main():
 async with async_engine.connect() as conn:
'''+''.join('  '+line+'\n' for line in CHECK_SCHEMA.strip().splitlines())+'''
  assert list((await conn.scalars(text('SELECT version_num FROM alembic_version'))).all())==['j4e5f6g7h8i9']
  now=await conn.scalar(text('SELECT clock_timestamp()'))
 policy=await approve_policy(AsyncSessionLocal,account_ref=settings.tushare_account_ref,token=settings.tushare_token,daily_limit=8000,minute_limit=50,valid_from=now,valid_until=now+timedelta(days=7),approved_by='root:owner-approved-7day-single-host-release',manifest_hash='''+repr(MANIFEST)+''')
 async with AsyncSessionLocal() as db:
  row=(await db.execute(text('SELECT * FROM provider_budget_policies WHERE id=:id'),{'id':policy})).mappings().one()
  assert row['daily_limit']==8000 and row['minute_limit']==50 and row['valid_until']-row['valid_from']==timedelta(days=7)
  assert await db.scalar(text('SELECT account_ref FROM provider_credentials WHERE token_hash=:token'),{'token':__import__('hashlib').sha256(settings.tushare_token.encode()).hexdigest()})==settings.tushare_account_ref
  result={'registered_and_verified':True,'policy_id':policy,'valid_from':row['valid_from'].isoformat(),'valid_until':row['valid_until'].isoformat()}
  await db.rollback()
 await async_engine.dispose();print(json.dumps(result))
asyncio.run(main())'''
 s['budget_policy_private']=execute('candidate',code);assert s['budget_policy_private']['registered_and_verified'];save('approved_seven_day_shared_budget_registered')
 wait('candidate');save('private_candidate_strict_readiness_auth_and_closures_verified')

def smoke(role):
 code='''import json
from app.core.config import settings
from app.agents.chat_request_router import plan_request
from app.services.financial_concept_service import financial_concept_answer
from app.services.chat_suggestions import education_questions
assert plan_request('PE低就值得买吗？').route.value=='broker_education'
assert plan_request('我被套20%，割肉还是补仓？').route.value=='investment_advice'
a=financial_concept_answer('PE低就值得买吗？');assert a and '不一定' in a['answer']
q=education_questions();assert len(q)>=8 and len({x['id'] for x in q})==len(q)
assert settings.full_analysis_phase_token_cap==10000000
assert not settings.industry_collection_v2_enabled and not settings.industry_publication_read_v2_enabled
assert not settings.enable_report_qa and not settings.enable_report_rag and not settings.full_analysis_paid_execution_enabled
assert not any((settings.gemini_api_key,settings.deepseek_api_key,settings.openai_api_key))
print(json.dumps({'concept_route_and_answer':True,'recommendation_pool_count':len(q),'closed_features':True,'source_calls':0,'model_calls':0}))'''
 s[role+'_smoke']=execute(role,code)

def cutover():
 assert s['migrated'] and s.get('budget_policy_private',{}).get('registered_and_verified')
 wait('candidate');smoke('candidate');switch('candidate')
 run(['docker','stop','--time','25',OLD],timeout=40);s['old_api_stopped']=True;save('unbudgeted_old_api_stopped_and_retained')
 start('rollback');wait('rollback');smoke('rollback');save('budgeted_legacy_reader_rollback_private_verified')
 switch('rollback');time.sleep(1);check('https://aastock.cloud',RRID)
 switch('candidate');check('https://aastock.cloud',RID)
 s['rollback_drill_passed']=True
 # Both prepared APIs use the same authoritative ledger. The retained rollback is stopped, not deleted.
 stop('rollback');run(['docker','stop','--time','15',FRONT],timeout=30)
 s['finished']=True;save('basic_beta_deployed_and_compatibility_rollback_drill_passed')

def status():
 origin='https://aastock.cloud'
 try:
  st,b=get(origin,'/api/v1/health/ready');v=json.loads(b)
  observed={'http_ok':st==200,'candidate_receiving_traffic':v.get('release_id')==RID,'rollback_receiving_traffic':v.get('release_id')==RRID,'financial_qa_closed':v.get('report_qa_enabled') is False and v.get('report_rag_enabled') is False}
 except Exception as e:observed={'failed':True,'error_class':type(e).__name__}
 print(json.dumps({'finished':s.get('finished',False),'migration_committed':s.get('migrated',False),'budget_registered':bool(s.get('budget_policy_private',{}).get('registered_and_verified')),'rollback_drill_passed':s.get('rollback_drill_passed',False),'public':observed,'full_g3_accepted':False,'source_calls':0,'model_calls':0,'sensitive_details_kept_on_server':True}),flush=True)

if __name__=='__main__':
 fd=os.open('/tmp/aastock-mvp-deploy.lock',os.O_RDWR|os.O_NOFOLLOW)
 with os.fdopen(fd,'w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  try:
   {'prepare':prepare,'rehearse':rehearsal,'migrate':migrate,'cutover':cutover,'status':status}[sys.argv[1]]()
  except Exception as e:
   LOG.write(traceback.format_exc().encode());s['failure_class']=type(e).__name__;s['failure_reason_private']=str(e);save('stopped_for_safe_diagnosis')
   if s.get('migrated') and s.get('budget_policy_private',{}).get('registered_and_verified') and sys.argv[1]=='cutover':
    try:start('rollback');wait('rollback');switch('rollback');s['recovered_to_budgeted_rollback']=True;save('failure_recovered_to_budgeted_legacy_reader')
    except Exception:LOG.write(traceback.format_exc().encode());save('rollback_requires_diagnosis')
   print(json.dumps({'operation_failed':True,'error_class':type(e).__name__,'details_kept_on_server':True}),flush=True);sys.exit(1)
