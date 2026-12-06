"""Durable 5-call isolated-trial authority. No production/channel activation.

Reservation totals never decrease. A lost response or unknown usage halts this
batch, across processes; no lease expiry or restart authorizes another send.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .contracts import StrictModel
from .transactions import write_transaction


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class TrialError(RuntimeError):
    def __init__(self, code: str, *, status_code: int | None = None, raw_response: dict | None = None) -> None:
        self.status_code = status_code
        self.raw_response = raw_response
        super().__init__(code)


class TrialPolicy(StrictModel):
    kind: Literal['isolated_gemini_trial.v1'] = 'isolated_gemini_trial.v1'
    batch_id: UUID
    owner_id: UUID
    project: str = Field(min_length=1, max_length=128)
    model: Literal['gemini-3.8-flash'] = 'gemini-3.8-flash'
    approval_ref: str = Field(min_length=1, max_length=200)
    approved_at: AwareDatetime
    expires_at: AwareDatetime
    max_calls: int = Field(ge=1, le=5)
    max_reserved_tokens: int = Field(ge=20000, le=100000)
    max_reserved_fen: int = Field(ge=200, le=1000)
    # Frozen upper conversion allowance, deliberately NOT a spot FX quote.
    cny_per_usd_ceiling: Literal['10'] = '10'
    input_usd_per_million: Literal['0.75'] = '0.75'
    output_usd_per_million: Literal['3.75'] = '3.75'
    pricing_source: Literal['https://aistudio.google.com/docs/pricing#gemini-3.8-flash'] = 'https://aistudio.google.com/docs/pricing#gemini-3.8-flash'
    pricing_valid_until: Literal['2026-12-31'] = '2026-12-31'
    environment: Literal['isolated'] = 'isolated'

    @model_validator(mode='after')
    def validity(self):
        if not 0 < (self.expires_at-self.approved_at).total_seconds() <= 86400:
            raise ValueError('TRIAL_EXPIRY_INVALID')
        return self


def provider_settlement(policy: TrialPolicy, raw: dict) -> dict:
    """One deterministic interpretation of usage for settlement AND replay.

    No invoice or live FX claim is made. Missing/invalid usage is unknown;
    neither a falsy total nor an absent component is converted to a zero total.
    """
    usage = raw.get('usageMetadata')
    if not isinstance(usage, dict):
        raise TrialError('TRIAL_USAGE_UNKNOWN')
    fields = {key:usage.get(key, 0) for key in (
        'promptTokenCount', 'candidatesTokenCount', 'thoughtsTokenCount', 'toolUsePromptTokenCount')}
    total = usage.get('totalTokenCount')
    if (type(total) is not int or total <= 0 or 'promptTokenCount' not in usage
            or any(type(value) is not int or value < 0 for value in fields.values())
            or sum(fields.values()) != total or fields['toolUsePromptTokenCount'] != 0):
        raise TrialError('TRIAL_USAGE_UNKNOWN')
    if (raw.get('modelVersion') != policy.model or not isinstance(raw.get('responseId'), str)
            or not raw['responseId']):
        raise TrialError('TRIAL_PROVIDER_IDENTITY_UNCONFIRMED')
    usd = (Decimal(fields['promptTokenCount']) * Decimal(policy.input_usd_per_million)
           + Decimal(fields['candidatesTokenCount'] + fields['thoughtsTokenCount'])
           * Decimal(policy.output_usd_per_million)) / Decimal(1000000)
    upper_fen = int((usd * Decimal(policy.cny_per_usd_ceiling) * 100).to_integral_value(rounding=ROUND_CEILING))
    return {'provider_usage':usage, 'priced_usd':str(usd),
            'conversion_ceiling_cny_per_usd':policy.cny_per_usd_ceiling,
            'accounting_ceiling_fen':upper_fen, 'invoice_confirmed':False}


class _TrialLedgerCore:
    """Shared accounting transitions; public adapters must enforce deployment scope."""

    async def _reserve_context(self, db: AsyncSession, owner: UUID, run: UUID,
                               wire: dict, output_limit: int) -> None:
        """Target case binding is checked inside the reservation transaction."""

    async def install_policy(self) -> None:
        """Explicit isolated operator step; never called by generate/replay."""
        value = self.policy.model_dump(mode='json')
        async with write_transaction(self.sessions) as db:
            await db.execute(text('''INSERT INTO ai_v2.trial_policies(id,owner_id,policy,policy_sha256)
                VALUES(:id,:owner,CAST(:p AS jsonb),:h) ON CONFLICT DO NOTHING'''),
                {'id':self.policy.batch_id,'owner':self.policy.owner_id,'p':canonical(value),'h':digest(value)})
            stored = (await db.execute(text('SELECT * FROM ai_v2.trial_policies WHERE id=:id'), {'id':self.policy.batch_id})).mappings().one()
            if stored['policy'] != value or stored['policy_sha256'] != digest(value):
                raise TrialError('TRIAL_POLICY_CONFLICT')
            for bucket in ('account','batch','global'):
                await db.execute(text('INSERT INTO ai_v2.trial_usage(policy_id,bucket) VALUES(:id,:b) ON CONFLICT DO NOTHING'),
                                 {'id':self.policy.batch_id,'b':bucket})

    async def _policy(self, db: AsyncSession, *, require_active: bool = True):
        row = (await db.execute(text('SELECT * FROM ai_v2.trial_policies WHERE id=:id FOR UPDATE'),
                                {'id':self.policy.batch_id})).mappings().first()
        expected = self.policy.model_dump(mode='json')
        if not row or row['policy'] != expected or row['policy_sha256'] != digest(expected):
            raise TrialError('TRIAL_POLICY_NOT_CONFIRMED')
        if require_active:
            now = await db.scalar(text('SELECT clock_timestamp()'))
            if row['halted'] or not self.policy.approved_at <= now < self.policy.expires_at or now.date().isoformat() > self.policy.pricing_valid_until:
                raise TrialError('TRIAL_PAUSED_OR_EXPIRED')
        return row

    async def reserve(self, owner: UUID, run: UUID, wire: dict, output_limit: int) -> dict:
        if owner != self.policy.owner_id or not 256 <= output_limit <= 2048:
            raise TrialError('TRIAL_OWNER_OR_OUTPUT_INVALID')
        if len(canonical(wire).encode()) > 16000:
            raise TrialError('TRIAL_REQUEST_BYTES_LIMIT')
        request_hash = digest(wire)
        async with write_transaction(self.sessions) as db:
            # One stable lock order: policy -> usage buckets -> call. No network.
            await self._policy(db, require_active=False)
            await self._reserve_context(db,owner,run,wire,output_limit)
            owned = await db.scalar(text('''SELECT t.run_id FROM ai_v2.turn_requests t
                JOIN public.chat_sessions s ON s.id=t.conversation_id
                WHERE t.run_id=:run AND t.owner_id=:owner AND s.user_id=:owner AND s.status<>'deleted' '''), {'run':run,'owner':owner})
            if owned is None:
                raise TrialError('TRIAL_TURN_OWNER_MISMATCH')
            old = (await db.execute(text('SELECT * FROM ai_v2.trial_calls WHERE run_id=:run'), {'run':run})).mappings().first()
            if old:
                if old['request_sha256'] != request_hash or old['policy_id'] != self.policy.batch_id or old['owner_id'] != owner:
                    raise TrialError('TRIAL_REPLAY_INPUT_CHANGED')
                if old['status'] != 'settled' or old['raw_response'] is None or digest(old['raw_response']) != old['raw_sha256']:
                    raise TrialError('TRIAL_EXISTING_CALL_NO_RESEND')
                return dict(old)
            await self._policy(db)
            pending = await db.scalar(text("SELECT count(*) FROM ai_v2.trial_calls WHERE policy_id=:id AND status IN ('reserved','counting','dispatched','unknown_hold')"), {'id':self.policy.batch_id})
            if pending:
                raise TrialError('TRIAL_SINGLE_EXECUTION_DOMAIN_BUSY')
            for bucket in ('account','batch','global'):
                changed = await db.scalar(text('''UPDATE ai_v2.trial_usage SET calls=calls+1,tokens=tokens+20000,cost_fen=cost_fen+200
                    WHERE policy_id=:id AND bucket=:b AND calls+1<=:calls AND tokens+20000<=:tokens AND cost_fen+200<=:cost
                    RETURNING bucket'''), {'id':self.policy.batch_id,'b':bucket,'calls':self.policy.max_calls,
                    'tokens':self.policy.max_reserved_tokens,'cost':self.policy.max_reserved_fen})
                if changed is None:
                    raise TrialError('TRIAL_BUDGET_EXCEEDED')
            call_id = uuid4()
            await db.execute(text('''INSERT INTO ai_v2.trial_calls
                (call_id,policy_id,run_id,owner_id,request_sha256,wire_request,reserved_tokens,reserved_fen,output_limit,status)
                VALUES(:id,:p,:run,:owner,:h,CAST(:wire AS jsonb),20000,200,:limit,'reserved')'''),
                {'id':call_id,'p':self.policy.batch_id,'run':run,'owner':owner,'h':request_hash,'wire':canonical(wire),'limit':output_limit})
            await db.execute(text('''INSERT INTO ai_v2.model_call_reservations
                (call_id,run_id,call_number,status,input_tokens,output_reserved,request_hash,budget_reservation_id)
                VALUES(:id,:run,1,'reserved',:input,:output,:h,:id)'''),
                {'id':call_id,'run':run,'input':20000-output_limit,'output':output_limit,'h':request_hash})
        return {'call_id':call_id,'status':'reserved'}

    async def advance(self, call: UUID, stage: Literal['counting','dispatched'], *, counted_input: int | None = None) -> None:
        async with write_transaction(self.sessions) as db:
            await self._policy(db)
            before = 'reserved' if stage=='counting' else 'counting'
            if stage == 'dispatched' and (type(counted_input) is not int or not 0<counted_input<=15000):
                raise TrialError('TRIAL_COUNT_EXCEEDS_BOUND')
            updated = await db.scalar(text('''UPDATE ai_v2.trial_calls SET status=:stage,counted_input=:count,
                dispatched_at=CASE WHEN :stage='dispatched' THEN clock_timestamp() ELSE dispatched_at END
                WHERE call_id=:id AND policy_id=:p AND status=:before RETURNING call_id'''),
                {'id':call,'p':self.policy.batch_id,'stage':stage,'count':counted_input,'before':before})
            if updated is None:
                raise TrialError('TRIAL_DISPATCH_FENCE_REJECTED')
            if stage=='dispatched':
                await db.execute(text("UPDATE ai_v2.model_call_reservations SET status='dispatched' WHERE call_id=:id AND status='reserved'"), {'id':call})

    async def halt(self, call: UUID, code: str, *, before_generation: bool = False, raw: dict | None = None) -> None:
        if not code.replace('_','').isalnum() or len(code)>80:
            code = 'TRIAL_UNKNOWN_ERROR'
        async with write_transaction(self.sessions) as db:
            await self._policy(db, require_active=False)
            await db.execute(text('UPDATE ai_v2.trial_policies SET halted=true,halt_reason=:code WHERE id=:id'), {'id':self.policy.batch_id,'code':code})
            await db.execute(text('''UPDATE ai_v2.trial_calls SET
                status=CASE WHEN status='dispatched' THEN 'unknown_hold' ELSE :state END,error_code=:code,
                raw_response=CAST(:raw AS jsonb),raw_sha256=:hash
                WHERE call_id=:id AND policy_id=:p AND status IN ('reserved','counting','dispatched')'''),
                {'id':call,'p':self.policy.batch_id,'state':'rejected' if before_generation else 'unknown_hold','code':code,
                 'raw':canonical(raw) if raw is not None else None,'hash':digest(raw) if raw is not None else None})
            await db.execute(text("UPDATE ai_v2.model_call_reservations SET status='unknown_hold' WHERE call_id=:id AND status IN ('reserved','dispatched')"), {'id':call})

    async def settle(self, call: UUID, raw: dict) -> dict:
        settled = provider_settlement(self.policy, raw)
        usage, upper_fen = settled['provider_usage'], settled['accounting_ceiling_fen']
        total = usage['totalTokenCount']
        async with write_transaction(self.sessions) as db:
            await self._policy(db, require_active=False)
            row = (await db.execute(text('SELECT * FROM ai_v2.trial_calls WHERE call_id=:id AND policy_id=:p FOR UPDATE'),
                                    {'id':call,'p':self.policy.batch_id})).mappings().one()
            if row['status']!='dispatched':
                raise TrialError('TRIAL_SETTLE_FENCE_REJECTED')
            if (total>row['reserved_tokens'] or upper_fen>row['reserved_fen']
                    or usage.get('candidatesTokenCount',0)+usage.get('thoughtsTokenCount',0)>row['output_limit']):
                raise TrialError('TRIAL_USAGE_EXCEEDS_RESERVATION')
            await db.execute(text('''UPDATE ai_v2.trial_calls SET status='settled',raw_response=CAST(:raw AS jsonb),raw_sha256=:h,
                usage=CAST(:usage AS jsonb),settled_at=clock_timestamp() WHERE call_id=:id'''),
                {'id':call,'raw':canonical(raw),'h':digest(raw),'usage':canonical(settled)})
            linked = await db.scalar(text('''UPDATE ai_v2.model_call_reservations
                SET status='settled',actual_tokens=:total
                WHERE call_id=:id AND status='dispatched' AND actual_tokens IS NULL
                  AND run_id=:run AND call_number=1 AND request_hash=:hash
                  AND budget_reservation_id=:id AND input_tokens=:input AND output_reserved=:output
                RETURNING call_id'''), {'id':call,'total':total,'run':row['run_id'],
                    'hash':row['request_sha256'],'input':row['reserved_tokens']-row['output_limit'],
                    'output':row['output_limit']})
            if linked is None:
                raise TrialError('TRIAL_USAGE_LINK_SETTLEMENT_REJECTED')
        return settled


class TrialBudget(_TrialLedgerCore):
    def __init__(self, sessions: async_sessionmaker[AsyncSession], policy: TrialPolicy) -> None:
        url = sessions.kw['bind'].url
        socket = str(url.query.get('host', ''))
        if not ((url.host == '127.0.0.1' and url.database in {'v2_test','v2_acceptance'})
                or (not url.host and socket.startswith('/private/tmp/panxiao-ai-v2-pg.'))):
            raise TrialError('ISOLATED_DATABASE_REQUIRED')
        self.sessions, self.policy = sessions, policy

