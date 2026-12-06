"""One paid execution domain on one host/shared volume, bound to one DB ledger.

The file is a fence and crash journal, not a second token balance. PostgreSQL
remains the quota authority. Cross-DB transfer is explicit and conserves charges.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import re
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Iterator
from uuid import UUID

from sqlalchemy import func, select, text

from app.core.config import settings
from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisRun
from app.services.full_report import phase_budget
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError

VERSION = 'single-paid-domain-v1'
LIMIT = 1_000_000


async def database_identity(sessions: Any) -> str:
    engine = sessions.kw['bind']
    url = engine.url
    async with sessions.begin() as db:
        row = (await db.execute(text('SELECT current_database(), current_schema(), current_user'))).one()
    # No password, URL or account string is returned/logged.
    return digest({'host':url.host, 'port':url.port, 'socket':url.query.get('host'),
                   'database':row[0], 'schema':row[1], 'database_role':row[2]})


def _private_regular(path: Path, *, limit: int = LIMIT) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ReviewError('ANALYSIS_AUTHORITY_PERMISSIONS_INVALID', 503)
        raw = source.read(limit+1)
    if len(raw)>limit:
        raise ReviewError('ANALYSIS_AUTHORITY_RESOURCE_BOUND', 503)
    return raw


@contextmanager
def locked(path: Path) -> Iterator[None]:
    parent = path.parent.resolve(strict=True)
    if parent != path.parent or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077:
        raise ReviewError('ANALYSIS_AUTHORITY_PERMISSIONS_INVALID', 503)
    fd = os.open(str(path)+'.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
            raise ReviewError('ANALYSIS_AUTHORITY_PERMISSIONS_INVALID', 503)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReviewError('ANALYSIS_PAID_DOMAIN_BUSY', 503) from None
        yield
    finally:
        os.close(fd)  # also releases on cancellation/process termination


def read_state(path: Path) -> dict[str, Any]:
    value = json.loads(_private_regular(path))
    if value.get('version')!=VERSION or digest({k:v for k,v in value.items() if k!='state_sha256'})!=value.get('state_sha256'):
        raise ReviewError('ANALYSIS_AUTHORITY_INTEGRITY_FAILURE', 503)
    history = [json.loads(line) for line in _private_regular(Path(str(path)+'.audit'),limit=16_000_000).splitlines()]
    previous = None
    for entry in history:
        if (entry.get('audit',{}).get('previous_state_sha256')!=previous
                or digest({k:v for k,v in entry.items() if k!='state_sha256'})!=entry.get('state_sha256')):
            raise ReviewError('ANALYSIS_AUTHORITY_AUDIT_CHAIN_INVALID',503)
        previous = entry['state_sha256']
    if previous!=value['state_sha256']:
        raise ReviewError('ANALYSIS_AUTHORITY_AUDIT_CHAIN_INVALID',503)
    return value


def write_state(path: Path, value: dict[str, Any], action: str) -> dict[str, Any]:
    payload = {k:v for k,v in value.items() if k!='state_sha256'}
    payload['audit'] = {'action':action, 'previous_state_sha256':value.get('state_sha256')}
    payload['state_sha256'] = digest(payload)
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    # Never replace the inode used for flock. A separate .lock remains stable.
    temporary = path.parent / (path.name+'.pending')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd,'wb') as target:
            target.write(raw); target.flush(); os.fsync(target.fileno())
        log_fd = os.open(str(path)+'.audit', os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(log_fd,'ab') as target:
            info=os.fstat(target.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise ReviewError('ANALYSIS_AUTHORITY_PERMISSIONS_INVALID',503)
            target.write(raw+b'\n');target.flush();os.fsync(target.fileno())
        os.replace(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)
    return payload


async def charged(sessions: Any, selected: dict[str, Any]) -> int:
    async with sessions.begin() as db:
        row = await db.get(FullAnalysisQuota, f"phase:{selected['id']}")
        value = row.tokens if row else selected['initial_charged_or_held']
        if value < selected['initial_charged_or_held'] or value > selected['cap']:
            raise ReviewError('ANALYSIS_PAID_DOMAIN_LEDGER_OUTSIDE_CAP',503)
        return value


async def initialize(path: Path, actor: UUID, *, sessions: Any, audit_sha256: str) -> dict[str, Any]:
    from app.services.full_report.analysis_store import require_developer
    selected=phase_budget.policy()
    if (selected is None or not settings.full_analysis_paid_domain_id or not (settings.gemini_api_key or '').strip()
            or not re.fullmatch(r'[a-f0-9]{64}',audit_sha256)):
        raise ReviewError('ANALYSIS_AUTHORITY_INITIALIZATION_INVALID',503)
    identity=await database_identity(sessions)
    async with sessions.begin() as db:
        await require_developer(db, actor)
        if await db.get(FullAnalysisQuota,f"phase:{selected['id']}") is not None:
            raise ReviewError('ANALYSIS_AUTHORITY_EXISTING_LEDGER_REQUIRES_RECONCILIATION',409)
    with locked(path):
        if path.exists() or Path(str(path)+'.audit').exists():
            raise ReviewError('ANALYSIS_AUTHORITY_ALREADY_EXISTS',409)
        value={'version':VERSION,'domain_id':settings.full_analysis_paid_domain_id,
               'database_identity_sha256':identity,'phase_policy':selected,
               'provider':'gemini','model':settings.gemini_model,
               'credential_fingerprint':hashlib.sha256((settings.gemini_api_key or '').strip().encode()).hexdigest()[:16],
               'historical_audit_sha256':audit_sha256,'charged_or_held':selected['initial_charged_or_held'],
               'pending':None,'halted':False,'handoffs':[],'scope':'one_host_shared_volume_only'}
        return write_state(path,value,'initialized')


class Lease:
    def __init__(self,path:Path,state:dict[str,Any],sessions:Any) -> None:
        self.path,self.state,self.sessions=path,state,sessions

    async def reserved(self,call_id:UUID) -> None:
        self.state={**self.state,'pending':{'reservation_id':str(call_id)},
                    'charged_or_held':await charged(self.sessions,self.state['phase_policy'])}
        self.state=write_state(self.path,self.state,'dispatch_intent_committed')
        async with self.sessions.begin() as db:
            call=await db.get(FullAnalysisModelCall,call_id)
            if call is None or call.status!='reserved':
                raise ReviewError('ANALYSIS_AUTHORITY_RESERVATION_NOT_PENDING',503)
            db.add(FullAnalysisEvent(run_id=call.run_id,generation=call.generation,
                kind='paid_domain_dispatch_intent',details={'reservation_id':str(call_id),
                    'domain_id':self.state['domain_id'],'authority_state_sha256':self.state['state_sha256'],
                    'database_identity_sha256':self.state['database_identity_sha256']}))

    async def settled(self,call_id:UUID, *, require_definite:bool=True) -> None:
        async with self.sessions.begin() as db:
            call=await db.get(FullAnalysisModelCall,call_id)
            definite = call is not None and (call.status=='retryable_rejection' or
                       (call.status=='succeeded' and type(call.used_tokens) is int and call.used_tokens>=0))
        self.state={**self.state,'charged_or_held':await charged(self.sessions,self.state['phase_policy']),
                    'halted':not definite,'pending':None if definite else self.state['pending']}
        self.state=write_state(self.path,self.state,'confirmed_outcome' if definite else 'unknown_outcome_stop')
        if not definite and require_definite:
            raise ReviewError('ANALYSIS_PROVIDER_USAGE_OR_OUTCOME_UNKNOWN_STOPPED',503)


@asynccontextmanager
async def dispatch_lease(run:FullAnalysisRun, *, sessions:Any) -> AsyncIterator[Lease]:
    if not settings.full_analysis_paid_execution_enabled:
        raise ReviewError('ANALYSIS_PAID_EXECUTION_DISABLED',503)
    selected=phase_budget.policy()
    if (selected is None or not settings.full_analysis_paid_authority_file
            or run.input_bundle.get('execution_limits',{}).get('phase_policy')!=selected):
        raise ReviewError('ANALYSIS_PAID_DOMAIN_REQUIRED',503)
    path=Path(settings.full_analysis_paid_authority_file)
    try:
        identity=await database_identity(sessions)
        with locked(path):
            state=read_state(path)
            if (state.get('domain_id')!=settings.full_analysis_paid_domain_id
                    or state.get('database_identity_sha256')!=identity
                    or state.get('phase_policy')!=selected
                    or state.get('provider')!=run.provider or state.get('model')!=run.model
                    or state.get('credential_fingerprint')!=hashlib.sha256((settings.gemini_api_key or '').strip().encode()).hexdigest()[:16]):
                raise ReviewError('ANALYSIS_PAID_DOMAIN_BINDING_MISMATCH',503)
            if state.get('halted') or state.get('pending'):
                raise ReviewError('ANALYSIS_PAID_DOMAIN_UNCERTAIN_STOP',503)
            if state.get('charged_or_held')!=await charged(sessions,selected):
                raise ReviewError('ANALYSIS_PAID_DOMAIN_LEDGER_CHANGED',503)
            yield Lease(path,state,sessions)
    except (OSError,ValueError,TypeError,KeyError):
        raise ReviewError('ANALYSIS_PAID_DOMAIN_UNAVAILABLE',503) from None


async def handoff(path: Path, source_actor: UUID, target_actor: UUID, *, source_sessions: Any,
                  target_sessions: Any, audit_sha256: str) -> dict[str, Any]:
    """Move the SAME fence, not a copy of remaining balance, with no in-flight work.

    Both stores are on the chosen single execution host/shared authority volume.
    The target must be empty for this phase and explicitly configured with the
    transferred charged/held baseline. No credentials or user data are copied.
    """
    from app.services.full_report.analysis_store import require_developer
    from app.models.full_report_analysis import FullAnalysisEvent
    if not re.fullmatch(r'[a-f0-9]{64}',audit_sha256):
        raise ReviewError('ANALYSIS_AUTHORITY_INITIALIZATION_INVALID',503)
    source_identity=await database_identity(source_sessions)
    target_identity=await database_identity(target_sessions)
    with locked(path):
        state=read_state(path)
        if state.get('database_identity_sha256')!=source_identity or source_identity==target_identity:
            raise ReviewError('ANALYSIS_PAID_DOMAIN_BINDING_MISMATCH',409)
        if state.get('pending') or state.get('halted'):
            raise ReviewError('ANALYSIS_PAID_DOMAIN_UNCERTAIN_STOP',409)
        for sessions,actor in ((source_sessions,source_actor),(target_sessions,target_actor)):
            async with sessions.begin() as db:
                await require_developer(db,actor)
                if await db.scalar(select(func.count()).select_from(FullAnalysisRun).where(
                        FullAnalysisRun.status.in_(['queued','running']))) or await db.scalar(
                        select(func.count()).select_from(FullAnalysisModelCall).where(
                            (FullAnalysisModelCall.status.in_(['reserved','uncertain'])) |
                            ((FullAnalysisModelCall.status=='succeeded') & FullAnalysisModelCall.used_tokens.is_(None)))):
                    raise ReviewError('ANALYSIS_HANDOFF_UNSETTLED_WORK',409)
        value=await charged(source_sessions,state['phase_policy'])
        if value!=state.get('charged_or_held'):
            raise ReviewError('ANALYSIS_PAID_DOMAIN_LEDGER_CHANGED',409)
        policy=phase_budget.policy()
        if (policy is None or policy['id']!=state['phase_policy']['id'] or policy['cap']!=state['phase_policy']['cap']
                or policy['initial_charged_or_held']!=value):
            raise ReviewError('ANALYSIS_HANDOFF_TARGET_BASELINE_MISMATCH',409)
        async with target_sessions.begin() as db:
            if await db.get(FullAnalysisQuota,f"phase:{policy['id']}") is not None or await db.scalar(
                    select(FullAnalysisEvent.id).where(FullAnalysisEvent.kind=='phase_budget_initialized',
                        FullAnalysisEvent.details['policy']['id'].astext==policy['id']).limit(1)):
                raise ReviewError('ANALYSIS_HANDOFF_TARGET_LEDGER_NOT_EMPTY',409)
        transfer={'source_database_identity_sha256':source_identity,'target_database_identity_sha256':target_identity,
                  'charged_or_held':value,'audit_sha256':audit_sha256,
                  'previous_authority_state_sha256':state['state_sha256']}
        state={**state,'database_identity_sha256':target_identity,'phase_policy':policy,
               'historical_audit_sha256':audit_sha256,'handoffs':state.get('handoffs',[])+[transfer]}
        return write_state(path,state,'ledger_domain_transferred_without_refund')
