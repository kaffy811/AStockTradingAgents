"""Execute the exact tar in Python -I / Linux; no repository app fallback."""
from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.test_ai_engine_v2_beta_r2 import r2, TOKEN
from tests.test_ai_engine_v2_postgres import database
from app.ai_engine_v2.beta_source_tasks import build_task, approve_task

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'HKNA/update_report/assets/ai-beta-r42-package-fix-20261129'
PACKAGE = OUT/'r2-executor-r42.tar.gz'
IMAGE = 'sha256:00880267e6ea54782023eb48c79ce931c85f428d33a472066034c15081a6bf85'
DOCKER = ['docker','--host','unix:///Users/kaffy/.docker/run/docker.sock']

BOOTSTRAP = r'''
import hashlib,json,pathlib,runpy,sys,tarfile
package=pathlib.Path('/inputs/executor.tar.gz')
assert hashlib.sha256(package.read_bytes()).hexdigest()==sys.argv[1]
root=pathlib.Path('/tmp/frozen-executor');root.mkdir(mode=0o700)
with tarfile.open(package) as archive:
 members=archive.getmembers()
 assert len(members)<100 and sum(m.size for m in members)<4*1024*1024
 assert all(m.isfile() and not pathlib.PurePosixPath(m.name).is_absolute() and '..' not in pathlib.PurePosixPath(m.name).parts for m in members)
 archive.extractall(root,filter='data')
worker=root/'validation/verify_beta_executor.py'
sys.argv=[str(worker),'/work']
runpy.run_path(str(worker),run_name='__main__')
'''


