"""One newly approved target-domain trial, never a transfer of local allowance."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .contracts import StrictModel
from .trial_budget import TrialPolicy, TrialError, _TrialLedgerCore, canonical, digest
from .transactions import write_transaction

HASH=r'^[a-f0-9]{64}$'


class TargetTrialBinding(StrictModel):
    kind: Literal['r3_target_trial_binding.v1'] = 'r3_target_trial_binding.v1'
    deployment_id: UUID = Field(strict=False)
    database_name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,62}$')
    database_witness_sha256: str = Field(pattern=HASH)
    runtime_role: str = Field(pattern=r'^pxr3_[a-z0-9_]{1,48}$')
    conversation_id: UUID = Field(strict=False)
    idempotency_key: UUID = Field(strict=False)
    turn_request_sha256: str = Field(pattern=HASH)
    snapshot_id: UUID = Field(strict=False)
    capture_id: UUID = Field(strict=False)
    source_packet_sha256: str = Field(pattern=HASH)
    source_use_review_ref: str = Field(pattern=HASH)
    external_model_use_ref: str = Field(pattern=HASH)
    wire_sha256: str = Field(pattern=HASH)
    system_prompt_sha256: str = Field(pattern=HASH)
    executor_sha256: str = Field(pattern=HASH)
    image_sha256: str = Field(pattern=HASH)


class TargetTrialPolicy(TrialPolicy):
    kind: Literal['r3_target_single_trial.v1'] = 'r3_target_single_trial.v1'
    max_calls: Literal[1] = 1
    max_reserved_tokens: Literal[20000] = 20000
    max_reserved_fen: Literal[200] = 200
    binding_sha256: str = Field(pattern=HASH)
    credential_sha256: str = Field(pattern=HASH)
    old_trial_evidence_ref: str = Field(pattern=HASH)
    old_allowance_transferred: Literal[False] = False


async def database_witness(db: AsyncSession) -> str:
    row=(await db.execute(text('SELECT * FROM ai_v2.target_trial_identity()'))).mappings().one()
    return digest(dict(row))


class TargetTrialBudget(_TrialLedgerCore):
    def __init__(self, sessions: async_sessionmaker[AsyncSession], policy: TargetTrialPolicy,
                 binding: TargetTrialBinding) -> None:
        if not isinstance(policy,TargetTrialPolicy) or policy.binding_sha256 != digest(binding.model_dump(mode='json')):
            raise TrialError('TARGET_BUDGET_BINDING_REQUIRED')
        self.sessions,self.policy,self.binding=sessions,policy,binding

    async def install_policy(self) -> None:
        raise TrialError('TARGET_POLICY_OPERATOR_INSTALL_REQUIRED')

    async def _witness(self, db: AsyncSession) -> None:
        actual=(await db.execute(text('''SELECT current_user AS role,session_user AS authenticated_role,current_database() AS db,
            r.rolsuper,r.rolcreatedb,r.rolcreaterole,r.rolbypassrls FROM pg_roles r WHERE r.rolname=current_user'''))).mappings().one()
        if (actual['role']!=self.binding.runtime_role or actual['authenticated_role']!=self.binding.runtime_role
                or actual['db']!=self.binding.database_name
                or any(actual[k] for k in ('rolsuper','rolcreatedb','rolcreaterole','rolbypassrls'))
                or await database_witness(db)!=self.binding.database_witness_sha256):
            raise TrialError('TARGET_DATABASE_OR_RUNTIME_ROLE_MISMATCH')
        for schema in ('public','ai_v2'):
            if await db.scalar(text('SELECT has_schema_privilege(current_user,:schema,\'CREATE\')'),{'schema':schema}):
                raise TrialError('TARGET_RUNTIME_HAS_DDL_PRIVILEGE')
        if await db.scalar(text("SELECT has_table_privilege(current_user,'ai_v2.trial_policies','INSERT')")):
            raise TrialError('TARGET_RUNTIME_CAN_INSTALL_POLICY')
        protected = await db.scalar(text('''SELECT EXISTS (
            SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
            JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE t.tgrelid='ai_v2.model_call_reservations'::regclass
              AND t.tgname='target_model_link_fence' AND t.tgenabled IN ('O','A')
              AND n.nspname='ai_v2' AND p.proname='target_model_link_transition')'''))
        if not protected:
            raise TrialError('TARGET_USAGE_LINK_PROTECTION_REQUIRED')
        domain=(await db.execute(text('SELECT * FROM ai_v2.target_model_domain'))).mappings().all()
        if (len(domain)!=1 or str(domain[0]['deployment_id'])!=str(self.binding.deployment_id)
                or domain[0]['policy_id']!=self.policy.batch_id
                or domain[0]['binding_sha256']!=self.policy.binding_sha256
                or domain[0]['policy_sha256']!=digest(self.policy.model_dump(mode='json'))):
            raise TrialError('TARGET_AUTHORITY_DOMAIN_MISMATCH')

    async def _policy(self, db: AsyncSession, *, require_active: bool=True):
        await self._witness(db)
        return await super()._policy(db,require_active=require_active)

    async def _reserve_context(self, db: AsyncSession, owner: UUID, run: UUID,
                               wire: dict, output_limit: int) -> None:
        if digest(wire)!=self.binding.wire_sha256:
            raise TrialError('TARGET_WIRE_CHANGED')
        row=(await db.execute(text('''SELECT owner_id,conversation_id,idempotency_key,request_hash
            FROM ai_v2.turn_requests WHERE run_id=:run FOR NO KEY UPDATE'''),{'run':run})).mappings().first()
        if (row is None or row['owner_id']!=owner or row['conversation_id']!=self.binding.conversation_id
                or row['idempotency_key']!=self.binding.idempotency_key
                or row['request_hash']!=self.binding.turn_request_sha256):
            raise TrialError('TARGET_TURN_NOT_APPROVED')


async def install_target_policy(
    sessions: async_sessionmaker[AsyncSession], policy: TargetTrialPolicy,
    binding: TargetTrialBinding, approval: dict,
) -> None:
    """Operator-only provisioning after exact approval. No startup execution."""
    expected=policy.model_dump(mode='json')
    if (approval.get('approved') is not True or approval.get('kind')!='r3_target_budget_approval.v1'
            or approval.get('policy_sha256')!=digest(expected)
            or approval.get('binding_sha256')!=digest(binding.model_dump(mode='json'))
            or policy.binding_sha256!=digest(binding.model_dump(mode='json'))
            or approval.get('approval_ref')!=policy.approval_ref):
        raise TrialError('TARGET_EXACT_NEW_BUDGET_APPROVAL_REQUIRED')
    async with write_transaction(sessions) as db:
        # The singleton covers this one-off target execution domain. A second
        # policy cannot reset its account/batch/global counters or reuse consent.
        await db.execute(text('SELECT pg_advisory_xact_lock(836482317)'))
        if await database_witness(db)!=binding.database_witness_sha256:
            raise TrialError('TARGET_DATABASE_WITNESS_CHANGED')
        if await db.scalar(text('SELECT current_database()'))!=binding.database_name:
            raise TrialError('TARGET_DATABASE_WITNESS_CHANGED')
        existing=(await db.execute(text('SELECT * FROM ai_v2.target_model_domain'))).mappings().first()
        if existing:
            if (existing['policy_id']!=policy.batch_id or existing['policy_sha256']!=digest(expected)
                    or existing['binding_sha256']!=policy.binding_sha256):
                raise TrialError('TARGET_DOMAIN_ALREADY_BOUND')
            return
        now=await db.scalar(text('SELECT clock_timestamp()'))
        if not policy.approved_at<=now<policy.expires_at:
            raise TrialError('TARGET_APPROVAL_NOT_CURRENT')
        if await db.scalar(text('SELECT count(*) FROM ai_v2.trial_policies')):
            raise TrialError('TARGET_REQUIRES_NEW_EXPLICIT_AUTHORITY_NO_OLD_COPY')
        await db.execute(text('''INSERT INTO ai_v2.trial_policies(id,owner_id,policy,policy_sha256)
             VALUES(:id,:owner,CAST(:p AS jsonb),:h)'''),{'id':policy.batch_id,'owner':policy.owner_id,'p':canonical(expected),'h':digest(expected)})
        for bucket in ('account','batch','global'):
            await db.execute(text('INSERT INTO ai_v2.trial_usage(policy_id,bucket) VALUES(:id,:bucket)'),{'id':policy.batch_id,'bucket':bucket})
        await db.execute(text('''INSERT INTO ai_v2.target_model_domain(singleton,deployment_id,policy_id,policy_sha256,binding_sha256)
            VALUES(true,:deployment,:policy,:ph,:bh)'''),{'deployment':binding.deployment_id,'policy':policy.batch_id,'ph':digest(expected),'bh':policy.binding_sha256})
