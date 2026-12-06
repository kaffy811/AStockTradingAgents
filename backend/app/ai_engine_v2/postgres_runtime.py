"""Zero-model quote slice: PG claim -> verified template -> atomic commit/replay.

Not mounted in the application. No SDK/provider/budget imports. A production
publisher remains responsible for source/entitlement/archive admission; this
runtime verifies the published packet and saved answer hashes, not vendor truth.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from collections.abc import AsyncIterator
import hashlib
import hmac
import json
import os
from typing import Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure
from .claims import AnswerEnvelope, EvidenceContext, RoutePlan, Target
from .contracts import ChatRequest, StandardDataPacket
from .delivery_contract import DELIVERY_ERROR, quote_delivery_fields, validate_quote_delivery
from . import local_responses
from .renderer import TrustedFacts, pure_template_fallback
from .router import ConversationState, MasterIndex, l1_route
from .streaming import CommittedEvent
from .transactions import write_transaction
from .turn_store import PostgresAdmissionStore

class VerifiedPacketSource(Protocol):
    def validate_row(self, stored: dict, packet: StandardDataPacket[dict]) -> None: ...
    async def verify(self, owner: UUID, packet: StandardDataPacket[dict]) -> None: ...


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class PostgresTemplateRuntime:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], master: MasterIndex,
                 *, allow_fixtures: bool = False, source_packets: VerifiedPacketSource | None = None) -> None:
        self.sessions, self.master = sessions, master
        if allow_fixtures:
            url = sessions.kw['bind'].url
            local_socket = not url.host and str(url.query.get('host','')).startswith('/private/tmp/panxiao-ai-v2-pg.')
            ci_database = url.host == '127.0.0.1' and url.port == 55431 and url.database == 'v2_test'
            if not (local_socket or ci_database):
                raise ValueError('FIXTURES_REQUIRE_ISOLATED_DATABASE')
        self.allow_fixtures = allow_fixtures
        self.source_packets = source_packets
        self.admission = PostgresAdmissionStore(sessions, planner=self._plan)

    def _plan(self, body: ChatRequest, previous: ConversationState, now) -> RoutePlan:
        page = body.page_context
        attached = None
        if page and page.explicitly_attached and page.entity_id in self.master.entities:
            entity = self.master.entities[page.entity_id]
            attached = Target(kind=entity.kind,id=entity.entity_id,label=entity.name)
        return l1_route(body.query,self.master,previous,now=now,attached_target=attached)

    async def accept(self, owner: UUID, key: UUID, body: ChatRequest) -> UUID:
        return await self.admission.accept(owner,key,body)

    @asynccontextmanager
    async def _read_snapshot(self) -> AsyncIterator[AsyncSession]:
        """Read one coherent commit without locking writers or holding a stream open.

        Isolation is transaction-local: pooled connections retain their default.
        Callers must materialize rows and leave this scope before yielding or
        waiting for another poll. Exceptions/cancellation roll back and release
        the connection through the session/transaction context managers.
        """
        async with asyncio.timeout(3), self.sessions() as db:
            async with db.begin():
                await db.execute(text(
                    'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'
                ))
                yield db

    async def _owned(self, db: AsyncSession, owner: UUID, run: UUID):
        row = (await db.execute(text('''SELECT t.* FROM ai_v2.turn_requests t
            JOIN public.chat_sessions s ON s.id=t.conversation_id
            WHERE t.run_id=:run AND t.owner_id=:owner AND s.user_id=:owner AND s.status<>'deleted' '''),
            {'run':run,'owner':owner})).mappings().first()
        if row is None:
            raise RuntimeFailure(404,'CHAT_TURN_NOT_AVAILABLE')
        return row

    async def _packet(self, db: AsyncSession, snapshot: UUID) -> StandardDataPacket[dict]:
        row = (await db.execute(text('SELECT * FROM ai_v2.data_snapshots WHERE snapshot_id=:id'),{'id':snapshot})).mappings().first()
        if row is None or not hmac.compare_digest(digest(row['packet']),row['packet_sha256']):
            raise RuntimeFailure(503,'SNAPSHOT_INTEGRITY_FAILURE')
        packet = StandardDataPacket[dict].model_validate_json(canonical(row['packet']))
        if str(packet.snapshot_id) != str(snapshot) or packet.entity_id != row['entity_id'] or packet.data is None:
            raise RuntimeFailure(503,'SNAPSHOT_BINDING_FAILURE')
        if row['admission_ref'].startswith('fixture:') and not self.allow_fixtures:
            raise RuntimeFailure(503,'FIXTURE_NOT_ALLOWED')
        if local_responses.is_local(packet):
            local_responses.validate_row(dict(row), packet)
            return packet
        context = EvidenceContext.model_validate(packet.data['context'])
        if not context.fixture_only:
            if self.source_packets is None:
                raise RuntimeFailure(503, 'FORMAL_QUOTE_SOURCE_REQUIRED')
            self.source_packets.validate_row(dict(row), packet)
        return packet

    async def _verify_replay_source(self, owner: UUID, archive: dict | None) -> None:
        """Re-admit originals only after the coherent answer read released DB."""
        if archive is not None and archive.get('profile') == local_responses.PROFILE:
            return
        if archive is not None and not archive['context']['fixture_only']:
            if self.source_packets is None or 'source_packet' not in archive:
                raise RuntimeFailure(503, 'FORMAL_QUOTE_SOURCE_REQUIRED')
            packet = StandardDataPacket[dict].model_validate_json(canonical(archive['source_packet']))
            await self.source_packets.verify(owner, packet)

    async def _claim(self, run: UUID, token: UUID, *, worker_id: UUID | None = None):
        async with write_transaction(self.sessions) as db:
            # All writers lock turn -> dispatch, including recovery/final commit.
            await db.execute(text('''SELECT run_id FROM ai_v2.turn_requests
                WHERE run_id=:run FOR NO KEY UPDATE'''), {'run':run})
            if worker_id is not None:
                worker = await db.scalar(text('''SELECT worker_id FROM ai_v2.worker_instances
                    WHERE worker_id=:worker AND process_id=:pid'''),
                    {'worker':worker_id,'pid':os.getpid()})
                if worker is None:
                    raise RuntimeFailure(409,'WORKER_IDENTITY_MISMATCH')
            claimed = await db.scalar(text('''UPDATE ai_v2.dispatch_outbox SET claim_token=:token,dispatched_at=clock_timestamp()
                WHERE run_id=:run AND claim_token IS NULL RETURNING run_id'''),{'run':run,'token':token})
            if claimed is None:
                return None
            row = (await db.execute(text("UPDATE ai_v2.turn_requests SET execution_status='running' WHERE run_id=:run AND execution_status='queued' RETURNING *"),{'run':run})).mappings().first()
            if row is None:
                raise RuntimeFailure(409,'TURN_NOT_QUEUED')
            if worker_id is not None:
                await db.execute(text('''UPDATE ai_v2.dispatch_outbox
                    SET worker_id=:worker,executor_profile=:profile
                    WHERE run_id=:run'''),{'run':run,'worker':worker_id,
                    'profile':self._executor_profile(RoutePlan.model_validate(row['route_plan']))})
            await db.execute(text("INSERT INTO ai_v2.outbox VALUES(:run,1,'status',CAST(:body AS jsonb),clock_timestamp())"),{'run':run,'body':canonical({'phase':'running'})})
            return dict(row)

    def _executor_profile(self, plan: RoutePlan) -> str | None:
        return None if local_responses.supports(plan) else 'template_quote_v1'

    async def _after_answer_insert(self, db: AsyncSession) -> None:
        """No-op fault injection seam for isolated transaction rollback tests."""

    async def process(self, run: UUID, *, worker_id: UUID | None = None) -> bool:
        token = uuid4()
        row = await self._claim(run,token,worker_id=worker_id)
        if row is None:
            return False
        return await self._process_claimed(run, row, token)

    async def _commit_answer(self, run: UUID, row: dict, token: UUID,
                             packet: StandardDataPacket[dict], envelope: AnswerEnvelope, archive: dict) -> None:
        payload = envelope.model_dump(mode='json')
        fulfillment = packet.answer_completeness.value
        async with write_transaction(self.sessions) as db:
            await db.execute(text('SELECT run_id FROM ai_v2.turn_requests WHERE run_id=:run FOR NO KEY UPDATE'),{'run':run})
            current = await self._owned(db,row['owner_id'],run)
            held = await db.scalar(text('SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'),{'run':run})
            if current['execution_status']!='running' or held != token:
                raise RuntimeFailure(409,'WORKER_FENCE_REJECTED')
            if local_responses.is_local(packet):
                await db.execute(text('''INSERT INTO ai_v2.data_snapshots
                    (snapshot_id,entity_id,revision,trade_date,source_time,fetch_time,available_time,as_of,
                     source_digest,admission_ref,trading_status,freshness,completeness,execution_status,
                     answer_completeness,model_status,coverage_valid,coverage_eligible,degrade_reason,
                     evidence_refs,packet,packet_sha256)
                    VALUES(:id,:entity,1,NULL,NULL,:at,:at,:at,:source,:admission,'unknown','unknown',
                     'not_applicable','succeeded',:completion,'disabled',0,0,'[]',CAST(:refs AS jsonb),
                     CAST(:packet AS jsonb),:hash)'''), {
                    'id':packet.snapshot_id,'entity':packet.entity_id,'at':packet.as_of,
                    'source':packet.source_revision,'admission':'local_response_v1:'+digest(packet.data['binding']),
                    'completion':packet.answer_completeness.value,'refs':canonical(list(packet.evidence_refs)),
                    'packet':canonical(packet.model_dump(mode='json')),'hash':digest(packet.model_dump(mode='json'))})
            await db.execute(text('''INSERT INTO ai_v2.answer_commits
                (run_id,answer_id,context_snapshot_id,payload,evidence_payload,evidence_sha256,payload_sha256)
                VALUES(:run,:answer,:snapshot,CAST(:payload AS jsonb),CAST(:evidence AS jsonb),:ehash,:phash)'''),
                {'run':run,'answer':UUID(envelope.answer_id),'snapshot':packet.snapshot_id,
                 'payload':canonical(payload),'evidence':canonical(archive),'ehash':digest(archive),'phash':digest(payload)})
            await self._after_answer_insert(db)
            for seq,event,data in [(2,'answer_committed',payload),(3,'done',{'answer_id':envelope.answer_id})]:
                await db.execute(text('INSERT INTO ai_v2.outbox(run_id,seq,event_type,payload) VALUES(:run,:seq,:event,CAST(:data AS jsonb))'),
                    {'run':run,'seq':seq,'event':event,'data':canonical(data)})
            await db.execute(text("UPDATE ai_v2.turn_requests SET execution_status='succeeded',answer_completeness=:answer,model_status=:model WHERE run_id=:run"),{'run':run,'answer':fulfillment,'model':envelope.model_state})
            await db.execute(text('UPDATE ai_v2.dispatch_outbox SET completed_at=clock_timestamp() WHERE run_id=:run'),{'run':run})
            # Never update conversation state here: a newer request may
            # already have confirmed a different stock or market scope.

    async def _fail_claimed(self, run: UUID, token: UUID, code: str) -> None:
        async with write_transaction(self.sessions) as db:
            failed = (await db.execute(text("""UPDATE ai_v2.turn_requests SET execution_status='failed'
                WHERE run_id=:run AND execution_status='running' AND EXISTS
                (SELECT 1 FROM ai_v2.dispatch_outbox d WHERE d.run_id=:run AND d.claim_token=:token)
                RETURNING run_id"""),{'run':run,'token':token})).scalar_one_or_none()
            if failed is not None:
                await db.execute(text("INSERT INTO ai_v2.outbox(run_id,seq,event_type,payload) VALUES(:run,2,'failed',CAST(:data AS jsonb)) ON CONFLICT DO NOTHING"),{'run':run,'data':canonical({'error_code':code})})

    async def _process_claimed(self, run: UUID, row: dict, token: UUID) -> bool:
        """Execute an already fenced zero-model claim, including supervised recovery."""
        try:
            body = ChatRequest.model_validate_json(canonical(row['request_body']))
            plan = RoutePlan.model_validate(row['route_plan'])
            if local_responses.supports(plan):
                packet, envelope, archive = local_responses.build(
                    run=run,owner=row['owner_id'],request_hash=row['request_hash'],query=body.query,plan=plan,
                    master=self.master,as_of=datetime.now(timezone.utc),answer_id=str(uuid4()),
                    quote_enabled=self.source_packets is not None or self.allow_fixtures)
                local_responses.verify(run=run,owner=row['owner_id'],turn={**row,'model_status':'disabled',
                    'answer_completeness':packet.answer_completeness.value},packet=packet,
                    payload=envelope.model_dump(mode='json'),archive=archive,master=self.master,
                    quote_enabled=self.source_packets is not None or self.allow_fixtures)
                await self._commit_answer(run,row,token,packet,envelope,archive)
                return True
            if (plan.decision != 'execute' or len(plan.tasks)!=1 or plan.tasks[0].subtype!='quote'
                    or len(plan.tasks[0].targets)!=1 or not body.page_context or not body.page_context.snapshot_id):
                raise RuntimeFailure(503,'ZERO_MODEL_QUOTE_SCOPE_REQUIRED')
            async with self.sessions() as db:
                packet = await self._packet(db,body.page_context.snapshot_id)
            if local_responses.is_local(packet):
                raise RuntimeFailure(503,'SNAPSHOT_PROFILE_MISMATCH')
            if not packet.data['context']['fixture_only']:
                await self.source_packets.verify(row['owner_id'], packet)
            entity = plan.tasks[0].targets[0].id
            if packet.entity_id != entity:
                raise RuntimeFailure(409,'SNAPSHOT_ENTITY_MISMATCH')
            context = EvidenceContext.model_validate(packet.data['context'])
            if context.fixture_only and not self.allow_fixtures:
                raise RuntimeFailure(503,'FIXTURE_NOT_ALLOWED')
            if set(context.enabled_capabilities) != {'quotes'}:
                raise RuntimeFailure(503,'ZERO_MODEL_QUOTE_SCOPE_REQUIRED')
            if (not context.evidence or any(f.subject_id!=entity or f.kind!='quant_fact'
                or f.metric_id!='nominal_close' or f.unit!='CNY' or f.value is None or Decimal(f.value)<=0 for f in context.evidence)):
                raise RuntimeFailure(503,'QUOTE_EVIDENCE_NOT_ADMITTED')
            if datetime.fromisoformat(context.as_of.replace('Z','+00:00')) != packet.as_of:
                raise RuntimeFailure(503,'SNAPSHOT_TIME_MISMATCH')
            # Binding is server-owned. No client price/factor/catalog is merged.
            bound = context.model_dump()
            bound.update(plan=plan.model_dump(),user_query=body.query,request_hash=row['request_hash'],
                         owner_scope_hash=hashlib.sha256(str(row['owner_id']).encode()).hexdigest())
            context = EvidenceContext.model_validate(bound)
            templates = packet.data['templates']
            trusted = TrustedFacts(context,templates,allow_fixture_data=self.allow_fixtures)
            answer = pure_template_fallback(trusted,reason='MODEL_DISABLED')
            if answer.reason_code=='EVIDENCE_REJECTED':
                raise RuntimeFailure(503,'EVIDENCE_REJECTED')
            delivery = quote_delivery_fields(packet, context)
            fulfillment = delivery['outcomes'][0]['fulfillment_state']
            envelope = AnswerEnvelope(schema_version='assistant_delivery.v2',answer_id=str(uuid4()),
                turn_request_id=str(run),context_id=context.context_id,proposal_hash=digest(answer.blocks),
                blocks=list(answer.blocks), **delivery)
            validate_quote_delivery(envelope, packet, context)
            payload=envelope.model_dump(mode='json')
            archive={'snapshot_id':str(packet.snapshot_id),'packet_sha256':digest(packet.model_dump(mode='json')),
                     'context':context.model_dump(mode='json'),'templates':templates}
            if not context.fixture_only:
                archive['source_packet'] = packet.model_dump(mode='json')
            await self._commit_answer(run, row, token, packet, envelope, archive)
            return True
        except Exception as exc:
            code=exc.code if isinstance(exc,RuntimeFailure) else 'TEMPLATE_EXECUTION_FAILED'
            await self._fail_claimed(run,token,code)
            raise RuntimeFailure(503,code) from None

    async def _verified(self, db: AsyncSession, owner: UUID, run: UUID):
        """Verify related rows inside the caller's single read snapshot."""
        turn=await self._owned(db,owner,run)
        saved=(await db.execute(text('SELECT * FROM ai_v2.answer_commits WHERE run_id=:run'),{'run':run})).mappings().first()
        if turn['execution_status']!='succeeded':
            if saved is not None:
                raise RuntimeFailure(503,'ANSWER_STATUS_INTEGRITY_FAILURE')
            return turn,None,None
        if saved is None:
            raise RuntimeFailure(503,'ANSWER_INTEGRITY_FAILURE')
        payload,archive=saved['payload'],saved['evidence_payload']
        if not (hmac.compare_digest(digest(payload),saved['payload_sha256']) and
                hmac.compare_digest(digest(archive),saved['evidence_sha256'])):
            raise RuntimeFailure(503,'ANSWER_INTEGRITY_FAILURE')
        envelope=AnswerEnvelope.model_validate(payload)
        if envelope.turn_request_id!=str(run) or envelope.answer_id!=str(saved['answer_id']):
            raise RuntimeFailure(503,'ANSWER_RUN_BINDING_FAILURE')
        if archive.get('profile') == local_responses.PROFILE:
            packet=await self._packet(db,saved['context_snapshot_id'])
            local_responses.verify(run=run,owner=owner,turn=dict(turn),packet=packet,payload=payload,
                                   archive=archive,master=self.master,
                                   quote_enabled=self.source_packets is not None or self.allow_fixtures)
            return turn,payload,archive
        context=EvidenceContext.model_validate(archive['context'])
        expected_owner=hashlib.sha256(str(owner).encode()).hexdigest()
        if (context.request_hash!=turn['request_hash'] or context.owner_scope_hash!=expected_owner
            or context.context_id!=envelope.context_id or context.plan.model_dump()!=turn['route_plan']):
            raise RuntimeFailure(503,'ANSWER_CONTEXT_BINDING_FAILURE')
        packet=await self._packet(db,saved['context_snapshot_id'])
        if archive['snapshot_id']!=str(packet.snapshot_id) or archive['packet_sha256']!=digest(packet.model_dump(mode='json')):
            raise RuntimeFailure(503,'ANSWER_SNAPSHOT_BINDING_FAILURE')
        expected_context = dict(packet.data['context'])
        expected_context.update(plan=turn['route_plan'],user_query=turn['request_body']['query'],
                                request_hash=turn['request_hash'],owner_scope_hash=expected_owner)
        if context.model_dump(mode='json') != EvidenceContext.model_validate(expected_context).model_dump(mode='json'):
            raise RuntimeFailure(503, 'ANSWER_SOURCE_CONTEXT_MISMATCH')
        if not context.fixture_only and archive.get('source_packet') != packet.model_dump(mode='json'):
            raise RuntimeFailure(503, 'ANSWER_SOURCE_PACKET_MISMATCH')
        validate_quote_delivery(envelope, packet, context)
        if (turn['model_status'] != packet.model_status.value
                or turn['answer_completeness'] != packet.answer_completeness.value):
            raise RuntimeFailure(503, DELIVERY_ERROR)
        checked=pure_template_fallback(TrustedFacts(context,archive['templates'],allow_fixture_data=self.allow_fixtures),reason='MODEL_DISABLED')
        if (checked.reason_code=='EVIDENCE_REJECTED' or list(checked.blocks)!=payload['blocks']
            or envelope.proposal_hash!=digest(checked.blocks)):
            raise RuntimeFailure(503,'ANSWER_EVIDENCE_BINDING_FAILURE')
        return turn,payload,archive

    async def status(self, owner: UUID, run_id: UUID) -> dict:
        async with self._read_snapshot() as db:
            turn,payload,archive=await self._verified(db,owner,run_id)
            seq=await db.scalar(text('SELECT COALESCE(max(seq),0) FROM ai_v2.outbox WHERE run_id=:run'),{'run':run_id})
        await self._verify_replay_source(owner, archive)
        return {'run_id':str(run_id),'execution_status':turn['execution_status'],
                'answer_completeness':turn['answer_completeness'],'model_status':turn['model_status'],
                'answer_id':payload['answer_id'] if payload else None,'result':payload,'last_seq':seq}

    async def evidence(self, owner: UUID, run_id: UUID) -> dict:
        async with self._read_snapshot() as db:
            _,_,archive=await self._verified(db,owner,run_id)
            if archive is None:
                raise RuntimeFailure(409,'ANSWER_NOT_COMMITTED')
        await self._verify_replay_source(owner, archive)
        return archive

    async def events(self, owner: UUID, run_id: UUID, after_seq: int) -> AsyncIterator[CommittedEvent]:
        deadline=asyncio.get_running_loop().time()+60
        cursor=after_seq
        while asyncio.get_running_loop().time()<deadline:
            async with self._read_snapshot() as db:
                turn,answer,archive=await self._verified(db,owner,run_id)
                events=(await db.execute(text('SELECT * FROM ai_v2.outbox WHERE run_id=:run AND seq>:seq ORDER BY seq'),{'run':run_id,'seq':cursor})).mappings().all()
            await self._verify_replay_source(owner, archive)
            for event in events:
                payload=event['payload']
                if event['event_type']=='answer_committed' and (answer is None or payload!=answer):
                    raise RuntimeFailure(503,'EVENT_ANSWER_INTEGRITY_FAILURE')
                if event['event_type']=='done' and (answer is None or payload!={'answer_id':answer['answer_id']}):
                    raise RuntimeFailure(503,'EVENT_ANSWER_INTEGRITY_FAILURE')
                if event['event_type']=='status' and payload!={'phase':'running'}:
                    raise RuntimeFailure(503,'EVENT_STATUS_INTEGRITY_FAILURE')
                if event['seq']!=cursor+1:
                    raise RuntimeFailure(503,'EVENT_SEQUENCE_GAP')
                cursor=event['seq']
                yield CommittedEvent(str(run_id),cursor,event['event_type'],payload)
            if turn['execution_status'] in {'succeeded','failed','cancelled'}:
                return
            await asyncio.sleep(.05)
