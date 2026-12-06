"""Fixed scoped Gemini stock restore; no database changes or automatic provider calls."""
from __future__ import annotations
import fcntl,hashlib,io,json,os,re,shutil,socket,subprocess,sys,tarfile,time,traceback
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
PACKAGE=Path(__file__).resolve().parent
MANIFEST=json.loads((PACKAGE/'manifest.json').read_text())
COMMIT='e84f51be90b3de913a9d6b2af549f772c7e99866';RID='stock-gemini-e84f51be90b3'
assert MANIFEST['commit']==COMMIT and MANIFEST['schema_change'] is False
WORK=Path('/opt/tradingagents/releases')/RID;WORK.mkdir(mode=0o700,parents=True,exist_ok=True);WORK.chmod(0o700)
PREVIOUS=Path('/opt/tradingagents/releases/email-public-55ad5706636a')
API='panxiao-stock-e84f51be90b3-api';FRONT='panxiao-stock-e84f51be90b3-front';NET='panxiao-stock-e84f51be90b3-net'
OLDAPI='panxiao-email-55ad5706636a-api';OLDFRONT='panxiao-email-55ad5706636a-front'
STATE=WORK/'private-state.json';state=json.loads(STATE.read_text()) if STATE.exists() else {'events':[],'source_calls':0,'model_calls':0,'schema_changes':0,'budget_renewed':False}
LOG=(WORK/'private.log').open('ab',buffering=0);os.chmod(LOG.name,0o600)
def private(path,value):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'w') as f:f.write(value if isinstance(value,str) else json.dumps(value,indent=2))
def save(stage):
 state['events'].append({'stage':stage,'utc':datetime.now(timezone.utc).isoformat()});private(STATE,state)
 print(json.dumps({'stage':stage,'private_details_kept_on_server':True}),flush=True)
def run(args,*,source=None,timeout=120,env=None):
 try:p=subprocess.run(args,input=source,capture_output=True,timeout=timeout,env=env)
 except subprocess.TimeoutExpired as e:
  LOG.write((e.stdout or b'')+(e.stderr or b''));raise
 LOG.write(p.stdout+p.stderr)
 if p.returncode:raise RuntimeError('DEPLOYMENT_COMMAND_FAILED')
 return p.stdout

def inspect(name):return json.loads(run(['docker','inspect',name]))[0]
def get(origin,path,method='GET',body=None):
 try:
  with urlopen(Request(origin+path,data=body,method=method,headers={'Cache-Control':'no-cache','Content-Type':'application/json'}),timeout=12) as r:return r.status,r.read()
 except HTTPError as e:return e.code,e.read()
def check(origin,*,new=True):
 st,b=get(origin,'/api/v1/health/ready?probe='+str(time.time_ns()));r=json.loads(b)
 assert st==200 and r['status']=='ready' and r['release_id']==(RID if new else 'email-public-55ad5706636a')
 assert r['report_qa_enabled'] is False and r['report_rag_enabled'] is False and r['schema_version']=='j4e5f6g7h8i9'
 st,b=get(origin,'/');assert st==200 and hashlib.sha256(b).hexdigest()==(MANIFEST['index_sha256'] if new else state['previous_index_private'])
 st,b=get(origin,'/api/v1/research/capabilities');caps=json.loads(b)
 assert st==200 and caps['report_qa_enabled'] is False and caps['full_report_analysis_enabled'] is False
 st,b=get(origin,'/api/v1/auth/email/config');email_config=json.loads(b)
 assert st==200 and email_config['enabled'] is True
 if new:
  assert email_config['admission_mode']=='self_service'
  for payload in (b'{"email":"not-an-email"}',b'{"email":"probe@example.com","is_admin":true}'):
   assert get(origin,'/api/v1/auth/email/challenge','POST',payload)[0]==422
 if new:
  assert caps['analysis_generation']['enabled'] is True and caps['analysis_generation']['retryable'] is True
  for route in ('runs','comprehensive-v2','technical','market','fundamental','comprehensive','peer-comparison','news'):
   assert get(origin,'/api/v1/analysis/'+route,'POST',b'{}')[0]==401
 for path in ('/api/v1/auth/me','/api/v1/chat/sessions','/api/v1/chat/data-readiness'):assert get(origin,path)[0]==401
 for path in ('/api/v1/full-reports','/api/v1/stock/600519/report-chat/status'):assert get(origin,path)[0]==503
 return {'ready':True,'correct_release':True,'closed_features':True,'scoped_stock_generation':new}

def wait():
 for _ in range(45):
  try:check('http://127.0.0.1:19180');return
  except Exception:time.sleep(1)
 raise RuntimeError('PRIVATE_READINESS_TIMEOUT')