async def package_case(r2, mode):
    frozen=json.loads(PACKAGE.with_suffix('.manifest.json').read_bytes())
    now=datetime.now(timezone.utc)
    profile=r2['profile'].model_copy(update={'version':'r2-'+frozen['executor_sha256'][:24]})
    manifest=build_task(profile,task_id=uuid4(),owner_id=r2['owner'],trade_date=r2['manifest'].trade_date,
                        start=now,end=now+timedelta(seconds=1) if mode=='expired' else now+timedelta(minutes=10),now=now)
    await approve_task(r2['authority'],manifest,token=TOKEN,approval_ref='synthetic-r42-'+str(manifest.task_id))
    work=r2['tmp_path']/'package-only-work';work.mkdir(mode=0o700)
    shutil.copytree(r2['tmp_path']/'synthetic-archive',work/'archive')
    host=os.environ['R42_PACKAGE_PG_ADDRESS']
    values={'mode':mode,'manifest':manifest.model_dump(mode='json'),'other_owner_id':str(r2['other']),
            'database_host':host,'database_port':5432,'old_request_id':str(r2['old_id']),
            'authority_url':r2['authority'].kw['bind'].url.set(host=host,port=5432).render_as_string(hide_password=False),
            'acceptance_url':r2['sessions'].kw['bind'].url.set(host=host,port=5432).render_as_string(hide_password=False)}
    fd=os.open(work/'input.json',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as stream:json.dump(values,stream)
    return work,manifest


async def linux_worker(work):
    name='panxiao-v2-r42-worker-'+uuid4().hex[:12]
    args=[*DOCKER,'run','--rm','--pull','never','--platform','linux/amd64','--name',name,
          '--network',os.environ['R42_PACKAGE_NETWORK'],'--read-only','--cap-drop','ALL',
          '--security-opt','no-new-privileges','--user',f'{os.getuid()}:{os.getgid()}',
          '--tmpfs','/tmp:rw,nosuid,mode=1777,size=128m','--memory','512m','--cpus','2',
          '--mount',f'type=bind,source={PACKAGE},target=/inputs/executor.tar.gz,readonly',
          '--mount',f'type=bind,source={work},target=/work',
          '--env','GEMINI_API_KEY=','--env','OPENAI_API_KEY=','--env','DEEPSEEK_API_KEY=',
          '--env','TUSHARE_TOKEN=','--entrypoint','/app/.venv/bin/python',IMAGE,
          '-I','-c',BOOTSTRAP,hashlib.sha256(PACKAGE.read_bytes()).hexdigest()]
    process=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    return name,process


async def finish_worker(name,process,mode):
    try:
        stdout,stderr=await asyncio.wait_for(process.communicate(),90)
        (OUT/('linux-'+mode+'.log')).write_bytes(stdout+b'\n'+stderr)
        assert process.returncode==0,stderr.decode()[-6000:]
    finally:
        if process.returncode is None:
            cleanup=await asyncio.create_subprocess_exec(*DOCKER,'rm','--force',name,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            await cleanup.communicate();await process.communicate()


@pytest.mark.parametrize('mode',['reserve','full','cancel','timeout','commit_unknown','expired'])
async def test_exact_package_linux_workflow_and_failure_boundaries(r2,mode):
    work,manifest=await package_case(r2,mode)
    if mode=='expired':await asyncio.sleep(max(0,(manifest.valid_until-datetime.now(timezone.utc)).total_seconds())+.1)
    name,process=await linux_worker(work)
    await finish_worker(name,process,mode)
    result=json.loads((work/'result.json').read_bytes())
    assert result['status']=='passed' and result['system']=='linux' and result['python_isolated']
    assert not result['repository_app_fallback'] and result['external_socket_attempts']==0
    shutil.copyfile(work/'result.json',OUT/('linux-'+mode+'.json'))
    if mode=='full':shutil.copyfile(work/'runtime-distributions.json',OUT/'linux-runtime-distributions.json')


async def test_exact_package_linux_process_kill_and_restart_cannot_resend(r2):
    work,_=await package_case(r2,'die_after_send')
    name,process=await linux_worker(work)
    try:
        async with asyncio.timeout(45):
            while not (work/'ready.json').exists() and process.returncode is None:await asyncio.sleep(.05)
        assert (work/'ready.json').exists()
        kill=await asyncio.create_subprocess_exec(*DOCKER,'kill','--signal','KILL',name,
                        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        await kill.communicate();assert kill.returncode==0
        stdout,stderr=await asyncio.wait_for(process.communicate(),15)
        assert process.returncode==137
        (OUT/'linux-killed.log').write_bytes(stdout+b'\n'+stderr)
    finally:
        if process.returncode is None:
            kill=await asyncio.create_subprocess_exec(*DOCKER,'rm','--force',name,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            await kill.communicate();await process.communicate()
    values=json.loads((work/'input.json').read_bytes());values['mode']='recover'
    (work/'input.json').write_text(json.dumps(values))
    name,process=await linux_worker(work)
    await finish_worker(name,process,'recover')
    result=json.loads((work/'result.json').read_bytes())
    assert result['mock_http_sends']==1 and result['no_resend_after_fault']
    shutil.copyfile(work/'result.json',OUT/'linux-kill-recover.json')


async def test_original_r42_reservation_child_payload_unchanged_against_new_archive(r2):
    # Keep the complete historical probe unchanged. Its outer control assumes a
    # FAILED child, so replay the original child payload verbatim for this fix.
    original=ROOT/'HKNA/update_report/assets/ai-beta-r2-independent-review-20261129/package_runtime_probe.py'
    saved=OUT/'original-r42-package-runtime-probe.py'
    assert original.read_bytes()==saved.read_bytes()
    tree=ast.parse(saved.read_bytes())
    code=next(n.value.value for n in ast.walk(tree) if isinstance(n,ast.Assign)
              and any(isinstance(t,ast.Name) and t.id=='code' for t in n.targets) and isinstance(n.value,ast.Constant))
    extracted=r2['tmp_path']/'exact-new-executor'
    with tarfile.open(PACKAGE) as archive:archive.extractall(extracted,filter='data')
    child=await asyncio.create_subprocess_exec(sys.executable,'-I','-c',code,str(extracted/'backend'),
        r2['manifest'].model_dump_json(),r2['authority'].kw['bind'].url.render_as_string(hide_password=False),
        cwd=extracted,env={**os.environ,'PYTHONPATH':'','TUSHARE_TOKEN':'','GEMINI_API_KEY':''},
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    stdout,stderr=await asyncio.wait_for(child.communicate(),20)
    result={'child_exit':child.returncode,'stdout':stdout.decode(),'stderr':stderr.decode(),
            'original_child_payload_sha256':hashlib.sha256(code.encode()).hexdigest(),
            'whole_original_probe_modified':False,'real_provider_or_model_calls':0}
    (OUT/'original-r42-child-result.json').write_text(json.dumps(result,indent=2)+'\n')
    assert child.returncode==0,stderr.decode()
    assert json.loads(stdout)['reserved'] is True
    async with r2['authority']() as db:
        assert await db.scalar(text('SELECT count(*) FROM provider_requests'))==2
