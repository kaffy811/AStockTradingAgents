"""Archive-bound permission for ONE private external model request. No network."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.services.industry_source_archive import PrivateSourceArchive, decode_json
from .contracts import StrictModel
from .claim_guard import TEMPLATES
from .trial_budget import TrialError, canonical, digest

HASH = r'^[a-f0-9]{64}$'
ORIGIN = 'https://generativelanguage.googleapis.com'
DISCLOSED_FIELDS = ('context_id','entity_id','trade_date','metric_id','unit','evidence_id',
                    'claim_contracts','templates','missing_reason_codes')


def restricted_close_request(context: dict, templates: dict) -> bytes:
    """No price value, source text, free user text, PII or account identifiers."""
    facts = context['evidence']
    contracts = context['claim_contracts']
    if (len(facts) != 1 or facts[0]['metric_id'] != 'nominal_close'
            or facts[0]['unit'] != 'CNY' or len(contracts) != 1
            or contracts[0]['predicate'] != 'archived_close'
            or templates != {'archived_close':TEMPLATES['archived_close']}):
        raise TrialError('MODEL_USE_CLOSE_SCOPE_REQUIRED')
    fact = facts[0]
    public_fact = {'evidence_id':fact['evidence_id'],'subject_id':fact['subject_id'],
        'metric_id':fact['metric_id'],'unit':fact['unit'],
        'trade_date':fact['time']['trade_date'],'value_withheld':True}
    payload = {'context':{'context_id':context['context_id'],
        'user_query':'Select the verified historical close template and preserve its limitations.',
        'evidence':[public_fact],'claim_contracts':contracts,
        'missing_reason_codes':context['missing_reason_codes']},'templates':templates}
    return canonical(payload).encode()


class ExternalModelUseGrant(StrictModel):
    kind: Literal['private_external_model_use.v1'] = 'private_external_model_use.v1'
    owner_id: UUID = Field(strict=False)
    snapshot_id: UUID = Field(strict=False)
    source_packet_sha256: str = Field(pattern=HASH)
    parent_source_review_ref: str = Field(pattern=HASH)
    receiver: Literal['https://generativelanguage.googleapis.com'] = ORIGIN
    model: Literal['gemini-3.8-flash'] = 'gemini-3.8-flash'
    project: str = Field(min_length=1, max_length=128)
    credential_sha256: str = Field(pattern=HASH)
    wire_sha256: str = Field(pattern=HASH)
    disclosed_fields: tuple[str, ...] = DISCLOSED_FIELDS
    user_consent_ref: str = Field(pattern=HASH)
    processing_review_ref: str = Field(pattern=HASH)
    approved: Literal[True]
    approved_at: AwareDatetime
    expires_at: AwareDatetime
    commercial_use: Literal[False] = False
    website_display: Literal[False] = False
    price_value_disclosed: Literal[False] = False
    environment: Literal['private_isolation'] = 'private_isolation'

    @model_validator(mode='after')
    def scope(self) -> ExternalModelUseGrant:
        if (self.disclosed_fields != DISCLOSED_FIELDS
                or not 0 < (self.expires_at-self.approved_at).total_seconds() <= 86400):
            raise ValueError('MODEL_USE_SCOPE_OR_EXPIRY_INVALID')
        return self


class ExternalModelUseGate:
    def __init__(self, archive: PrivateSourceArchive, grant_ref: str | None) -> None:
        if not isinstance(archive, PrivateSourceArchive):
            raise TrialError('MODEL_USE_PRIVATE_ARCHIVE_REQUIRED')
        self.archive, self.grant_ref = archive, grant_ref

    def read(self) -> ExternalModelUseGrant:
        if self.grant_ref is None:
            raise TrialError('MODEL_USE_NOT_CONFIRMED')
        try:
            return ExternalModelUseGrant.model_validate_json(canonical(self.archive.read_signed('bundle',self.grant_ref)))
        except (ValueError,TypeError,KeyError,OSError):
            raise TrialError('MODEL_USE_RECORD_INVALID') from None

    def authorize(self, *, owner: UUID, snapshot: UUID, packet_sha256: str,
                  parent_review_ref: str, project: str, credential_sha256: str,
                  wire: dict, now: datetime | None = None) -> ExternalModelUseGrant:
        grant=self.read();now=now or datetime.now(timezone.utc)
        if (now.utcoffset() is None or not grant.approved_at <= now < grant.expires_at
                or grant.owner_id != owner or grant.snapshot_id != snapshot
                or grant.source_packet_sha256 != packet_sha256
                or grant.parent_source_review_ref != parent_review_ref
                or grant.project != project or grant.credential_sha256 != credential_sha256
                or digest(wire) != grant.wire_sha256):
            raise TrialError('MODEL_USE_BINDING_OR_TIME_INVALID')
        try:
            consent=decode_json(self.archive.read_raw(grant.user_consent_ref))
            review=self.archive.read_signed('bundle',grant.processing_review_ref)
            expected={'owner_id':str(owner),'snapshot_id':str(snapshot),'receiver':ORIGIN,
                      'source_packet_sha256':packet_sha256,'wire_sha256':grant.wire_sha256,
                      'parent_source_review_ref':parent_review_ref,'project':project,
                      'credential_sha256':credential_sha256}
            if (not isinstance(consent,dict) or not isinstance(review,dict)
                    or any(consent.get(k)!=v or review.get(k)!=v for k,v in expected.items())
                    or consent.get('kind')!='external_model_owner_consent.v1'
                    or consent.get('explicit_user_approval') is not True
                    or consent.get('disclosed_fields')!=list(DISCLOSED_FIELDS)
                    or consent.get('price_value_disclosed') is not False
                    or consent.get('website_display') is not False
                    or review.get('kind')!='source_processor_review.v1'
                    or review.get('source_processing_confirmed') is not True
                    or review.get('google_paid_standard_confirmed') is not True
                    or review.get('contributor_tier') is not False):
                raise ValueError
            # These must be actual archived reviewed documents/receipts, not a
            # product switch. HMAC proves operator record integrity, not rights.
            for key in ('supplier_processing_basis_ref','google_terms_ref','billing_review_ref'):
                if not self.archive.read_raw(review[key]):raise ValueError
        except (ValueError,TypeError,KeyError,OSError):
            raise TrialError('MODEL_USE_BASIS_NOT_CONFIRMED') from None
        return grant