def build(image,files,dockerfile):
 archive=io.BytesIO()
 with tarfile.open(fileobj=archive,mode='w') as tar:
  for name,data in {**files,'Dockerfile':dockerfile.encode()}.items():
   info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o644;tar.addfile(info,io.BytesIO(data))
 assert shutil.disk_usage('/var/lib/docker').free>int(1.5*1024**3),'DISK_RESERVE_NOT_MET'
 run(['docker','build','--network','none','--pull=false','--tag',image,'-'],source=archive.getvalue(),timeout=600,env={**os.environ,'DOCKER_BUILDKIT':'0'})
 obj=inspect(image);assert obj['Config']['Labels']['org.opencontainers.image.revision']==COMMIT;return obj['Id']

def prepare():
 if STATE.exists():
  assert state.get('failure_class')=='TimeoutExpired' and not state.get('backend_image_private') and len(state['events'])==1,'NOT_SAFE_TO_RESTART_PREPARE'
  STATE.rename(WORK/'private-first-timeout-state.json');state.clear();state.update(events=[],source_calls=0,model_calls=0,schema_changes=0,budget_renewed=False)
 for name,checksum in MANIFEST['files'].items():
  p=PACKAGE/name;assert p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==checksum
 old=inspect(OLDAPI);front=inspect(OLDFRONT)
 assert old['State']['Running'] and front['State']['Running']
 assert old['Config']['Labels']['org.opencontainers.image.revision']==MANIFEST['baseline_commit']
 state['previous_index_private']=hashlib.sha256(get('https://aastock.cloud','/')[1]).hexdigest()
 check('https://aastock.cloud',new=False)
 assert Path('/etc/caddy/Caddyfile').read_text().count('19080')>=1
 for port in (19100,19180):
  sock=socket.socket();sock.bind(('127.0.0.1',port));sock.close()
 backend={name:(PACKAGE/name).read_bytes() for name in MANIFEST['files'] if name.startswith('backend/')}
 dockerfile='FROM '+old['Image']+'\nLABEL org.opencontainers.image.revision="'+COMMIT+'"\n'
 dockerfile+='COPY backend/ /app/\n'
 state['backend_image_private']=build('panxiao-stock-gemini:'+COMMIT[:12],backend,dockerfile)
 save('fixed_api_image_built')
 frontend={name:(PACKAGE/name).read_bytes() for name in MANIFEST['files'] if name.startswith('dist/')}
 state['frontend_image_private']=build('panxiao-stock-ui:'+COMMIT[:12],frontend,'FROM '+front['Image']+'\nLABEL org.opencontainers.image.revision="'+COMMIT+'"\nCOPY dist/ /usr/share/nginx/html/\n')
 save('fixed_frontend_image_built')
 env=dict(row.split('=',1) for row in old['Config']['Env'] if '=' in row)
 assert env['AI_ENABLED']=='false' and env['FULL_ANALYSIS_PHASE_TOKEN_CAP']=='10000000'
 for key in ('GEMINI_API_KEY','DEEPSEEK_API_KEY','OPENAI_API_KEY','DEEPSEEK_API_KEY_STAGING','GOOGLE_API_KEY'):assert not env.get(key)
 for key in ('ENABLE_REPORT_QA','ENABLE_REPORT_RAG','ENABLE_REPORT_PDF','FULL_ANALYSIS_BETA_ENABLED','FULL_ANALYSIS_PAID_EXECUTION_ENABLED','FULL_ANALYSIS_USER_ENABLED','INDUSTRY_PUBLICATION_READ_V2_ENABLED','INDUSTRY_COLLECTION_V2_ENABLED'):assert env[key]=='false'
 state['baseline_containers_private']={OLDAPI:old['Id'],OLDFRONT:front['Id']}
 run(['docker','network','create',NET])
 import ipaddress
 network=json.loads(run(['docker','network','inspect',NET]))[0]
 ipam=next(x for x in network['IPAM']['Config'] if ':' not in x['Subnet'])
 subnet=ipaddress.ip_network(ipam['Subnet']);gateway=ipam['Gateway']
 addresses=[str(ipaddress.ip_address(int(subnet.network_address)+i)) for i in (2,3,4) if str(ipaddress.ip_address(int(subnet.network_address)+i))!=gateway]
 api_ip,front_ip=addresses[:2]
 old_trusted=[x.strip() for x in env.get('TRUSTED_PROXY_IPS','127.0.0.1,::1').split(',') if x.strip()]
 env['TRUSTED_PROXY_IPS']=','.join(dict.fromkeys([*old_trusted,front_ip,gateway]))
 env['EMAIL_LOGIN_ENABLED']='true';env['EMAIL_LOGIN_ADMISSION_MODE']='self_service'
 env.update(STOCK_ANALYSIS_ENABLED='true', STOCK_ANALYSIS_GEMINI_API_KEY=Path('/var/lib/tradingagents-acceptance/gemini-stock-restoration/private-gemini-key').read_text().strip(), STOCK_ANALYSIS_MAX_COMPLETION_TOKENS='4096', STOCK_ANALYSIS_MAX_CALLS_PER_RUN='8', STOCK_ANALYSIS_GLOBAL_DAILY_CALLS='100', STOCK_ANALYSIS_USER_DAILY_CALLS='20', STOCK_ANALYSIS_GLOBAL_CONCURRENCY='4', STOCK_ANALYSIS_USER_CONCURRENCY='2')
 assert env['STOCK_ANALYSIS_GEMINI_API_KEY']
 assert not env.get('GEMINI_API_KEY') and env['AI_ENABLED']=='false'
 state['trusted_proxy_scope_private']={'frontend':front_ip,'gateway':gateway,'private_network':NET}
 private(WORK/'private-owner-authorization.json',{'scope':'authenticated stock analysis only','basis':'User requested real Gemini verification, restoration and deployment','report_and_full_generation':False,'global_paid_chat':False,'automatic_model_smoke':False})
 env.update(DEPLOYMENT_RELEASE_ID=RID,RELEASE_ID=RID,GIT_SHA=COMMIT,DEPLOYMENT_SHA=COMMIT,IMAGE_DIGEST=state['backend_image_private'])
 state['configuration_unchanged_except_scoped_stock_and_proxy_identity']=all(env.get(k)==v for k,v in dict(row.split('=',1) for row in old['Config']['Env'] if '=' in row).items() if k not in {'DEPLOYMENT_RELEASE_ID','RELEASE_ID','GIT_SHA','DEPLOYMENT_SHA','IMAGE_DIGEST','EMAIL_LOGIN_ADMISSION_MODE','EMAIL_LOGIN_ENABLED','TRUSTED_PROXY_IPS','STOCK_ANALYSIS_ENABLED','STOCK_ANALYSIS_GEMINI_API_KEY','STOCK_ANALYSIS_MAX_COMPLETION_TOKENS','STOCK_ANALYSIS_MAX_CALLS_PER_RUN','STOCK_ANALYSIS_GLOBAL_DAILY_CALLS','STOCK_ANALYSIS_USER_DAILY_CALLS','STOCK_ANALYSIS_GLOBAL_CONCURRENCY','STOCK_ANALYSIS_USER_CONCURRENCY'})
 assert state['configuration_unchanged_except_scoped_stock_and_proxy_identity']
 private(WORK/'runtime.env',''.join(k+'='+v+'\n' for k,v in env.items()))
 state['original_proxy_private']=Path('/etc/caddy/Caddyfile').read_text();private(WORK/'original-Caddyfile',state['original_proxy_private'])
 shared=next(x for x in front['Mounts'] if x['Destination']=='/usr/share/nginx/html/assets')['Source']
 for path in (PACKAGE/'dist/assets').iterdir():
  assert path.is_file() and not path.is_symlink()
  target=Path(shared)/path.name;assert not target.is_symlink()
  if target.exists():assert hashlib.sha256(target.read_bytes()).digest()==hashlib.sha256(path.read_bytes()).digest()
  else:
   with target.open('xb') as f:f.write(path.read_bytes())
   target.chmod(0o644)
 mounts=[]
 for m in old['Mounts']:
  assert m['Destination']!='/app' and not m['Destination'].startswith('/app/app')
  mounts+=['-v',(m['Source'] if m['Type']=='bind' else m['Name'])+':'+m['Destination']+('' if m['RW'] else ':ro')]
 run(['docker','create','--pull=never','--restart','unless-stopped','--name',API,'--network',NET,'--ip',api_ip,'--network-alias','backend','-p','127.0.0.1:19100:8000','--memory','512m','--env-file',str(WORK/'runtime.env'),*mounts,'--entrypoint','/app/.venv/bin/python',state['backend_image_private'],'/app/scripts/launch_industry_compat.py'])
 for net in old['NetworkSettings']['Networks']:run(['docker','network','connect',net,API])
 run(['docker','create','--pull=never','--restart','unless-stopped','--name',FRONT,'--network',NET,'--ip',front_ip,'-p','127.0.0.1:19180:80','--memory','64m','-v',shared+':/usr/share/nginx/html/assets:ro',state['frontend_image_private']])
 run(['docker','start',API,FRONT]);wait()
 checks={name.removeprefix('backend/'):v for name,v in MANIFEST['files'].items() if name.startswith('backend/')}
 code='import hashlib,json;from pathlib import Path;checks='+repr(checks)+';assert all(hashlib.sha256((Path("/app")/n).read_bytes()).hexdigest()==v for n,v in checks.items());from app.core.analysis_access import analysis_availability;assert analysis_availability()["enabled"] is True;from app.core.config import settings;from app.core.startup_validation import validate_startup_config;validate_startup_config(settings);from app.services.email_login import admitted_address,normalize_email;assert settings.email_login_admission_mode=="self_service";assert all(admitted_address(normalize_email(x)) for x in ("new.public@163.com","new.public@qq.com","new.public@gmail.com","new.public@outlook.com"));from app.agents.chat_request_router import plan_request;assert plan_request("最近美的如何").route.value=="company_overview";assert plan_request("最近京东方A如何").route.value=="company_overview";assert plan_request("给我点实时新闻").route.value=="market_news";print(json.dumps({"runtime_verified":True,"intent_probes":3}))'
 state['runtime_verification']=json.loads(run(['docker','exec',API,'/app/.venv/bin/python','-B','-c',code]).decode().strip().splitlines()[-1])
 private(WORK/'private-fixed-manifest.json',{**MANIFEST,'backend_image_private':state['backend_image_private'],'frontend_image_private':state['frontend_image_private'],'budget_unchanged':True})

 for name,digest in MANIFEST['public_files'].items():
  st,body=get('http://127.0.0.1:19180','/'+name.removeprefix('dist/'));assert st==200 and hashlib.sha256(body).hexdigest()==digest
 save('private_api_ui_availability_auth_and_closures_verified')

