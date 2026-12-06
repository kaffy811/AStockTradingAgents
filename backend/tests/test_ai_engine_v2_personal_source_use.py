"""Purpose guards with synthetic archives only; no real data/API permission."""
from datetime import timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.beta_capture import BetaOnceCapture, PrivateIntentJournal
from app.ai_engine_v2.beta_equity_source import BetaSourceRejected
from app.ai_engine_v2.beta_source_tasks import FiniteTaskLedger, build_task
from app.ai_engine_v2.published_sources import PublishedSourceAdapter, SourceUseReview
from tests.test_ai_engine_v2_beta_equity_source import source, gate


def personal(source, *, change=None, attestation_change=None):
    p, archive = source['profile'], source['archive']
    value = archive.read_signed('bundle', p.source_use_review_ref)
    ownership = archive.write_raw(json.dumps({'account_binding_user_confirmed': True}).encode())
    attestation = {'kind':'account_owner_personal_use_attestation.v1', 'scope':'private_personal_validation',
        'account_ref':p.account_ref, 'owner_id':str(source['kwargs']['owner']),
        'supplier_document_ref':value['supplier_document_ref'], 'account_owner_only':True,
        'non_commercial':True, 'public_display':False, 'third_party_sharing':False,
        'confirmation_channel':'explicit_user_reply', 'account_ownership_evidence_ref':ownership,
        'attested_at':(source['now']-timedelta(hours=2)).isoformat()}
    attestation.update(attestation_change or {})
    ref = archive.write_raw(json.dumps(attestation).encode())
    value.update(kind='source_use_review.v2', scope='private_personal_validation',
        permission_basis='supplier_personal_terms', audience='account_owner_only',
        commercial_use=False, owner_attestation_ref=ref)
    value.update(change or {})
    review = archive.write_signed('bundle', value)
    config = archive.write_signed('bundle', {'kind':'beta_archive_config.v1','account_ref':p.account_ref,
        'release_id':p.release_id,'image_sha256':p.image_sha256})
    return p.model_copy(update={'source_use_review_ref':review,'archive_config_ref':config}), value


def test_private_original_admission_and_capture_materials_match(source, tmp_path):
    profile, _ = personal(source)
    row = gate(source, profile).admit(**source['kwargs'])
    assert row.source_use_scope == 'private_personal_validation' and str(row.close) == '21'
    start=source['now']+timedelta(minutes=1)
    task=build_task(profile,task_id=uuid4(),owner_id=source['kwargs']['owner'],
        trade_date=source['kwargs']['trade_date'],start=start,end=start+timedelta(minutes=10),now=source['now'])
    capture=BetaOnceCapture(FiniteTaskLedger(None, task, 'synthetic-test-token'), source['archive'],
        PrivateIntentJournal(tmp_path/'private-journal'))
    capture.verify_materials(source['now'])


@pytest.mark.parametrize('change',[
    {'kind':'source_use_review.v1'}, {'environments':['production']},
    {'environments':['shadow','production']}, {'owner_ids':[str(uuid4()),str(uuid4())]},
    {'audience':'website_users'}, {'commercial_use':True}, {'commercial_use':None},
    {'owner_attestation_ref':None}, {'permission_basis':'supplier_specific_website_grant'},
    {'endpoints':['daily','trade_cal','stock_basic','news']},
])
def test_private_review_cannot_expand_scope(source, change):
    _, review = personal(source, change=change)
    with pytest.raises(ValueError):SourceUseReview.model_validate_json(json.dumps(review))


@pytest.mark.parametrize('change',[
    {'account_ref':'f'*64}, {'owner_id':str(uuid4())}, {'scope':'website_display'},
    {'non_commercial':False}, {'public_display':True}, {'account_owner_only':False},
    {'third_party_sharing':True}, {'supplier_document_ref':'f'*64},
    {'confirmation_channel':'inferred'}, {'attested_at':'2099-01-01T00:00:00+00:00'},
])
def test_private_original_rejects_unbound_attestation(source, change):
    profile, _ = personal(source, attestation_change=change)
    with pytest.raises(BetaSourceRejected):gate(source, profile).admit(**source['kwargs'])


@pytest.mark.parametrize('environment',['shadow','production'])
def test_website_publication_adapter_never_accepts_personal_scope(source, environment):
    profile, _ = personal(source)
    adapter = object.__new__(PublishedSourceAdapter)
    adapter.admission = SimpleNamespace(archive=source['archive'],identity={'account_ref':profile.account_ref})
    adapter.review_ref, adapter.environment = profile.source_use_review_ref, environment
    with pytest.raises(RuntimeFailure) as caught:
        adapter._review(source['kwargs']['owner'],source['now'])
    assert caught.value.code == 'SOURCE_USE_NOT_AUTHORIZED'


def test_private_scope_is_bound_into_profile_and_public_review_unchanged(source):
    original = gate(source).admit(**source['kwargs'])
    profile, _ = personal(source)
    private = gate(source, profile).admit(**source['kwargs'])
    assert original.source_use_scope == 'website_display'
    assert private.profile_sha256 != original.profile_sha256
    assert private.source_use_review_ref != original.source_use_review_ref


def test_legacy_binding_without_new_purpose_keeps_its_original_digest(source):
    from app.ai_engine_v2.beta_source_store import BetaClosePackets
    from app.ai_engine_v2.postgres_runtime import digest
    binding={'kind':'beta_archived_close_packet.v1','capture_id':str(uuid4()),
        'entity_id':'CN/SZSE/000001','as_of':source['now'].isoformat(),
        'owner_scope_hash':'a'*64,'profile_sha256':'b'*64,'bundle_ref':'c'*64,
        'source_payload_sha256':'d'*64}
    packet=SimpleNamespace(data={'source_binding':binding})
    stored={'admission_ref':'beta_close_v1:'+digest(binding),'source_digest':'d'*64}
    BetaClosePackets.validate_row(stored,packet)
