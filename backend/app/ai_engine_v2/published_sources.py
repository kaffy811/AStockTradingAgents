"""Read existing industry publications through real archive admission, not flags.

Unregistered integration adapter: no SDK calls, new facts/LLM rendering, writes,
or migration. A reviewed, release-pinned source-use record is required. Its HMAC
authenticates the operator record, not the legal meaning of the supplier text.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, Mapping, Protocol
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure
from .contracts import StrictModel

if TYPE_CHECKING:
    from app.services.industry_source_admission import ArchivedInputAdmission

log = logging.getLogger(__name__)
HASH = r'^[a-f0-9]{64}$'
REQUIRED_ENDPOINTS = frozenset({
    'stock_basic', 'daily', 'trade_cal', 'index_classify', 'index_member_all', 'suspend_d',
})


class SourceUseReview(StrictModel):
    kind: Literal['source_use_review.v1', 'source_use_review.v2']
    account_ref: str = Field(min_length=1, max_length=128)
    scope: Literal['website_display', 'private_personal_validation']
    reviewer_ref: str = Field(min_length=1, max_length=128)
    reviewed_at: AwareDatetime
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    owner_ids: tuple[UUID, ...] = Field(min_length=1, max_length=10000)
    endpoints: tuple[str, ...] = Field(min_length=1, max_length=64)
    environments: tuple[Literal['shadow', 'production'], ...] = Field(min_length=1)
    supplier_document_ref: str = Field(pattern=HASH)
    permission_basis: Literal['supplier_specific_website_grant', 'supplier_personal_terms'] = 'supplier_specific_website_grant'
    audience: Literal['website_users', 'account_owner_only'] = 'website_users'
    commercial_use: bool | None = None
    owner_attestation_ref: str | None = Field(default=None, pattern=HASH)

    @model_validator(mode='after')
    def purpose_boundary(self) -> SourceUseReview:
        if self.scope == 'private_personal_validation':
            if (self.kind != 'source_use_review.v2'
                    or self.permission_basis != 'supplier_personal_terms'
                    or self.audience != 'account_owner_only'
                    or self.commercial_use is not False
                    or self.owner_attestation_ref is None
                    or len(self.owner_ids) != 1 or self.environments != ('shadow',)
                    or set(self.endpoints) != {'stock_basic', 'trade_cal', 'daily'}
                    or not timedelta(0) < self.valid_until-self.valid_from <= timedelta(days=7)):
                raise ValueError('PRIVATE_PERSONAL_SOURCE_SCOPE_REQUIRED')
        elif (self.permission_basis != 'supplier_specific_website_grant'
              or self.audience != 'website_users'):
            raise ValueError('WEBSITE_SOURCE_PERMISSION_REQUIRED')
        return self


class SourceUseArchive(Protocol):
    def read_raw(self, ref: str) -> bytes: ...


def verify_personal_source_use(
    review: SourceUseReview, archive: SourceUseArchive, *, account_ref: str, owner: UUID,
) -> None:
    """Read operator-bound originals; this never grants website permission."""
    if review.scope != 'private_personal_validation':
        return
    assert review.owner_attestation_ref is not None
    from app.services.industry_source_archive import decode_json
    record = decode_json(archive.read_raw(review.owner_attestation_ref))
    if (not isinstance(record, dict)
            or record.get('kind') != 'account_owner_personal_use_attestation.v1'
            or record.get('scope') != review.scope
            or record.get('account_ref') != account_ref
            or record.get('owner_id') != str(owner)
            or record.get('supplier_document_ref') != review.supplier_document_ref
            or record.get('account_owner_only') is not True
            or record.get('non_commercial') is not True
            or record.get('public_display') is not False
            or record.get('third_party_sharing') is not False
            or record.get('confirmation_channel') != 'explicit_user_reply'):
        raise ValueError('PRIVATE_PERSONAL_SOURCE_ATTESTATION_INVALID')
    attested = datetime.fromisoformat(record['attested_at'])
    if attested.utcoffset() is None or not review.valid_from <= attested <= review.reviewed_at:
        raise ValueError('PRIVATE_PERSONAL_SOURCE_ATTESTATION_TIME_INVALID')
    ownership = decode_json(archive.read_raw(record['account_ownership_evidence_ref']))
    if not isinstance(ownership, dict) or ownership.get('account_binding_user_confirmed') is not True:
        raise ValueError('PRIVATE_PERSONAL_SOURCE_OWNER_NOT_CONFIRMED')


@dataclass(frozen=True)
class AdmittedCloseQuote:
    """A typed source row, NOT a publication permit or financial claim/fact ID."""
    publication_id: UUID
    entity_id: str
    trade_date: date
    values: Mapping[str, str]
    units: Mapping[str, str]
    close_unit: Literal['CNY']
    price_basis: Literal['nominal']
    first_observed_at: datetime
    source_validated_at: datetime
    recorded_publication_at: datetime
    read_as_of: datetime
    source_time: None
    freshness: Literal['unknown']
    archive_bundle_ref: str
    source_payload_sha256: str
    input_hash: str
    output_hash: str
    policy_version: str
    calculation_version: str
    source_use_review_ref: str


class PublishedSourceAdapter:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], admission: ArchivedInputAdmission,
        *, source_use_review_ref: str, environment: Literal['shadow', 'production'] = 'shadow',
    ) -> None:
        # Lazy application import: the standalone V2 contract never imports the
        # production settings/engine just by importing this module.
        from app.services.industry_source_admission import ArchivedInputAdmission
        if not isinstance(admission, ArchivedInputAdmission):
            raise ValueError('REAL_ARCHIVE_ADMISSION_REQUIRED')
        if not re.fullmatch(HASH, source_use_review_ref) or environment not in {'shadow','production'}:
            raise ValueError('SOURCE_RELEASE_CONFIGURATION_REQUIRED')
        self.sessions, self.admission = sessions, admission
        self.review_ref, self.environment = source_use_review_ref, environment

    def _review(self, owner: UUID, as_of: datetime) -> None:
        from app.services.industry_source_archive import canonical
        value = self.admission.archive.read_signed('bundle', self.review_ref)
        review = SourceUseReview.model_validate_json(canonical(value))
        now = datetime.now(timezone.utc)
        if (review.scope != 'website_display'
                or review.account_ref != self.admission.identity['account_ref']
                or owner not in review.owner_ids or self.environment not in review.environments
                or not REQUIRED_ENDPOINTS <= set(review.endpoints)
                or not review.reviewed_at <= now
                or not review.valid_from <= as_of <= now < review.valid_until):
            raise RuntimeFailure(403, 'SOURCE_USE_NOT_AUTHORIZED')
        # The original reviewed document must remain available by its hash.
        # No browser or model can pass an approved/verified boolean here.
        if not self.admission.archive.read_raw(review.supplier_document_ref):
            raise RuntimeFailure(403, 'SOURCE_DOCUMENT_UNAVAILABLE')

    async def _load(self, publication_id: UUID, ts_code: str, as_of: datetime) -> tuple:
        async with asyncio.timeout(3), self.sessions() as db, db.begin():
            await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            publication = (await db.execute(text('''SELECT * FROM public.industry_publications
                WHERE id=:id'''), {'id':publication_id})).mappings().first()
            if publication is None:
                raise RuntimeFailure(404, 'PUBLICATION_NOT_AVAILABLE')
            event = (await db.execute(text('''SELECT to_publication_id,occurred_at
                FROM public.industry_publication_events WHERE environment=:environment
                AND dataset_key=:dataset AND trade_date=:day AND occurred_at<=:cutoff
                ORDER BY generation DESC LIMIT 1'''), {
                    'environment':self.environment,'dataset':publication['dataset_key'],
                    'day':publication['trade_date'],'cutoff':as_of,
                })).mappings().first()
            if event is None or event['to_publication_id'] != publication_id:
                raise RuntimeFailure(409, 'PUBLICATION_NOT_CURRENT_AT_CUTOFF')
            batch = (await db.execute(text('''SELECT * FROM public.industry_quote_batches
                WHERE id=:id'''), {'id':publication['quote_batch_id']})).mappings().first()
            # Bounded full-batch comparison is necessary: one valid close does
            # not prove the persisted batch hash or universe is complete.
            rows = (await db.execute(text('''SELECT ts_code,values,row_hash
                FROM public.industry_quote_rows WHERE batch_id=:id ORDER BY ts_code LIMIT 6001'''),
                {'id':publication['quote_batch_id']})).mappings().all()
            if batch is None or len(rows) > 6000 or not any(r['ts_code']==ts_code for r in rows):
                raise RuntimeFailure(409, 'PUBLISHED_QUOTE_NOT_AVAILABLE')
            return dict(publication), dict(event), dict(batch), [dict(r) for r in rows]

    async def read_quote(
        self, *, owner_id: UUID, publication_id: UUID, entity_id: str, as_of: datetime,
    ) -> AdmittedCloseQuote:
        match = re.fullmatch(r'CN/(SSE|SZSE|BSE)/([0-9]{6})', entity_id)
        if match is None or as_of.utcoffset() is None or as_of > datetime.now(timezone.utc):
            raise RuntimeFailure(422, 'SOURCE_READ_SCOPE_INVALID')
        exchange, symbol = match.groups()
        ts_code = symbol + {'SSE':'.SH','SZSE':'.SZ','BSE':'.BJ'}[exchange]
        try:
            async with asyncio.timeout(8):
                await asyncio.to_thread(self._review, owner_id, as_of)
                pub, event, batch, rows = await self._load(publication_id, ts_code, as_of)
                # The archive scan/recalculation holds no DB transaction.
                return await self._validate(pub,event,batch,rows,ts_code,entity_id,as_of)
        except RuntimeFailure:
            raise
        except (ValueError, TypeError, KeyError, OSError, asyncio.TimeoutError, SQLAlchemyError):
            log.warning('v2_source_read_not_admitted')
            raise RuntimeFailure(503, 'PUBLISHED_SOURCE_NOT_ADMITTED') from None

    async def _validate(self, pub: dict, event: dict, batch: dict, rows: list[dict],
                        ts_code: str, entity_id: str, as_of: datetime) -> AdmittedCloseQuote:
        from app.services.industry_publication_quality import digest, validate_and_aggregate
        ref = pub['payload']['quality']['source_admission']['bundle_ref']
        inputs = await self.admission.admit(ref, as_of)
        candidate = await asyncio.to_thread(validate_and_aggregate, inputs, as_of)
        if (pub['dataset_key'] != candidate['dataset_key'] or pub['trade_date'] != inputs.trade_date
                or pub['input_hash'] != candidate['input_hash']
                or pub['output_hash'] != candidate['output_hash']
                or digest(pub['payload']) != pub['output_hash']
                or pub['policy_version'] != candidate['policy_version']
                or pub['calculation_version'] != candidate['calculation_version']
                or pub['observed_at'] != datetime.fromisoformat(candidate['observed_at'])
                or not pub['observed_at'] <= pub['validated_at'] <= pub['sealed_at'] <= event['occurred_at'] <= as_of):
            raise ValueError('PUBLICATION_ARCHIVE_BINDING_INVALID')
        content = candidate['inputs']
        metadata = {key:content[key] for key in (
            'quote_source','units','calendar','calendar_source',
            'security_master_ref','security_master_codes','excluded_quotes',
        )}
        metadata['archive_bundle_ref'] = ref
        expected = content['quotes']
        actual = {row['ts_code']:row['values'] for row in rows}
        if (len(actual) != len(rows) or actual != expected or ts_code not in expected
                or any(row['row_hash'] != digest(row['values']) for row in rows)
                or batch['trade_date'] != inputs.trade_date
                or batch['fetched_at'] != inputs.quote_source.observed_at
                or batch['metadata_payload'] != metadata
                or batch['content_hash'] != digest({'metadata':metadata,'rows':expected})):
            raise ValueError('QUOTE_ARCHIVE_BINDING_INVALID')
        return AdmittedCloseQuote(
            publication_id=pub['id'],entity_id=entity_id,trade_date=inputs.trade_date,
            values=MappingProxyType(dict(expected[ts_code])),
            units=MappingProxyType(dict(content['units'])),close_unit='CNY',price_basis='nominal',
            first_observed_at=inputs.quote_source.observed_at,
            source_validated_at=pub['validated_at'],
            recorded_publication_at=event['occurred_at'],read_as_of=as_of,
            source_time=None,freshness='unknown',archive_bundle_ref=ref,
            source_payload_sha256=inputs.quote_source.payload_sha256,
            input_hash=pub['input_hash'],output_hash=pub['output_hash'],
            policy_version=pub['policy_version'],calculation_version=pub['calculation_version'],
            source_use_review_ref=self.review_ref,
        )
