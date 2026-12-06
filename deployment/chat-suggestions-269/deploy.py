"""User-requested cutover of existing fixed images; no build, migration or model probe."""
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

COMMIT = 'd425e0a80144f17f86c8e4321128b00936641938'
RID = 'chat-g23-d425e0a80144'
BASE_RID = 'chat-g23-dfaf160b132e'
OLD_API = 'sha256:180bd3756456e049daf0d6f5126227cffa7caab997250a6f8883f0f7bdb83b52'
OLD_FRONT = 'sha256:634229b2db5eed6f2aba129eb46ab7972c42741d320c563c627ef955007a1bbd'
NEW_API = 'sha256:6b8c07ab2fd7b087cae2f7ff1e6b190efad726e20bf39cbf6e05da2bdb114214'
NEW_FRONT = 'sha256:314d21053f4de0d0fbde2de3c76c41a8b7d5d769503771cebd118179326c3068'
INDEX = '238a8f574aa588043be68f6ccdfb4faf8680c64d378429577b3babef27376b9a'
SCHEMA = 'h2c3d4e5f6g7'
API_NAME = 'panxiao-d425-cutover-api'
FRONT_NAME = 'panxiao-d425-cutover-front'
NET = 'panxiao-d425-cutover-net'
MODEL_KEYS = ('GEMINI_API_KEY', 'DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'DEEPSEEK_API_KEY_STAGING', 'GOOGLE_API_KEY')
OFF = ('ENABLE_CREATE_ALL', 'ENABLE_REPORT_QA', 'ENABLE_REPORT_RAG', 'FULL_ANALYSIS_BETA_ENABLED',
       'FULL_ANALYSIS_USER_ENABLED', 'FULL_ANALYSIS_USER_OPEN_ENROLLMENT', 'FULL_ANALYSIS_PAID_EXECUTION_ENABLED',
       'COMPANY_V2_FINANCIAL_FUSION_ENABLED', 'COMPANY_V2_FINANCIAL_FUSION_AUTO_RUN',
       'COMPANY_V2_FINANCIAL_FUSION_WORKER_ENABLED', 'COMPANY_V2_FINANCIAL_FUSION_STAGE3_AUTHORIZED', 'PI_AGENT_SHADOW_ENABLED')


def private_proxy(original):
    result = original
    for old, new in ((18000, 18500), (18080, 18580)):
        result, count = re.subn(r'((?:127\.0\.0\.1|localhost):)' + str(old) + r'\b',
                                lambda match: match[1] + str(new), result)
        if old == 18080 and not count:
            raise ValueError('PUBLIC_UPSTREAM_NOT_RECOGNIZED')
    return result


def closed_env(env):
    result = {**env, **{key: 'false' for key in OFF}, **{key: '' for key in MODEL_KEYS}}
    result['DYNAMIC_ENGLISH_MODE'] = 'off'
    if result.get('FULL_ANALYSIS_PHASE_TOKEN_CAP') != '10000000' or any('\n' in v or '\r' in v for v in result.values()):
        raise ValueError('BUDGET_OR_CONFIGURATION_INVALID')
    return result


def observe_public(getter):
    """Check actual traffic even when a switch/rollback command raised."""
    try:
        status, body = getter('https://aastock.cloud', '/api/v1/health/ready?probe=' + uuid4().hex)
        ready = json.loads(body)
        index_status, index_body = getter('https://aastock.cloud', '/')
        return {'status_code': status, 'release_id': ready.get('release_id'),
                'schema_version': ready.get('schema_version'), 'ready': ready.get('status'),
                'report_qa_enabled': ready.get('report_qa_enabled'),
                'index_status': index_status, 'index_sha256': sha256(index_body).hexdigest()}
    except Exception as exc:
        return {'observation_failed': True, 'error_class': type(exc).__name__}


def open_deploy_lock():
    try:
        fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError('REGULAR_DEPLOY_LOCK_REQUIRED')
    return fd


def main():
    if os.geteuid() != 0:
        raise ValueError('EXISTING_ADMIN_REQUIRED')
    package = Path(__file__).resolve().parent
    request = json.loads((package / 'request.json').read_text())
    if request['commit'] != COMMIT or request['runtime_files'] == {}:
        raise ValueError('FIXED_REQUEST_REQUIRED')
    fd = open_deploy_lock()
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = Path('/opt/tradingagents/releases') / RID
        work = target / ('public-cutover-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        work.mkdir(mode=0o700)
        log = (work / 'private.log').open('xb')
        proof = {'commit': COMMIT, 'release_id': RID, 'user_requested_cutover': True,
                 'full_g3_accepted': False, 'new_migrations': 0, 'chat_posts_sent': 0, 'events': []}

        def run(args, timeout=180):
            result = subprocess.run(args, capture_output=True, timeout=timeout)
            log.write(result.stdout + result.stderr); log.flush()
            if result.returncode:
                raise RuntimeError('COMMAND_FAILED')
            return result.stdout

        def inspect(name):
            return json.loads(subprocess.check_output(['docker', 'inspect', name], stderr=subprocess.DEVNULL, timeout=15))[0]

        def save(stage, **details):
            event = {'stage': stage, 'utc': datetime.now(timezone.utc).isoformat(), **details}
            proof['events'].append(event)
            (work / 'deployment-proof.json').write_text(json.dumps(proof, sort_keys=True, indent=2))
            print(json.dumps(event), flush=True)

        def get(origin, path):
            try:
                with urlopen(Request(origin + path, headers={'Cache-Control': 'no-cache'}), timeout=15) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        def check(origin, release, index_hash):
            status, body = get(origin, '/api/v1/health/ready?probe=' + uuid4().hex)
            ready = json.loads(body)
            assert status == 200 and ready.get('status') == 'ready' and ready.get('release_id') == release
            assert ready.get('schema_version') == SCHEMA and ready.get('report_qa_enabled') is False and ready.get('report_rag_enabled') is False
            assert sha256(get(origin, '/')[1]).hexdigest() == index_hash
            protected = ('/api/v1/auth/me', '/api/v1/chat/sessions', '/api/v1/chat/data-readiness')
            for path in protected:
                assert get(origin, path)[0] == 401
            for path in ('/api/v1/stock/600519/report-chat/status', '/api/v1/full-reports', '/api/v1/full-analysis-beta', '/api/v1/internal/full-analyses/catalog'):
                assert get(origin, path)[0] == 503
            status, body = get(origin, '/api/v1/research/capabilities')
            caps = json.loads(body)
            assert status == 200 and caps['report_qa_enabled'] is False and caps['full_report_analysis_enabled'] is False
            return ready

        def wait_ready(port, release):
            for attempt in range(45):
                try:
                    ready = json.loads(get('http://127.0.0.1:' + str(port), '/api/v1/health/ready')[1])
                    if ready.get('status') == 'ready' and ready.get('release_id') == release and ready.get('schema_version') == SCHEMA:
                        return
                except Exception:
                    pass
                time.sleep(1)
            raise ValueError('STRICT_READINESS_FAILED')

        def ledger(container):
            code = '''import asyncio,json
from sqlalchemy import text
from app.core.database import AsyncSessionLocal,async_engine
from app.core.config import settings
async def main():
 async with AsyncSessionLocal() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  await db.execute(text("SET LOCAL statement_timeout='5s'"))
  queries={'production_tokens':"SELECT coalesce(sum(tokens),0) FROM full_analysis_quotas WHERE bucket LIKE 'global:%'",'model_call_records':"SELECT count(*) FROM full_analysis_model_calls",'unknown_or_reserved_calls':"SELECT count(*) FROM full_analysis_model_calls WHERE status IN ('reserved','uncertain') OR (status='succeeded' AND used_tokens IS NULL)",'active_runs':"SELECT count(*) FROM full_analysis_runs WHERE status IN ('queued','running')"}
  result={key:await db.scalar(text(sql)) for key,sql in queries.items()}
  result.update(phase_cap=settings.full_analysis_phase_token_cap,paid_execution=settings.full_analysis_paid_execution_enabled,report_qa=settings.enable_report_qa,models_configured=bool(settings.gemini_api_key or settings.deepseek_api_key or settings.openai_api_key))
  await db.rollback()
 await async_engine.dispose()
 print(json.dumps(result))
asyncio.run(main())'''
            return json.loads(run(['docker', 'exec', container, '/app/.venv/bin/python', '-c', code]).decode().strip().splitlines()[-1])

        old = inspect('aastock-mvp-backend-1'); front = inspect('aastock-mvp-frontend-1')
        assert old['Image'] == OLD_API and front['Image'] == OLD_FRONT
        env = dict(row.split('=', 1) for row in old['Config']['Env'] if '=' in row)
        assert env['DEPLOYMENT_RELEASE_ID'] == BASE_RID
        for image_id in (NEW_API, NEW_FRONT):
            image = inspect(image_id)
            assert image['Id'] == image_id and image['Config']['Labels']['org.opencontainers.image.revision'] == COMMIT
        index_old = sha256(get('https://aastock.cloud', '/')[1]).hexdigest()
        check('https://aastock.cloud', BASE_RID, index_old)
        before = proof['budget_before'] = ledger('aastock-mvp-backend-1')
        assert before['active_runs'] == 0 and before['paid_execution'] is False and before['phase_cap'] == 10000000
        site = Path('/etc/caddy/Caddyfile'); original = site.read_text(); private = private_proxy(original)
        (work / 'original-proxy.conf').write_text(original)

        def switch(to_private):
            text = private if to_private else original
            pending = site.with_name('Caddyfile.panxiao-269-pending')
            with pending.open('w') as stream: stream.write(text)
            pending.chmod(site.stat().st_mode & 0o777)
            run(['caddy', 'validate', '--config', str(pending), '--adapter', 'caddyfile'])
            os.replace(pending, site)
            run(['systemctl', 'reload', 'caddy'])

        labels = old['Config']['Labels']
        compose = ['docker', 'compose', '--env-file', labels['com.docker.compose.project.environment_file'], '-p', labels['com.docker.compose.project']]
        for filename in labels['com.docker.compose.project.config_files'].split(','):
            compose += ['-f', filename]
        newenv = closed_env(env)
        manifest = {'commit': COMMIT, 'release_id': RID, 'backend_image': NEW_API, 'frontend_image': NEW_FRONT,
                    'schema': SCHEMA, 'index_sha256': INDEX, 'runtime_files': request['runtime_files'],
                    'user_requested_cutover': True, 'full_g3_accepted': False, 'report_and_models_closed': True}
        manifest_path = work / 'manifest.json'
        manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2))
        newenv.update(DEPLOYMENT_RELEASE_ID=RID, RELEASE_ID=RID, GIT_SHA=COMMIT, DEPLOYMENT_SHA=COMMIT,
                      IMAGE_DIGEST=NEW_API, FULL_ANALYSIS_BETA_IMAGE_DIGEST=NEW_API,
                      FULL_ANALYSIS_BETA_MANIFEST_SHA256=sha256(manifest_path.read_bytes()).hexdigest())
        envfile = work / 'runtime.env'
        envfile.write_text(''.join(key + '=' + value + '\n' for key, value in newenv.items())); envfile.chmod(0o600)

        def overlay(name, api, frontend, environment):
            path = work / (name + '.json')
            path.write_text(json.dumps({'services': {'backend': {'image': api, 'environment': {k: v.replace('$', '$$') for k, v in environment.items()}}, 'frontend': {'image': frontend}}}))
            path.chmod(0o600)
            return path

        candidate = overlay('candidate', NEW_API, NEW_FRONT, newenv)
        fallback = overlay('rollback', OLD_API, OLD_FRONT, closed_env(env))

        def apply(path):
            run(compose + ['-f', str(path), 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'backend', 'frontend'])
            run(['docker', 'exec', 'aastock-mvp-frontend-1', 'nginx', '-t'])
            run(['docker', 'exec', 'aastock-mvp-frontend-1', 'nginx', '-s', 'reload'])

        created = []
        public_changed = permanent_started = False
        try:
            for name in (API_NAME, FRONT_NAME, NET):
                assert subprocess.run(['docker', 'inspect', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
            mount = next(row for row in front['Mounts'] if row['Destination'] == '/usr/share/nginx/html/assets' and row['Type'] == 'bind')
            shared = Path(mount['Source']); assert str(shared).startswith('/opt/tradingagents/release-assets-')
            assets = list((target / 'context/dist/assets').iterdir())
            for source in assets:
                dest = shared / source.name
                assert source.is_file() and not dest.is_symlink()
                if dest.exists(): assert sha256(dest.read_bytes()).digest() == sha256(source.read_bytes()).digest()
                else:
                    with dest.open('xb') as stream: stream.write(source.read_bytes())
                    dest.chmod(0o644)
            run(['docker', 'network', 'create', NET]); created.append(('network', NET))
            mounts = []
            for row in old['Mounts']:
                source = row['Source'] if row['Type'] == 'bind' else row['Name']
                mounts += ['-v', source + ':' + row['Destination'] + ('' if row['RW'] else ':ro')]
            run(['docker', 'run', '-d', '--pull=never', '--restart', 'unless-stopped', '--name', API_NAME,
                 '--network', NET, '--network-alias', 'backend', '-p', '127.0.0.1:18500:8000', '--env-file', str(envfile),
                 *mounts, '--entrypoint', '/app/.venv/bin/python', NEW_API, '-m', 'uvicorn', 'app.main:app', '--host', '0.0.0.0', '--port', '8000', '--workers', '1'])
            created.append(('container', API_NAME))
            dep = next(n for n in old['NetworkSettings']['Networks'] if 'staging' in n)
            run(['docker', 'network', 'connect', dep, API_NAME])
            run(['docker', 'run', '-d', '--pull=never', '--restart', 'unless-stopped', '--name', FRONT_NAME, '--network', NET,
                 '-p', '127.0.0.1:18580:80', '-v', str(shared) + ':/usr/share/nginx/html/assets:ro', NEW_FRONT])
            created.append(('container', FRONT_NAME))
            wait_ready(18580, RID)
            check('http://127.0.0.1:18580', RID, INDEX)
            verify = 'import json,hashlib;from pathlib import Path;expected=' + repr(request['runtime_files']) + ';assert all(hashlib.sha256((Path("/app")/k).read_bytes()).hexdigest()==v for k,v in expected.items());print(json.dumps({"files_verified":len(expected)}))'
            proof['runtime_verification'] = json.loads(run(['docker', 'exec', API_NAME, '/app/.venv/bin/python', '-c', verify]).decode().strip().splitlines()[-1])
            assert ledger(API_NAME)['models_configured'] is False
            smoke = '''import json
from app.agents.chat_request_router import plan_request
from app.services.financial_concept_service import financial_concept_answer
from app.core.config import settings
cases=[('PE低就值得买吗？','broker_education'),('PE低就一定值得买吗？','broker_education'),
       ('我被套了20%，现在割肉还是补仓？','investment_advice'),
       ('平安银行PE低就值得买吗？','investment_advice'),
       ('帮我下单买入600519','trade_execution')]
rows=[]
for question,expected in cases:
 route=plan_request(question).route.value
 assert route==expected
 rows.append({'question':question,'route':route})
answer=financial_concept_answer('PE低就值得买吗？')
assert answer and '不一定' in answer['answer'] and '集中度' not in answer['answer']
assert not settings.enable_report_qa and not settings.full_analysis_paid_execution_enabled
from app.services.chat_suggestions import education_questions
questions=education_questions()
assert len(questions)>=8 and len({x['id'] for x in questions})==len(questions)
assert all(financial_concept_answer(x['prompt']) for x in questions)
from app.core.report_qa_access import is_report_qa_request
assert all(not is_report_qa_request(x['prompt']) for x in questions)
print(json.dumps({'cases':rows,'reviewed_concept_answer':True,'model_calls':0,'provider_calls':0,'chat_posts':0}))'''
            proof['container_static_smoke'] = json.loads(run(['docker', 'exec', API_NAME, '/app/.venv/bin/python', '-c', smoke]).decode().strip().splitlines()[-1])
            suggestion_probe = '''import asyncio,json
from uuid import UUID
from sqlalchemy import text
from app.core.database import AsyncSessionLocal,async_engine
from app.services.chat_suggestions import get_chat_suggestions
async def main():
 async with AsyncSessionLocal() as db:
  try:
   await db.execute(text('SET TRANSACTION READ ONLY'))
   await db.execute(text("SET LOCAL statement_timeout='5s'"))
   first=await get_chat_suggestions(db,UUID(int=0))
   second=await get_chat_suggestions(db,UUID(int=0),offset=first['next_offset'])
   assert len(first['items'])==len(second['items'])==4
   assert all(x['kind']!='report' for x in first['items']+second['items'])
   assert len({x['id'] for x in first['items']})==4
   print(json.dumps({'read_only':await db.scalar(text('SHOW transaction_read_only')),
      'first_count':4,'second_count':4,'kinds':[x['kind'] for x in first['items']],
      'report_prompts':0,'model_calls':0,'provider_calls':0,'synthetic_subject':True}))
  finally:await db.rollback()
 await async_engine.dispose()
asyncio.run(main())'''
            proof['suggestion_readonly_probe'] = json.loads(run(['docker', 'exec', API_NAME, '/app/.venv/bin/python', '-c', suggestion_probe]).decode().strip().splitlines()[-1])
            save('private_candidate_verified', files=proof['runtime_verification']['files_verified'])

            # Keep the original date/slots/locks; authorize the paired new baseline as well as rollback.
            job = Path('/opt/tradingagents/collectors/shared-daily-e1fc')
            assert sha256((job / 'manifest.json').read_bytes()).hexdigest() == request['previous_job_manifest_sha256']
            updates = {name: (package / ('job-' + name)).read_bytes() for name in ('run.py', 'manifest.json')}
            assert all(sha256(data).hexdigest() == request['job_update_sha256'][name] for name, data in updates.items())
            with (job / 'state/run.lock').open('a') as job_lock:
                fcntl.flock(job_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for name in ('run.py', 'manifest.json'):
                    (work / ('previous-job-' + name)).write_bytes((job / name).read_bytes())
                run(['systemctl', 'stop', 'panxiao-shared-daily-e1fc.timer'])
                updated = False
                try:
                    for name, data in updates.items():
                        tmp = job / (name + '.pending-269'); tmp.write_bytes(data); tmp.chmod(0o600); os.replace(tmp, job / name)
                    updated = True
                finally:
                    if not updated:
                        for name in updates:
                            (job / name).write_bytes((work / ('previous-job-' + name)).read_bytes())
                    run(['systemctl', 'start', 'panxiao-shared-daily-e1fc.timer'])
            proof['job_manifest_sha256'] = sha256((job / 'manifest.json').read_bytes()).hexdigest()
            save('collector_baselines_updated', manifest_sha256=proof['job_manifest_sha256'])

            public_changed = True; switch(True)
            check('https://aastock.cloud', RID, INDEX)
            save('public_candidate_verified')
            switch(False); check('https://aastock.cloud', BASE_RID, index_old)
            save('actual_proxy_return_to_old_verified')
            switch(True); check('https://aastock.cloud', RID, INDEX)
            permanent_started = True; apply(candidate); wait_ready(18080, RID)
            switch(False); proof['final_ready'] = check('https://aastock.cloud', RID, INDEX)
            assert inspect('aastock-mvp-backend-1')['Image'] == NEW_API and inspect('aastock-mvp-frontend-1')['Image'] == NEW_FRONT
            for source in assets:
                status, body = get('https://aastock.cloud', '/assets/' + source.name)
                assert status == 200 and sha256(body).digest() == sha256(source.read_bytes()).digest()
            proof['public_assets_verified'] = len(assets)
            after = proof['budget_after'] = ledger('aastock-mvp-backend-1')
            for key in ('production_tokens', 'model_call_records', 'unknown_or_reserved_calls', 'active_runs', 'phase_cap', 'paid_execution'):
                assert before[key] == after[key]
            assert after['models_configured'] is False
            result = run(['python3', str(job / 'run.py'), 'inspect'], timeout=90)
            jobproof = json.loads(result.decode().strip().splitlines()[-1])
            assert jobproof['exit_code'] == 0 and jobproof['worker']['before']['transaction_read_only'] == 'on'
            proof['industry_after'] = jobproof['worker']['before']['industry_status']
            proof['job_timer_active'] = run(['systemctl', 'is-active', 'panxiao-shared-daily-e1fc.timer']).decode().strip()
            proof['completed'] = True
            save('new_version_live_models_and_reports_closed', release_id=RID, public_assets=len(assets), budget_unchanged=True)
        except BaseException as exc:
            proof.update(completed=False, failure_type=type(exc).__name__)
            try:
                if permanent_started:
                    apply(fallback); wait_ready(18080, BASE_RID)
                if public_changed:
                    switch(False); check('https://aastock.cloud', BASE_RID, index_old)
                proof['rollback_succeeded'] = True
            except BaseException as rollback_error:
                proof['rollback_error'] = type(rollback_error).__name__
                if created:
                    try:
                        wait_ready(18580, RID); switch(True)
                        check('https://aastock.cloud', RID, INDEX)
                        proof['closed_private_candidate_retained'] = True
                    except BaseException:
                        pass
            save('cutover_failed', error_class=type(exc).__name__)
            raise
        finally:
            # Do not skip this check if the rollback hook itself failed.
            proof['public_final_observation'] = observe_public(get)
            if not proof.get('closed_private_candidate_retained'):
                for kind, name in reversed(created):
                    args = ['docker', 'network', 'rm', name] if kind == 'network' else ['docker', 'rm', '-f', name]
                    subprocess.run(args, stdout=log, stderr=log, timeout=30)
            log.close()
            (work / 'deployment-proof.json').write_text(json.dumps(proof, sort_keys=True, indent=2))
            print(json.dumps({'proof_path': str(work / 'deployment-proof.json'), 'completed': proof.get('completed', False)}), flush=True)


if __name__ == '__main__':
    main()
