"""Server-only discovery of source jobs, publication lineage and budget validity.

Read-only DB/files; no vendor requests, job execution, policy renewal or flags.
Detailed findings stay in a private server artifact. stdout is a small receipt.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from uuid import uuid4

PROBE = r'''
import asyncio,json,hashlib
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from app.core.config import settings
async def main():
 engine=create_async_engine(settings.database_url,poolclass=NullPool,echo=False,hide_parameters=True,connect_args={'command_timeout':5,'statement_cache_size':0})
 result={}
 try:
  async with engine.connect() as db:
   await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
   await db.execute(text("SET LOCAL statement_timeout='5s'"))
   result['read_only']=await db.scalar(text('SHOW transaction_read_only'))=='on'
   names=('industry_collection_runs','industry_publications','industry_publication_heads','shared_daily_batches','provider_credentials','provider_budget_policies','provider_requests')
   tables={name:bool(await db.scalar(text('SELECT to_regclass(:name)'),{'name':'public.'+name})) for name in names}
   result['tables']=tables
   queries={
    'industry_collection_runs':"SELECT trade_date,status,phase,reason_code,requests->>'manifest_hash' AS manifest_hash FROM industry_collection_runs ORDER BY started_at DESC LIMIT 12",
    'industry_publications':"SELECT trade_date,revision,observed_at,sealed_at,payload#>>'{quality,source_admission,bundle_ref}' AS bundle_ref FROM industry_publications ORDER BY sealed_at DESC LIMIT 12",
    'industry_publication_heads':"SELECT environment,trade_date,generation,publication_id IS NOT NULL AS has_publication FROM industry_publication_heads ORDER BY trade_date DESC LIMIT 12",
    'shared_daily_batches':"SELECT trade_date,state,published_at,failure FROM shared_daily_batches ORDER BY trade_date DESC LIMIT 8"}
   for name,query in queries.items():
    if tables[name]:result[name]=[dict(x) for x in (await db.execute(text(query))).mappings().all()]
   if tables['provider_credentials'] and tables['provider_budget_policies']:
    token=settings.tushare_token or ''
    scope=await db.scalar(text('SELECT account_ref FROM provider_credentials WHERE token_hash=:hash'),{'hash':hashlib.sha256(token.encode()).hexdigest()}) if token else None
    result['credential_scope_bound']=bool(scope)
    result['budget_policies']=[dict(x) for x in (await db.execute(text('SELECT daily_limit,minute_limit,valid_from,valid_until,(valid_from<=clock_timestamp() AND valid_until>clock_timestamp()) AS active FROM provider_budget_policies WHERE account_ref=:scope ORDER BY valid_until DESC LIMIT 4'),{'scope':scope or ''})).mappings().all()]
    if tables['provider_requests']:
     result['request_counts_by_endpoint']=[dict(x) for x in (await db.execute(text("SELECT endpoint,count(*) AS requests FROM provider_requests WHERE account_ref=:scope AND reserved_at>clock_timestamp()-interval '8 days' GROUP BY endpoint ORDER BY endpoint"),{'scope':scope or ''})).mappings().all()]
   result['flags']={k:getattr(settings,k,None) for k in ('industry_collection_v2_enabled','industry_publication_read_v2_enabled')}
  print(json.dumps(result,default=str,ensure_ascii=False))
 finally:await engine.dispose()
try:asyncio.run(main())
except Exception:print(json.dumps({'error':'READINESS_DB_PROBE_FAILED'}));raise SystemExit(1)
'''


def run(args: list[str], *, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def job_paths(raw: str) -> list[str]:
    """Only allowlisted filesystem arguments, never raw cron/ExecStart/env text."""
    found: set[str] = set()
    for line in raw.splitlines():
        if not any(x in line.lower() for x in ('industry', 'tushare', 'shared_daily')):
            continue
        try:
            parts = shlex.split(line, comments=True)
        except ValueError:
            continue
        for index, part in enumerate(parts[:-1]):
            if part in {'--archive', '--manifest', '--profile', '--output-root'}:
                value = parts[index + 1]
                if value.startswith('/') and not any(x in value.lower() for x in ('token=', 'password=', 'secret=')):
                    found.add(value)
    return sorted(found)


def collect(container: str) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', container):
        raise ValueError('CONTAINER_INVALID')
    result = run(['docker', 'exec', '-i', container, '/app/.venv/bin/python', '-c', PROBE], timeout=35)
    if result.returncode:
        raise ValueError('READINESS_DB_PROBE_FAILED')
    database = json.loads(result.stdout)
    if database.get('read_only') is not True:
        raise ValueError('READ_ONLY_REQUIRED')
    schedules = []
    cron = run(['crontab', '-l'])
    if cron.returncode == 0:
        schedules.append({'kind': 'root_cron', 'source_paths': job_paths(cron.stdout)})
    units = run(['systemctl', 'list-unit-files', '--type=service', '--no-legend', '--no-pager'])
    for line in units.stdout.splitlines():
        name = line.split()[0] if line.split() else ''
        if (re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', name)
                and any(x in name.lower() for x in ('trading', 'panxiao', 'tushare', 'industry'))):
            content = run(['systemctl', 'cat', name])
            schedules.append({'kind': 'service', 'name': name, 'source_paths': job_paths(content.stdout)})
    roots = [Path('/opt/tradingagents'), Path('/var/lib/tradingagents-acceptance'), Path('/home/admin')]
    response_paths, document_candidates = [], []
    inspected, truncated = 0, False
    for root in roots:
        if not root.is_dir():
            continue
        for parent, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [x for x in dirs if x not in {'.git','.ssh','.venv','node_modules','__pycache__'}
                       and not Path(parent,x).is_symlink()
                       and len(Path(parent,x).relative_to(root).parts) <= 7]
            for name in files:
                inspected += 1
                if inspected > 60000:
                    truncated = True
                    break
                path = Path(parent,name)
                if path.is_symlink():
                    continue
                if re.fullmatch(r'(raw|receipt|bundle)-[a-f0-9]{64}', name):
                    response_paths.append(str(path))
                if ('tushare' in name.lower() and any(x in name.lower() for x in ('license','agreement','contract','授权','协议'))
                        and path.suffix.lower() in {'.pdf','.md','.txt','.json'}):
                    document_candidates.append(str(path))
            if truncated:
                break
        if truncated:
            break
    return {'observed_at':datetime.now(timezone.utc).isoformat(),'database':database,
            'schedules':schedules,'raw_receipt_bundle_paths':response_paths,
            'agreement_file_candidates':document_candidates,
            'search_roots':[str(p) for p in roots],'search_max_depth':7,
            'file_limit':60000,'scan_truncated':truncated,
            'user_confirmation_already_complete':True,
            'agreement_content_reviewed':False,'profile_approved':False,
            'provider_data_api_calls':0,'configuration_changes':False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--container', required=True)
    args = parser.parse_args()
    try:
        value = collect(args.container)
        root = Path('/var/lib/tradingagents-acceptance/ai-v2-source-inventory')
        if any(p.is_symlink() for p in (root,*root.parents)):
            raise ValueError('PRIVATE_ROOT_REQUIRED')
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            raise ValueError('PRIVATE_ROOT_REQUIRED')
        raw = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        path = root/f'readiness-{uuid4().hex}.json'
        fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw)
        db = value['database']
        print(json.dumps({'saved_on_server':True,'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),
            'raw_receipt_bundle_count':len(value['raw_receipt_bundle_paths']),
            'agreement_candidate_count':len(value['agreement_file_candidates']),
            'schedule_count':len(value['schedules']),'scan_truncated':value['scan_truncated'],
            'publication_rows_in_window':len(db.get('industry_publications',[])),
            'has_active_budget':any(x['active'] for x in db.get('budget_policies',[])),
            'configuration_changes':False,'provider_data_api_calls':0},ensure_ascii=False))
    except Exception:
        print(json.dumps({'saved_on_server':False,'error':'SOURCE_READINESS_INSPECTION_FAILED'}))
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
