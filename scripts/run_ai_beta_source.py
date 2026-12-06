"""Operator-only R2 finite task. No startup registration or production routing.

All configuration stays server-private. `check` performs no writes or sends.
Approval and DDL are separate operator operations; capture never renews grants.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import stat
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.ai_engine_v2.beta_capture import BetaOnceCapture, PrivateIntentJournal
from app.ai_engine_v2.beta_source_tasks import SourceTaskManifest, FiniteTaskLedger, approve_task, extension_guard
from app.ai_engine_v2.beta_source_store import BetaCaptureStore, BetaClosePackets, BetaSnapshotRequest, collect_first_close
from app.ai_engine_v2.beta_scope import fingerprint
from app.services.industry_source_archive import PrivateSourceArchive

log = logging.getLogger('beta_source_operator')


def private_read(path: Path, limit: int = 512*1024) -> bytes:
    path = path.absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('PRIVATE_FILE_SYMLINK_FORBIDDEN')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > limit:
            raise ValueError('SERVER_PRIVATE_OWNED_FILE_REQUIRED')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            return stream.read(limit+1)
    finally:
        os.close(fd)


def verify_executor(config: dict) -> None:
    document = json.loads(private_read(Path(config['executor_manifest'])))
    files = document['files']
    if not isinstance(files, dict) or not files or fingerprint(files) != config['executor_sha256']:
        raise ValueError('FIXED_EXECUTOR_MANIFEST_REQUIRED')
    for relative, expected in files.items():
        p = Path(relative)
        if p.is_absolute() or '..' in p.parts or p.suffix not in ('.py', '.sql', '.json'):
            raise ValueError('EXECUTOR_PATH_INVALID')
        path = ROOT/p
        if any(q.is_symlink() for q in (path,*path.parents)) or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError('EXECUTOR_CONTENT_CHANGED')
    # File list must cover all V2 modules and the operator itself, not an empty subset.
    required = {str(p.relative_to(ROOT)) for p in (ROOT/'backend/app/ai_engine_v2').glob('*.py')}
    required |= {'backend/app/__init__.py', 'scripts/run_ai_beta_source.py','backend/app/services/provider_request_budget.py',
                 'backend/app/services/industry_source_archive.py',
                 'docs/implementation/ai-engine-v2/beta-executor-runtime.v1.json',
                 'validation/verify_beta_executor.py'}
    required |= {str(p.relative_to(ROOT)) for p in (ROOT/'docs/implementation/ai-engine-v2/sql').glob('*.sql')}
    if not required <= files.keys():
        raise ValueError('EXECUTOR_CLOSURE_INCOMPLETE')


async def run(args: argparse.Namespace) -> dict:
    config = json.loads(private_read(args.config))
    if config.get('kind') != 'beta_source_operator.v1' or config.get('environment') != 'isolated_acceptance':
        raise ValueError('ISOLATED_PRIVATE_CONFIGURATION_REQUIRED')
    verify_executor(config)
    manifest = SourceTaskManifest.model_validate_json(private_read(Path(config['manifest'])))
    if manifest.sha256 != config['manifest_sha256'] or manifest.profile.version != 'r2-'+config['executor_sha256'][:24]:
        raise ValueError('MANIFEST_EXECUTOR_BINDING_INVALID')
    # Obtain existing credentials by environment name, never CLI values/output.
    authority_url = os.environ[config['authority_database_env']]
    acceptance_url = os.environ[config['acceptance_database_env']]
    token = os.environ[config['token_env']]
    if not token or authority_url == acceptance_url:
        raise ValueError('SEPARATE_ACCEPTANCE_DATABASE_REQUIRED')
    authority_engine = create_async_engine(authority_url,pool_size=2,max_overflow=0,hide_parameters=True,
                                           connect_args={'command_timeout':5})
    acceptance_engine = create_async_engine(acceptance_url,pool_size=2,max_overflow=0,hide_parameters=True,
                                            connect_args={'command_timeout':5})
    authority=async_sessionmaker(authority_engine,expire_on_commit=False)
    acceptance=async_sessionmaker(acceptance_engine,expire_on_commit=False)
    try:
        with PrivateSourceArchive(Path(config['archive_root']),private_read(Path(config['archive_key_file']),256)) as archive:
            ledger=FiniteTaskLedger(authority,manifest,token)
            capture=BetaOnceCapture(ledger,archive,PrivateIntentJournal(Path(config['journal_root'])))
            store=BetaCaptureStore(acceptance,ledger,archive)
            base={'task_id':str(manifest.task_id),'manifest_sha256':manifest.sha256,
                  'trade_date':manifest.trade_date.isoformat(),'max_requests':7,'model_calls':0,'production_enabled':False}
            if args.command=='check':
                capture.verify_materials(datetime.now(timezone.utc))
                async with authority() as db,db.begin():
                    await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                    await extension_guard(db)
                    from app.services.provider_request_budget import guard
                    await guard(db)
                    bound=await db.scalar(text('SELECT account_ref FROM provider_credentials WHERE token_hash=:h'),
                        {'h':hashlib.sha256(token.encode()).hexdigest()})
                    if bound != manifest.profile.account_ref:raise ValueError('CREDENTIAL_ACCOUNT_MISMATCH')
                    total=await db.scalar(text('SELECT count(*) FROM provider_requests WHERE account_ref=:a'),{'a':bound})
                async with acceptance() as db,db.begin():
                    await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                    if await db.scalar(text('SELECT current_database()'))==__import__('sqlalchemy').engine.make_url(authority_url).database:
                        raise ValueError('ACCEPTANCE_MUST_NOT_BE_AUTHORITY_DATABASE')
                    present=await db.scalar(text("SELECT to_regclass('ai_v2.beta_source_captures') IS NOT NULL"))
                    owner=await db.scalar(text('SELECT count(*) FROM app_users WHERE id=:id'),{'id':manifest.owner_id})
                    if not present or owner != 1:raise ValueError('ACCEPTANCE_SCHEMA_OWNER_REQUIRED')
                return {**base,'check_only':True,'provider_calls':0,'existing_requests_preserved':total}
            if args.command=='approve':
                approval=json.loads(private_read(args.approval))
                if (approval.get('kind')!='beta_finite_user_approval.v1' or approval.get('manifest_sha256')!=manifest.sha256
                        or approval.get('executor_sha256')!=config['executor_sha256'] or approval.get('max_requests')!=7
                        or approval.get('valid_until')!=manifest.valid_until.isoformat() or approval.get('approved') is not True):
                    raise ValueError('EXACT_FINITE_APPROVAL_REQUIRED')
                capture.verify_materials(datetime.now(timezone.utc))
                await approve_task(authority,manifest,token=token,approval_ref=approval['approval_ref'])
                return {**base,'registered':True,'provider_calls':0}
            if args.command=='capture':
                return {**base,**await collect_first_close(capture,store)}
            if args.command=='replay':
                packets=BetaClosePackets(store);items=[]
                now=datetime.now(timezone.utc)
                from uuid import uuid5
                for identity in manifest.profile.scope.equities:
                    capture_id=uuid5(manifest.task_id,'capture/'+identity.entity_id)
                    packet=await packets.prepare(manifest.owner_id,BetaSnapshotRequest(capture_id=capture_id,entity_id=identity.entity_id,as_of=now))
                    await packets.verify(manifest.owner_id,packet)
                    items.append({'entity_id':identity.entity_id,'snapshot_id':str(packet.snapshot_id),
                        'trade_date':str(packet.trade_date),'close':packet.data['context']['evidence'][0]['value'],
                        'unit':'CNY','source_time':None,'freshness':packet.freshness,
                        'available_time':packet.available_time.isoformat(),'evidence_refs':packet.evidence_refs})
                return {**base,'provider_calls':0,'replay_verified':items}
            raise ValueError('UNKNOWN_COMMAND')
    finally:
        await authority_engine.dispose()
        await acceptance_engine.dispose()


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('check','approve','capture','replay'))
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--approval',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:
        if args.command=='approve' and args.approval is None:raise ValueError('APPROVAL_FILE_REQUIRED')
        # Reserve the destination BEFORE any potentially consequential action.
        out=args.output.absolute()
        if any(p.is_symlink() for p in (out,*out.parents)) or out.parent.stat().st_mode & 0o077:
            raise ValueError('PRIVATE_OUTPUT_DIRECTORY_REQUIRED')
        fd=os.open(out,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w') as stream:
            try:
                result=asyncio.run(run(args))
            except Exception as exc:
                result={'status':'stopped','error_class':type(exc).__name__,'automatic_retry':False,
                        'model_calls':0,'production_enabled':False}
                stream.write(json.dumps(result)+'\n');stream.flush();os.fsync(stream.fileno())
                log.error('beta_source_operator_stopped class=%s',type(exc).__name__)
                return 1
            stream.write(json.dumps(result,ensure_ascii=False,indent=2)+'\n');stream.flush();os.fsync(stream.fileno())
        print(json.dumps({'status':'recorded','command':args.command,'output_sha256':hashlib.sha256(out.read_bytes()).hexdigest(),
                          'model_calls':0,'production_enabled':False}))
        return 0
    except Exception as exc:
        log.error('beta_source_operator_rejected class=%s',type(exc).__name__)
        return 1


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(name)s %(message)s')
    raise SystemExit(main())
