"""Admitted archive close -> owner-bound packet/permit -> immutable PG snapshot.

No provider calls, model calls, source approval or main-app registration. Unknown
supplier timestamps remain null; only a restricted partial close template is
licensed. Source verification is always outside the snapshot write transaction.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import logging
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure
from .claim_guard import TEMPLATES
from .contracts import StandardDataPacket, StrictModel
from .postgres_runtime import canonical, digest
from .published_sources import AdmittedCloseQuote, PublishedSourceAdapter
from .transactions import write_transaction

log = logging.getLogger(__name__)
HASH = r'^[a-f0-9]{64}$'


class QuoteSnapshotRequest(StrictModel):
    publication_id: UUID = Field(strict=False)
    entity_id: str = Field(pattern=r'^CN/(SSE|SZSE|BSE)/[0-9]{6}$')
    as_of: AwareDatetime = Field(strict=False)

    @field_validator('as_of', mode='before')
    @classmethod
    def iso_cutoff(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str) or 'T' not in value:
            raise ValueError('ISO_TIMESTAMP_REQUIRED')
        return value


class SourceQuoteBinding(StrictModel):
    kind: Literal['archived_close_packet.v1']
    publication_id: UUID = Field(strict=False)
    entity_id: str = Field(pattern=r'^CN/(SSE|SZSE|BSE)/[0-9]{6}$')
    as_of: AwareDatetime
    owner_scope_hash: str = Field(pattern=HASH)
    review_ref: str = Field(pattern=HASH)
    source_payload_sha256: str = Field(pattern=HASH)
    output_hash: str = Field(pattern=HASH)


def utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def owner_hash(owner: UUID) -> str:
    return hashlib.sha256(str(owner).encode()).hexdigest()


def close_packet(row: AdmittedCloseQuote, owner: UUID, *, _binding: dict | None = None,
                 _namespace: Literal['archived-close', 'beta-close'] = 'archived-close') -> StandardDataPacket[dict]:
    """Private builder; the caller must first run the actual source admission."""
    binding = _binding if _binding is not None else SourceQuoteBinding(
        kind='archived_close_packet.v1', publication_id=row.publication_id,
        entity_id=row.entity_id, as_of=row.read_as_of, owner_scope_hash=owner_hash(owner),
        review_ref=row.source_use_review_ref, source_payload_sha256=row.source_payload_sha256,
        output_hash=row.output_hash,
    ).model_dump(mode='json')
    snapshot = uuid5(NAMESPACE_URL, 'panxiao/' + _namespace + '/' + canonical(binding))
    raw_id = 'raw_' + row.source_payload_sha256[:56]
    task = {'task_id': 'task_main', 'intent': 'STOCK_DIAGNOSIS', 'subtype': 'quote',
            'targets': [{'kind': 'instrument', 'id': row.entity_id, 'label': row.entity_id}],
            'horizon': {'basis': 'latest_published_close', 'count': None, 'start': None, 'end': None},
            'metric_id': 'nominal_close', 'top_k': None, 'direction': None,
            'required_capabilities': ['quotes']}
    plan = {'schema_version': 'intent_plan.v2', 'decision': 'execute', 'tasks': [task],
            'candidates': [], 'active_symbol': row.entity_id, 'active_scope': 'instrument',
            'context_revision': 0, 'decision_basis': 'explicit_reference', 'reason_codes': []}
    fact = {
        'evidence_id': 'close', 'kind': 'quant_fact', 'subject_id': row.entity_id,
        'snapshot_id': 'snapshot_' + snapshot.hex, 'source_id': 'archived_daily_close',
        'source_entitlement': 'admitted', 'revision': 1, 'source_digest': row.source_payload_sha256,
        'time': {'trade_date': row.trade_date.isoformat(), 'market_timezone': 'Asia/Shanghai',
                 'recording_basis': 'observed_close', 'event_time': None, 'source_published_at': None,
                 'fetched_at': utc(row.first_observed_at), 'available_at': utc(row.first_observed_at),
                 'published_at': utc(row.recorded_publication_at),
                 'validated_at': utc(row.source_validated_at)},
        'window_id': 'single_close', 'metric_id': 'nominal_close', 'value': row.values['close'],
        'unit': 'CNY', 'format_id': 'cny_yuan_2', 'text_value': None, 'reason_code': None,
        'required_capability': 'quotes', 'permitted_predicates': ['archived_close'],
        'display_name': '名义收盘记录',
        'methodology': {'factor_version': 'archived_eod_close_v1', 'formula_id': None,
                        'source_field': 'close', 'source_unit': 'CNY', 'input_snapshot_ids': [raw_id],
                        'window_start': row.trade_date.isoformat(), 'window_end': row.trade_date.isoformat(),
                        'calendar_version': row.input_hash, 'adjustment_basis': 'nominal',
                        'adjustment_anchor': None, 'sample_count': 1},
    }
    context = {
        'schema_version': 'evidence_context.v2', 'context_id': 'context_' + snapshot.hex,
        'user_query': '收盘记录', 'fixture_only': False, 'owner_scope_hash': owner_hash(owner),
        'request_hash': 'unbound_until_turn', 'as_of': utc(row.read_as_of), 'plan': plan,
        'coverage': {'eligible': 1, 'valid': 1, 'industry_target': 0, 'industry_valid': 0,
                     'classification_version': 'not_applicable', 'universe_version': row.input_hash,
                     'calculation_method': 'archived_nominal_close'},
        'enabled_capabilities': ['quotes'], 'evidence': [fact], 'conflict_flag': False,
        'counter_evidence': [], 'input_snapshots': [{'snapshot_id': raw_id, 'available_at': utc(row.first_observed_at)}],
        'claim_contracts': [{'contract_id': 'archived_close', 'task_id': 'task_main',
                            'subject_id': row.entity_id, 'kind': 'observation', 'predicate': 'archived_close',
                            'allowed_evidence_refs': ['close'], 'required_evidence_refs': ['close'],
                            'required_placeholder_refs': ['close'], 'allowed_template_ids': ['archived_close'],
                            'conflict_id': None, 'required_capabilities': ['quotes']}],
        'allowed_action_ids': [], 'missing_reason_codes': ['source_time_unknown', 'live_quote_unavailable'],
        'counter_search_status': 'not_applicable',
    }
    value = {
        'snapshot_id': str(snapshot), 'entity_id': row.entity_id, 'trade_date': row.trade_date.isoformat(),
        'source_time': None, 'fetch_time': utc(row.first_observed_at),
        'available_time': utc(row.recorded_publication_at), 'as_of': utc(row.read_as_of),
        'coverage_ratio': {'valid': 1, 'eligible': 1, 'scope_label': '单证券收盘记录'},
        'degrade_reason': ['source_time_unknown', 'live_quote_unavailable'], 'evidence_refs': ['close'],
        'source_revision': row.output_hash, 'trading_status': 'unknown', 'freshness': 'unknown',
        'completeness': 'partial', 'execution_status': 'succeeded', 'answer_completeness': 'partial',
        'model_status': 'disabled', 'data': {'context': context, 'templates': {'archived_close': TEMPLATES['archived_close']},
                                           'source_binding': binding},
    }
    return StandardDataPacket[dict].model_validate_json(canonical(value))


class SourceQuotePackets:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], adapter: PublishedSourceAdapter) -> None:
        if not isinstance(adapter, PublishedSourceAdapter):
            raise ValueError('PUBLISHED_SOURCE_ADAPTER_REQUIRED')
        self.sessions, self.adapter = sessions, adapter

    @staticmethod
    def binding(packet: StandardDataPacket[dict]) -> SourceQuoteBinding:
        try:
            return SourceQuoteBinding.model_validate_json(canonical(packet.data['source_binding']))
        except (ValueError, TypeError, KeyError):
            raise RuntimeFailure(503, 'SOURCE_PACKET_BINDING_INVALID') from None

    @classmethod
    def validate_row(cls, stored: dict, packet: StandardDataPacket[dict]) -> None:
        binding = cls.binding(packet)
        if (stored['admission_ref'] != 'archive_close_v1:' + digest(binding.model_dump(mode='json'))
                or stored['source_digest'] != binding.source_payload_sha256):
            raise RuntimeFailure(503, 'SOURCE_PACKET_ADMISSION_INVALID')

    async def verify(self, owner: UUID, packet: StandardDataPacket[dict]) -> None:
        binding = self.binding(packet)
        if not hmac.compare_digest(binding.owner_scope_hash, owner_hash(owner)):
            raise RuntimeFailure(403, 'SOURCE_PACKET_OWNER_MISMATCH')
        if binding.review_ref != self.adapter.review_ref:
            raise RuntimeFailure(403, 'SOURCE_PACKET_REVIEW_MISMATCH')
        row = await self.adapter.read_quote(owner_id=owner, publication_id=binding.publication_id,
                                            entity_id=binding.entity_id, as_of=binding.as_of)
        expected = close_packet(row, owner)
        if not hmac.compare_digest(digest(packet.model_dump(mode='json')), digest(expected.model_dump(mode='json'))):
            raise RuntimeFailure(503, 'SOURCE_PACKET_CONTENT_MISMATCH')

    async def prepare(self, owner: UUID, request: QuoteSnapshotRequest) -> StandardDataPacket[dict]:
        row = await self.adapter.read_quote(owner_id=owner, publication_id=request.publication_id,
                                            entity_id=request.entity_id, as_of=request.as_of)
        packet = close_packet(row, owner)
        value = packet.model_dump(mode='json')
        # Validate the semantic permit before writing anything. Never publish a
        # snapshot whose own registered fallback is rejected by the guard.
        from .claims import EvidenceContext
        from .renderer import TrustedFacts, pure_template_fallback
        rendered = pure_template_fallback(TrustedFacts(EvidenceContext.model_validate(packet.data['context']),
                                                       packet.data['templates']), reason='MODEL_DISABLED')
        if rendered.reason_code == 'EVIDENCE_REJECTED':
            raise RuntimeFailure(503, 'SOURCE_PACKET_PERMIT_INVALID')
        async with write_transaction(self.sessions) as db:
            # Serialize per-entity revisions, including different owners; no
            # archive/remote I/O while holding this transaction or connection.
            await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))'),
                             {'scope': 'ai_v2/source_close/' + packet.entity_id})
            stored = (await db.execute(text('SELECT * FROM ai_v2.data_snapshots WHERE snapshot_id=:id'),
                                       {'id': packet.snapshot_id})).mappings().first()
            if stored is not None:
                self.validate_row(dict(stored), packet)
                if stored['packet_sha256'] != digest(value) or stored['packet'] != value:
                    raise RuntimeFailure(409, 'SOURCE_PACKET_REPLAY_CONFLICT')
            else:
                revision = await db.scalar(text('SELECT COALESCE(max(revision),0)+1 FROM ai_v2.data_snapshots WHERE entity_id=:entity'),
                                           {'entity': packet.entity_id})
                await db.execute(text('''INSERT INTO ai_v2.data_snapshots
                    (snapshot_id,entity_id,revision,trade_date,source_time,fetch_time,available_time,as_of,
                     source_digest,admission_ref,trading_status,freshness,completeness,execution_status,
                     answer_completeness,model_status,coverage_valid,coverage_eligible,degrade_reason,
                     evidence_refs,packet,packet_sha256)
                    VALUES(:id,:entity,:revision,:day,NULL,:fetch,:available,:cutoff,:source,:admission,
                           'unknown','unknown','partial','succeeded','partial','disabled',1,1,
                           CAST(:reasons AS jsonb),CAST(:refs AS jsonb),CAST(:packet AS jsonb),:hash)'''), {
                    'id': packet.snapshot_id, 'entity': packet.entity_id, 'revision': revision,
                    'day': packet.trade_date, 'fetch': packet.fetch_time, 'available': packet.available_time,
                    'cutoff': packet.as_of, 'source': row.source_payload_sha256,
                    'admission': 'archive_close_v1:' + digest(packet.data['source_binding']),
                    'reasons': canonical(value['degrade_reason']), 'refs': canonical(value['evidence_refs']),
                    'packet': canonical(value), 'hash': digest(value),
                })
        log.info('v2_archived_close_packet_prepared')
        return packet
