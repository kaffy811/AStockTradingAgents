"""Opt-in isolated model quote executor; never mounted in the production app.

Source admission and guarded templates stay unchanged. Model status comes from
the durable trial call, not from a modified data snapshot or saved envelope.
Every replay renders the recorded proposal again; it never calls the provider.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import re
from uuid import UUID, uuid4

from sqlalchemy import text

from . import local_responses
from .api import RuntimeFailure
from .claims import AnswerEnvelope, EvidenceContext, RoutePlan
from .contracts import ChatRequest
from .delivery_contract import quote_delivery_fields
from .gemini_trial import GeminiTrialCall
from .model_service import build_explanation_request
from .postgres_runtime import PostgresTemplateRuntime, canonical, digest
from .renderer import TrustedFacts, pure_template_fallback, render_and_guardrail
from .trial_budget import TrialError, provider_settlement

PROFILE = 'isolated_model_quote.v1'


class TrialExplanationRuntime(PostgresTemplateRuntime):
    def __init__(self, sessions, master, *, model: GeminiTrialCall, allow_fixtures=False, source_packets=None):
        if sessions is not model.budget.sessions:
            raise TrialError('TRIAL_SHARED_LEDGER_REQUIRED')
        super().__init__(sessions,master,allow_fixtures=allow_fixtures,source_packets=source_packets)
        self.model = model

    def _build_request(self, context: dict, templates: dict) -> bytes:
        return build_explanation_request(context, templates)

    def _model_archive_context(self) -> dict:
        return {}

    async def _before_model(self, row: dict, packet, request: bytes) -> None:
        """Opt-in target use must pass before any reservation or network I/O."""

    def _executor_profile(self, plan: RoutePlan) -> None:
        # Paid or uncertain work must never be claimed by quote-only recovery.
        return None

    def _render_record(self, call: dict, trusted: TrustedFacts):
        self._verify_accounting(call)
        if call['status']=='settled':
            if call['raw_response'] is None or digest(call['raw_response'])!=call['raw_sha256']:
                raise RuntimeFailure(503,'TRIAL_RECEIPT_INTEGRITY_FAILURE')
            try:
                result = render_and_guardrail(self.model.proposal(call['raw_response']), trusted)
            except TrialError:
                result = pure_template_fallback(trusted,reason='TRIAL_RESPONSE_INCOMPLETE')
        elif call['status'] in {'unknown_hold','rejected'}:
            result = pure_template_fallback(trusted,reason=call['error_code'] or 'TRIAL_UNKNOWN_OUTCOME')
        else:
            raise RuntimeFailure(503,'TRIAL_RECEIPT_NOT_TERMINAL')
        if result.reason_code=='EVIDENCE_REJECTED':
            raise RuntimeFailure(503,'EVIDENCE_REJECTED')
        return result

    def _verify_accounting(self, call: dict) -> None:
        """Shared publish/replay gate. DB protection is a separate boundary."""
        invalid = (
            call['linked_run_id'] != call['run_id'] or call['call_number'] != 1
            or call['linked_hash'] != call['request_sha256']
            or call['budget_reservation_id'] != call['call_id']
            or call['input_tokens'] != call['reserved_tokens'] - call['output_limit']
            or call['output_reserved'] != call['output_limit']
        )
        if call['status'] == 'settled':
            try:
                expected = provider_settlement(self.model.budget.policy, call['raw_response'])
                total = expected['provider_usage']['totalTokenCount']
                invalid = (invalid or call['linked_status'] != 'settled'
                    or type(call['actual_tokens']) is not int or call['actual_tokens'] != total
                    or call['usage'] != expected or digest(call['raw_response']) != call['raw_sha256']
                    or total > call['reserved_tokens']
                    or expected['accounting_ceiling_fen'] > call['reserved_fen']
                    or expected['provider_usage'].get('candidatesTokenCount',0)
                        + expected['provider_usage'].get('thoughtsTokenCount',0) > call['output_limit'])
            except (TrialError, ValueError, TypeError, AttributeError, KeyError):
                invalid = True
        elif call['status'] in {'unknown_hold','rejected'}:
            raw = call['raw_response']
            invalid = (invalid or call['linked_status'] != 'unknown_hold'
                or call['actual_tokens'] is not None or call['usage'] is not None
                or (call['raw_sha256'] is not None if raw is None else digest(raw) != call['raw_sha256']))
        else:
            invalid = True
        if invalid:
            raise RuntimeFailure(503, 'TRIAL_ACCOUNTING_INTEGRITY_FAILURE')

    async def _call_record(self, db, owner: UUID, run: UUID):
        return (await db.execute(text('''SELECT c.*,m.status AS linked_status,
            m.request_hash AS linked_hash,m.run_id AS linked_run_id,m.call_number,
            m.input_tokens,m.output_reserved,m.budget_reservation_id,m.actual_tokens
            FROM ai_v2.trial_calls c
            JOIN ai_v2.model_call_reservations m ON m.call_id=c.call_id
            WHERE c.run_id=:run AND c.owner_id=:owner AND c.policy_id=:policy'''),
            {'run':run,'owner':owner,'policy':self.model.budget.policy.batch_id})).mappings().first()

    @staticmethod
    def _delivery(packet, context, result):
        fields = quote_delivery_fields(packet,context)
        fields.update(renderer_version='isolated_model_renderer_v1',
                      model_state='provider_error' if result.fallback else 'enabled')
        if result.fallback:
            fields['outcomes'][0]['reason_codes']=['trial_model_unavailable_or_rejected']
        return fields

    async def _process_claimed(self, run: UUID, row: dict, token: UUID) -> bool:
        plan = RoutePlan.model_validate(row['route_plan'])
        if local_responses.supports(plan):
            return await super()._process_claimed(run,row,token)
        try:
            body = ChatRequest.model_validate_json(canonical(row['request_body']))
            if (plan.decision!='execute' or len(plan.tasks)!=1 or plan.tasks[0].subtype!='quote'
                    or len(plan.tasks[0].targets)!=1 or not body.page_context or not body.page_context.snapshot_id):
                raise RuntimeFailure(503,'TRIAL_QUOTE_SCOPE_REQUIRED')
            async with self.sessions() as db:
                packet=await self._packet(db,body.page_context.snapshot_id)
            if local_responses.is_local(packet) or packet.entity_id!=plan.tasks[0].targets[0].id:
                raise RuntimeFailure(409,'TRIAL_SOURCE_SCOPE_MISMATCH')
            from .router import normalize
            entity=self.master.entities.get(packet.entity_id)
            code=packet.entity_id.rsplit('/',1)[1]
            suffix={'SSE':'SH','SZSE':'SZ','BSE':'BJ'}[packet.entity_id.split('/')[1]]
            names=[code,code+'.'+suffix,entity.name if entity else '', '它']
            pattern='(?:'+'|'.join(re.escape(normalize(n)) for n in names if n)+r')(?:当前价|现在多少钱|收盘价|最新报价|报价|现价)(?:是多少|多少)?[?？。]*'
            if not re.fullmatch(pattern,normalize(body.query)):
                raise RuntimeFailure(503,'TRIAL_WHOLE_QUOTE_REQUEST_REQUIRED')
            if not packet.data['context']['fixture_only']:
                await self.source_packets.verify(row['owner_id'],packet)
            context_data=dict(packet.data['context'])
            context_data.update(plan=plan.model_dump(),user_query=body.query,request_hash=row['request_hash'],
                                owner_scope_hash=hashlib.sha256(str(row['owner_id']).encode()).hexdigest())
            context=EvidenceContext.model_validate(context_data)
            if context.fixture_only and not self.allow_fixtures:
                raise RuntimeFailure(503,'FIXTURE_NOT_ALLOWED')
            if datetime.fromisoformat(context.as_of.replace('Z','+00:00'))!=packet.as_of:
                raise RuntimeFailure(503,'SNAPSHOT_TIME_MISMATCH')
            # The old delivery contract validates single-source quote scope;
            # fixture/production source licensing is not loosened for the model.
            quote_delivery_fields(packet,context)
            trusted=TrustedFacts(context,packet.data['templates'],allow_fixture_data=self.allow_fixtures)
            if pure_template_fallback(trusted,reason='MODEL_DISABLED').reason_code=='EVIDENCE_REJECTED':
                raise RuntimeFailure(503,'EVIDENCE_REJECTED')
            request=self._build_request(context.model_dump(mode='json'),trusted.templates)
            await self._before_model(row, packet, request)
            try:
                await self.model.generate_once(owner_id=row['owner_id'],run_id=run,request=request,output_limit=2048)
            except TrialError:
                # Only a terminal, durably recorded error can explain fallback.
                pass
            async with self.sessions() as db:
                call=await self._call_record(db,row['owner_id'],run)
            if not call or call['policy_id']!=self.model.budget.policy.batch_id:
                raise RuntimeFailure(503,'TRIAL_RESERVATION_UNAVAILABLE')
            result=self._render_record(dict(call),trusted)
            envelope=AnswerEnvelope(schema_version='assistant_delivery.v2',answer_id=str(uuid4()),turn_request_id=str(run),
                context_id=context.context_id,proposal_hash=digest(result.blocks),blocks=list(result.blocks),
                **self._delivery(packet,context,result))
            archive={'profile':PROFILE,'snapshot_id':str(packet.snapshot_id),'packet_sha256':digest(packet.model_dump(mode='json')),
                     'context':context.model_dump(mode='json'),'templates':trusted.templates,
                     'trial_call_id':str(call['call_id']),'trial_policy_id':str(call['policy_id']),
                     'input_kind':'synthetic_source' if context.fixture_only else 'admitted_source',
                     'render_reason':result.reason_code}
            archive.update(self._model_archive_context())
            if not context.fixture_only:archive['source_packet']=packet.model_dump(mode='json')
            await self._commit_answer(run,row,token,packet,envelope,archive)
            return True
        except asyncio.CancelledError:
            await self._fail_claimed(run,token,'TRIAL_EXECUTION_CANCELLED')
            raise
        except Exception as exc:
            code=exc.code if isinstance(exc,RuntimeFailure) else 'TRIAL_EXECUTION_FAILED'
            await self._fail_claimed(run,token,code)
            raise RuntimeFailure(503,code) from None

    async def _verified(self, db, owner: UUID, run: UUID):
        turn=await self._owned(db,owner,run)
        saved=(await db.execute(text('SELECT * FROM ai_v2.answer_commits WHERE run_id=:id'),{'id':run})).mappings().first()
        if not saved or saved['evidence_payload'].get('profile')!=PROFILE:
            return await super()._verified(db,owner,run)
        payload,archive=saved['payload'],saved['evidence_payload']
        if (turn['execution_status']!='succeeded' or digest(payload)!=saved['payload_sha256'] or digest(archive)!=saved['evidence_sha256']):
            raise RuntimeFailure(503,'TRIAL_DELIVERY_INTEGRITY_FAILURE')
        packet=await self._packet(db,saved['context_snapshot_id'])
        expected_context=dict(packet.data['context'])
        expected_context.update(plan=turn['route_plan'],user_query=turn['request_body']['query'],request_hash=turn['request_hash'],
                                owner_scope_hash=hashlib.sha256(str(owner).encode()).hexdigest())
        context=EvidenceContext.model_validate(expected_context)
        call=await self._call_record(db,owner,run)
        if not call:
            raise RuntimeFailure(503,'TRIAL_RECEIPT_UNAVAILABLE')
        expected_wire=self.model.wire_request(self._build_request(context.model_dump(mode='json'),packet.data['templates']),2048)
        if (call['request_sha256']!=digest(expected_wire) or call['wire_request']!=expected_wire
                or call['linked_hash']!=call['request_sha256'] or call['budget_reservation_id']!=call['call_id']
                or (call['linked_status']!='settled' if call['status']=='settled' else call['linked_status']!='unknown_hold')):
            raise RuntimeFailure(503,'TRIAL_REQUEST_BINDING_FAILURE')
        trusted=TrustedFacts(context,packet.data['templates'],allow_fixture_data=self.allow_fixtures)
        result=self._render_record(dict(call),trusted)
        expected=AnswerEnvelope(schema_version='assistant_delivery.v2',answer_id=str(saved['answer_id']),turn_request_id=str(run),
            context_id=context.context_id,proposal_hash=digest(result.blocks),blocks=list(result.blocks),**self._delivery(packet,context,result))
        expected_archive={'profile':PROFILE,'snapshot_id':str(packet.snapshot_id),'packet_sha256':digest(packet.model_dump(mode='json')),
            'context':context.model_dump(mode='json'),'templates':trusted.templates,'trial_call_id':str(call['call_id']),
            'trial_policy_id':str(call['policy_id']),'input_kind':'synthetic_source' if context.fixture_only else 'admitted_source',
            'render_reason':result.reason_code}
        expected_archive.update(self._model_archive_context())
        if not context.fixture_only:expected_archive['source_packet']=packet.model_dump(mode='json')
        if (payload!=expected.model_dump(mode='json') or archive!=expected_archive
                or turn['model_status']!=expected.model_state or turn['answer_completeness']!=packet.answer_completeness.value):
            raise RuntimeFailure(503,'TRIAL_DELIVERY_BINDING_FAILURE')
        return turn,payload,archive