def switch(new):
 value=state['original_proxy_private']
 if new:
  for old,target in ((19000,19100),(19080,19180)):
   value,n=re.subn(r'((?:127\.0\.0\.1|localhost):)'+str(old)+r'\b',lambda m:m[1]+str(target),value)
   if old==19080:assert n>=1
 pending=Path('/etc/caddy/Caddyfile.email-public-pending');private(pending,value);pending.chmod(0o644)
 run(['caddy','validate','--config',str(pending),'--adapter','caddyfile']);state['proxy_change_attempted']=True;private(STATE,state);os.replace(pending,'/etc/caddy/Caddyfile')
 try:run(['systemctl','reload','caddy'])
 finally:
  try:state['last_public_observation']=check('https://aastock.cloud',new=new)
  except Exception as e:state['last_public_observation']={'failed':type(e).__name__};private(STATE,state)
 assert state['last_public_observation'].get('ready'),'PUBLIC_OBSERVATION_FAILED'
 state['new_receiving_traffic']=new;save('public_hotfix_verified' if new else 'public_previous_release_verified')
def cutover():
 assert state.get('runtime_verification',{}).get('runtime_verified')
 assert state.get('real_stock_validation',{}).get('passed'),'REAL_STOCK_VALIDATION_REQUIRED'
 assert all(inspect(n)['Id']==v for n,v in state['baseline_containers_private'].items()),'BASELINE_CONTAINER_CHANGED'
 assert Path('/etc/caddy/Caddyfile').read_text()==state['original_proxy_private'],'BASELINE_PROXY_CHANGED'
 wait();switch(True);switch(False);switch(True)
 run(['docker','stop','--time','25',OLDAPI,OLDFRONT],timeout=40)
 for name,digest in MANIFEST['public_files'].items():
  st,body=get('https://aastock.cloud','/'+name.removeprefix('dist/'));assert st==200 and hashlib.sha256(body).hexdigest()==digest
 state['public_files_verified']=len(MANIFEST['public_files'])
 state['finished']=True;state['rollback_drill_passed']=True
 private(Path('/var/lib/tradingagents-acceptance/release-preparation/current-basic-beta.json'),{'release_work':str(WORK),'controller':str(PACKAGE/'deploy.py'),'commit':COMMIT})
 save('verified_scoped_stock_gemini_deployed_with_existing_gates')
def status():
 print(json.dumps({'finished':state.get('finished',False),'public_verified':check('https://aastock.cloud'),'rollback_drill_passed':state.get('rollback_drill_passed',False),'schema_changes':0,'budget_renewed':False,'source_calls':0,'model_calls':0,'emails_sent_by_deployment':0,'private_details_kept_on_server':True}))

if __name__=='__main__':
 fd=os.open('/tmp/aastock-mvp-deploy.lock',os.O_RDWR|os.O_NOFOLLOW)
 with os.fdopen(fd,'w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  try:{'prepare':prepare,'cutover':cutover,'status':status}[sys.argv[1]]()
  except Exception as e:
   LOG.write(traceback.format_exc().encode());state['failure_class']=type(e).__name__;state['reason_private']=str(e);save('hotfix_stopped_for_diagnosis')
   if sys.argv[1]=='cutover' and state.get('proxy_change_attempted'):
    try:run(['docker','start',OLDAPI,OLDFRONT]);switch(False);save('recovered_to_previous_budgeted_release')
    except Exception:LOG.write(traceback.format_exc().encode());save('recovery_requires_diagnosis')
   print(json.dumps({'failed':True,'error_class':type(e).__name__,'details_kept_on_server':True}));sys.exit(1)
