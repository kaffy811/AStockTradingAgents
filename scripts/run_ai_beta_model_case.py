"""Explicit one-case private R3 operator. Never provisions or renews a budget.

check is read-only and sends no requests; execute requires an installed, exactly
approved policy; replay only reads the previously committed case. Configuration,
credentials, source values and model receipts remain server-private.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'scripts'))

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from run_ai_beta_source import private_read, verify_executor
from app.ai_engine_v2.beta_source_store import BetaCaptureStore
from app.ai_engine_v2.beta_source_tasks import FiniteTaskLedger, SourceTaskManifest
from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.model_use import ExternalModelUseGate, restricted_close_request
from app.ai_engine_v2.private_model_application import build_private_model_source_slice
from app.ai_engine_v2.target_trial import TargetTrialBinding, TargetTrialBudget, TargetTrialPolicy
from app.ai_engine_v2.trial_budget import TrialError, digest
from app.services.industry_source_archive import PrivateSourceArchive

log = logging.getLogger('private_model_case')


async def check_or_run(command: str, config_path: Path) -> dict:
    if command not in {'check','execute','replay'}:
        raise ValueError('R3_OPERATOR_COMMAND_INVALID')
    config = json.loads(private_read(config_path))
    if (config.get('kind') != 'private_single_model_case.v1'
            or config.get('environment') != 'private_isolation'):
        raise ValueError('PRIVATE_R3_CONFIGURATION_REQUIRED')
    verify_executor(config)
    frozen = json.loads(private_read(Path(config['executor_manifest'])))
    if 'scripts/run_ai_beta_model_case.py' not in frozen['files']:
        raise ValueError('R3_OPERATOR_NOT_FROZEN')
    binding = TargetTrialBinding.model_validate_json(private_read(Path(config['binding'])))
    policy = TargetTrialPolicy.model_validate_json(private_read(Path(config['policy'])))
    body = ChatRequest.model_validate_json(private_read(Path(config['request'])))
    manifest = SourceTaskManifest.model_validate_json(private_read(Path(config['source_manifest'])))
    if (binding.executor_sha256 != config['executor_sha256']
            or manifest.sha256 != config['source_manifest_sha256']
            or manifest.profile.version != 'r2-' + config['source_executor_sha256'][:24]
            or manifest.owner_id != policy.owner_id
            or digest(body.model_dump(mode='json')) != binding.turn_request_sha256
            or os.environ.get('PANXIAO_R3_HOST_IMAGE_SHA256') != binding.image_sha256):
        raise ValueError('FROZEN_R3_EXECUTION_OBJECT_CHANGED')
    # No token is loaded: this reader cannot request a new source permit.
    authority = create_async_engine(os.environ[config['source_reader_database_env']],
                                   pool_size=1, max_overflow=0, hide_parameters=True)
    target = create_async_engine(os.environ[config['model_database_env']],
                                pool_size=2, max_overflow=0, hide_parameters=True)
    try:
        authority_sessions = async_sessionmaker(authority, expire_on_commit=False)
        sessions = async_sessionmaker(target, expire_on_commit=False)
        async with authority_sessions() as db, db.begin():
            await db.execute(text('SET TRANSACTION READ ONLY'))
            role = (await db.execute(text('''SELECT r.rolsuper,r.rolcreatedb,
                r.rolcreaterole,r.rolbypassrls,current_database() AS db
                FROM pg_roles r WHERE r.rolname=current_user'''))).mappings().one()
            if (any(role[k] for k in ('rolsuper','rolcreatedb','rolcreaterole','rolbypassrls'))
                    or role['db'] == binding.database_name
                    or await db.scalar(text("SELECT has_table_privilege(current_user,'provider_requests','INSERT')"))):
                raise ValueError('RESTRICTED_DISTINCT_SOURCE_READER_REQUIRED')
        with PrivateSourceArchive(Path(config['archive_root']),
                                  private_read(Path(config['archive_key_file']), 256)) as archive:
            store = BetaCaptureStore(sessions, FiniteTaskLedger(authority_sessions, manifest, ''), archive)
            budget = TargetTrialBudget(sessions, policy, binding)
            gate = ExternalModelUseGate(archive, binding.external_model_use_ref)

            async def internal_owner() -> UUID:
                # In-process ASGI validation only. This is NOT Google login.
                return policy.owner_id

            app = build_private_model_source_slice(store, internal_owner, budget=budget,
                use_gate=gate, api_key=os.environ[config['gemini_key_env']])
            async with sessions() as db, db.begin():
                await budget._policy(db, require_active=command != 'replay')
                packet = await app.runtime._packet(db, binding.snapshot_id)
                existing = await db.scalar(text('''SELECT run_id FROM ai_v2.turn_requests
                    WHERE owner_id=:owner AND idempotency_key=:key'''),
                    {'owner':policy.owner_id, 'key':binding.idempotency_key})
            await app.packets.verify(policy.owner_id, packet)
            if digest(packet.model_dump(mode='json')) != binding.source_packet_sha256:
                raise ValueError('FROZEN_SOURCE_PACKET_CHANGED')
            if command != 'replay':
                wire = app.runtime.model.wire_request(
                    restricted_close_request(packet.data['context'], packet.data['templates']), 2048)
                await app.runtime.model._authorize_request(policy.owner_id, existing or UUID(int=0), wire)
            base = {'kind':'r3_private_case_receipt.v1', 'command':command,
                    'binding_sha256':policy.binding_sha256, 'executor_sha256':binding.executor_sha256,
                    'provider_calls':0, 'production_enabled':False, 'website_display':False}
            if command == 'check':
                return {**base, 'check_only':True, 'model_network_calls':0, 'writes':0}
            if command == 'replay':
                if existing is None:
                    raise ValueError('NO_COMMITTED_CASE_TO_REPLAY')
                run = existing
            else:
                run = await app.runtime.accept(policy.owner_id, binding.idempotency_key, body)
                await app.runtime.process(run)
            # All interfaces are read from the same committed result. No Google
            # or supplier work can be initiated by GET/evidence/event replay.
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),
                                         base_url='http://private-r3.invalid') as client:
                prefix = '/api/v2/chat/runs/' + str(run)
                state = await client.get(prefix)
                evidence = await client.get(prefix + '/evidence')
                events = await client.get(prefix + '/events')
            if any(response.status_code != 200 for response in (state,evidence,events)):
                raise ValueError('R3_COMMITTED_INTERFACE_CHECK_FAILED')
            status = state.json()
            if status['execution_status'] != 'succeeded' or status['result'] is None:
                raise ValueError('R3_NO_COMMITTED_ANSWER')
            saved_event = None
            done_event = None
            for event in events.text.split('\n\n'):
                fields = dict(line.split(': ',1) for line in event.splitlines() if ': ' in line)
                if fields.get('event') == 'answer_committed':
                    saved_event = json.loads(fields['data'])
                elif fields.get('event') == 'done':
                    done_event = json.loads(fields['data'])
            if (saved_event != status['result'] or done_event is None
                    or done_event.get('answer_id') != status['answer_id']):
                raise ValueError('R3_JSON_SSE_ANSWER_MISMATCH')
            async with sessions() as db:
                call = (await db.execute(text('''SELECT status,request_sha256,raw_sha256,usage
                    FROM ai_v2.trial_calls WHERE run_id=:run'''), {'run':run})).mappings().one()
            return {**base, 'run_id':str(run), 'answer_id':status['answer_id'],
                    'model_status':status['model_status'], 'answer_completeness':status['answer_completeness'],
                    'freshness':status['result']['freshness'], 'receipt_state':call['status'],
                    'request_sha256':call['request_sha256'], 'raw_sha256':call['raw_sha256'],
                    'usage_known':call['usage'] is not None, 'interfaces_verified':True,
                    'live_network_requires_independent_review':True,
                    'model_case_checks_passed':status['model_status'] == 'enabled' and call['status'] == 'settled'}
    finally:
        await target.dispose()
        await authority.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check','execute','replay'))
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        out = args.output.absolute()
        if any(p.is_symlink() for p in (out,*out.parents)) or out.parent.stat().st_mode & 0o077:
            raise ValueError('PRIVATE_OUTPUT_DIRECTORY_REQUIRED')
        fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as stream:
            try:
                result = asyncio.run(check_or_run(args.command, args.config))
            except Exception as exc:
                # Do not print exception/DSN/provider bodies. Unknown sends are
                # deliberately not reported as zero; durable ledger is authority.
                result = {'status':'stopped', 'error_class':type(exc).__name__,
                          'automatic_retry':False, 'production_enabled':False,
                          'model_network_calls':0 if args.command == 'check' else 'inspect_ledger'}
                stream.write(json.dumps(result)+'\n')
                stream.flush()
                os.fsync(stream.fileno())
                log.error('private_model_case_stopped class=%s', type(exc).__name__)
                return 1
            stream.write(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps({'status':'recorded', 'command':args.command,
                          'receipt_sha256':hashlib.sha256(out.read_bytes()).hexdigest()}))
        return 0 if result.get('model_case_checks_passed', args.command == 'check') else 2
    except Exception as exc:
        log.error('private_model_case_rejected class=%s', type(exc).__name__)
        return 1


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    raise SystemExit(main())
