"""PG admission foundation. No DB transaction is held across provider I/O.

Not a second mounted chat service: the release adapter must replace old dispatch
for a V2 turn, not execute both. The accepted worker/outbox remains an integration
task. Redis caching cannot replace this unique owner/key and request-hash fence.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from uuid import UUID, uuid4
from typing import Callable
from datetime import datetime

from .claims import RoutePlan
from .router import ConversationState

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure
from .contracts import ChatRequest
from .transactions import write_transaction


class PostgresAdmissionStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession],
                 planner: Callable[[ChatRequest, ConversationState, datetime], RoutePlan] | None = None) -> None:
        self._sessions = sessions
        self._planner = planner

    async def accept(self, owner: UUID, key: UUID, body: ChatRequest) -> UUID:
        canonical = json.dumps(body.model_dump(mode='json'), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        params = {'owner': owner, 'key': key, 'conversation': body.conversation_id,
                  'digest': digest, 'body': canonical, 'run': uuid4(),
                  'revision': body.expected_context_revision}
        async with write_transaction(self._sessions) as db:
            owned = await db.scalar(text("""SELECT id FROM public.chat_sessions
                WHERE id=:conversation AND user_id=:owner AND status<>'deleted'
                FOR NO KEY UPDATE"""), params)
            if owned is None:
                raise RuntimeFailure(404, 'CHAT_SESSION_NOT_AVAILABLE')
            previous = (await db.execute(text('''SELECT run_id, request_hash FROM ai_v2.turn_requests
                         WHERE owner_id=:owner AND idempotency_key=:key'''), params)).mappings().first()
            if previous:
                if not hmac.compare_digest(previous['request_hash'], digest):
                    raise RuntimeFailure(409, 'IDEMPOTENCY_PAYLOAD_CONFLICT')
                return previous['run_id']
            await db.execute(text('''INSERT INTO ai_v2.conversation_state(conversation_id,owner_id,expires_at)
                         VALUES(:conversation,:owner,clock_timestamp()+interval '30 minutes')
                         ON CONFLICT(conversation_id) DO NOTHING'''), params)
            current = (await db.execute(text('SELECT state,revision,expires_at FROM ai_v2.conversation_state WHERE conversation_id=:conversation'),params)).mappings().one()
            now = await db.scalar(text('SELECT clock_timestamp()'))
            plan = None
            if self._planner:
                previous = ConversationState(**{**current['state'],'revision':current['revision'],'expires_at':current['expires_at']})
                plan = self._planner(body,previous,now)
                if plan.context_revision != current['revision']+1:
                    raise RuntimeFailure(409,'CONTEXT_VERSION_CONFLICT')
            params['plan'] = json.dumps(plan.model_dump(mode='json')) if plan else None
            if plan:
                task=plan.tasks[0] if plan.tasks else None
                params['scope'],params['symbol']=plan.active_scope,plan.active_symbol
                params['state']=json.dumps({'active_symbol':plan.active_symbol,'active_scope':plan.active_scope,
                    'last_intent':task.intent if task else None,'horizon_count':task.horizon.count if task else None,
                    'horizon_basis':task.horizon.basis if task else 'trading_sessions',
                    'horizon_start':task.horizon.start if task else None,'horizon_end':task.horizon.end if task else None,
                    'direction':task.direction if task else None,'top_k':task.top_k if task else None})
            else:
                params['scope'],params['symbol'],params['state']='none',None,'{}'
            changed = await db.scalar(text('''UPDATE ai_v2.conversation_state SET revision=revision+1,
                         active_scope=:scope,active_symbol=:symbol,state=CAST(:state AS jsonb),expires_at=clock_timestamp()+interval '30 minutes' 
                         WHERE conversation_id=:conversation AND owner_id=:owner AND revision=:revision
                         RETURNING revision'''), params)
            if changed is None:
                raise RuntimeFailure(409, 'CONTEXT_VERSION_CONFLICT')
            inserted = await db.scalar(text('''INSERT INTO ai_v2.turn_requests
                  (run_id,owner_id,conversation_id,idempotency_key,request_hash,request_body,route_plan)
                  VALUES(:run,:owner,:conversation,:key,:digest,CAST(:body AS jsonb),CAST(:plan AS jsonb))
                  ON CONFLICT(owner_id,idempotency_key) DO NOTHING RETURNING run_id'''), params)
            if inserted is None:
                # Another conversation can race for the same owner/key. Roll
                # this transaction back, including the context revision update.
                raise RuntimeFailure(409, 'IDEMPOTENCY_PAYLOAD_CONFLICT')
            await db.execute(text('INSERT INTO ai_v2.dispatch_outbox(run_id) VALUES(:run)'), params)
            return inserted
