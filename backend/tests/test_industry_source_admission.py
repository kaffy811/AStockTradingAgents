"""Source admission tests use fake HTTP and real private files, never a vendor."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest

from app.datasource.industry_source_client import ArchivedTushareClient, FIELDS, SourceFailure, parse_response
from app.services.industry_publication_quality import RecordedInputs, validate_and_aggregate
from app.services.industry_publication_repository import IndustryPublicationRepository, PublicationStateError
from app.services.industry_source_admission import ArchivedInputAdmission
from app.services.industry_source_archive import ArchiveError, PrivateSourceArchive, canonical
from tests.industry_source_fixtures import IDENTITY, KEY, FixturePermit, archived_bundle
from tests.industry_v2_fixtures import inputs_for


@pytest.fixture
def archive(tmp_path):
    with PrivateSourceArchive(tmp_path / 'private', KEY) as store:
        yield store


async def test_missing_admission_cannot_seal_even_verified_flags():
    sessions = Mock(side_effect=AssertionError('must not open a DB connection'))
    repo = IndustryPublicationRepository(sessions, enabled=True)
    with pytest.raises(PublicationStateError, match='ARCHIVE_ADMISSION_REQUIRED'):
        await repo.seal_recorded_inputs(Mock(), inputs_for())
    sessions.assert_not_called()


async def test_authenticated_files_reconstruct_inputs_and_deterministic_facts(archive):
    admission, ref, _, _ = await archived_bundle(archive)
    data = await admission.admit(ref, datetime.now(timezone.utc))
    assert data.archive_bundle_ref == ref
    assert data.quote_source.verification_ref == ref
    assert len(data.security_master_codes) == len(data.quote_rows) == 6
    result = validate_and_aggregate(data, datetime.now(timezone.utc))
    assert result['quality']['verified_count'] == 2
    assert result['quality']['source_admission']['bundle_ref'] == ref
    await admission.verify_inputs(data, datetime.now(timezone.utc))
    changed = data.model_dump(mode='python')
    changed['quote_rows'][0]['amount'] = 888.88
    with pytest.raises(SourceFailure, match='archived_input_binding_mismatch'):
        await admission.verify_inputs(RecordedInputs.model_validate(changed), datetime.now(timezone.utc))


async def test_opaque_recording_refs_are_not_a_source_archive(archive):
    admission, _, _, _ = await archived_bundle(archive)
    with pytest.raises(SourceFailure, match='archive_bundle_required'):
        await admission.verify_inputs(inputs_for(), datetime.now(timezone.utc))


@pytest.mark.parametrize('kind', ['daily_missing', 'daily_extra', 'parent_omission', 'child_omission',
                                  'wrong_child', 'master_omission', 'unknown_suspension', 'wrong_date'])
async def test_partial_or_conflicting_sources_cannot_claim_completeness(archive, kind):
    def mutate(payloads):
        def rows(api, **params): return payloads[(api, tuple(sorted(params.items())))]
        day = inputs_for().trade_date.strftime('%Y%m%d')
        if kind == 'daily_missing': rows('daily', trade_date=day).pop()
        if kind == 'daily_extra': rows('daily', trade_date=day).append({**rows('daily', trade_date=day)[0], 'ts_code':'999999.SH'})
        if kind == 'parent_omission': rows('index_member_all', l1_code='801780.SI', is_new='Y').pop()
        if kind == 'child_omission': rows('index_member_all', l2_code='801781.SI', is_new='Y').pop()
        if kind == 'wrong_child': rows('index_member_all', l2_code='801781.SI', is_new='Y')[0]['l2_code']='801121.SI'
        if kind == 'master_omission': rows('stock_basic', list_status='L', exchange='BSE').clear()
        if kind == 'unknown_suspension': rows('suspend_d', trade_date=day, suspend_type='S').append(
            {'ts_code':'999999.SH','trade_date':day,'suspend_type':'S','suspend_timing':None})
        if kind == 'wrong_date': rows('daily', trade_date=day)[0]['trade_date']='20000101'
    admission, ref, _, _ = await archived_bundle(archive, mutate)
    if kind in ('parent_omission', 'child_omission', 'wrong_child'):
        inputs = await admission.admit(ref, datetime.now(timezone.utc))
        result = validate_and_aggregate(inputs, datetime.now(timezone.utc))
        assert [row['industry_code'] for row in result['metrics']] == ['801120']
        assert result['quality']['failed_industries']['801780'] == 'MEMBERSHIP_SOURCE_REJECTED'
    else:
        with pytest.raises(SourceFailure):
            await admission.admit(ref, datetime.now(timezone.utc))


async def test_full_day_suspension_explains_missing_row_but_does_not_shrink_industry_denominator(archive):
    def mutate(payloads):
        for (api, params), rows in payloads.items():
            if api == 'daily':
                row = rows.pop(0)
                suspension = {'ts_code':row['ts_code'], 'trade_date':row['trade_date'], 'suspend_type':'S','suspend_timing':None}
        next(rows for (api,_),rows in payloads.items() if api=='suspend_d').append(suspension)
    admission, ref, _, _ = await archived_bundle(archive, mutate)
    inputs = await admission.admit(ref, datetime.now(timezone.utc))
    result = validate_and_aggregate(inputs, datetime.now(timezone.utc))
    assert result['quality']['coverage_by_industry']['801780']['constituent_count'] == 2
    assert result['quality']['coverage_by_industry']['801780']['sample_count'] == 1
    assert [row['industry_code'] for row in result['metrics']] == ['801120']


@pytest.mark.parametrize('kind', ['missing_child_plan', 'wrong_profile', 'wrong_release', 'future_time', 'forged_signature'])
async def test_signed_manifest_does_not_bypass_scope_time_or_authentication(archive, kind):
    admission, ref, bundle, _ = await archived_bundle(archive)
    if kind == 'missing_child_plan': bundle['memberships']['801780']['children']={}
    if kind == 'wrong_profile': bundle['profile_ref']='f'*64
    if kind in ('wrong_release','future_time'):
        receipt=archive.read_signed('receipt',bundle['daily'])
        if kind=='wrong_release': receipt['image_sha256']='e'*64
        else: receipt['completed_at']='2999-01-01T00:00:00+00:00'
        bundle['daily']=archive.write_signed('receipt',receipt)
    ref=archive.write_signed('bundle',bundle)
    if kind=='forged_signature':
        raw=canonical({'version':1,'payload':bundle,'hmac_sha256':'0'*64})
        ref=archive._write('bundle',raw)
    if kind == 'missing_child_plan':
        inputs=await admission.admit(ref,datetime.now(timezone.utc))
        assert '801780' in inputs.membership_source_failures
        assert '801120' in inputs.membership
    else:
        with pytest.raises(SourceFailure):
            await admission.admit(ref,datetime.now(timezone.utc))


async def test_archived_payload_tamper_and_missing_file_are_rejected(archive, tmp_path):
    admission, ref, bundle, _ = await archived_bundle(archive)
    receipt=archive.read_signed('receipt',bundle['daily'])
    raw=tmp_path/'private'/('raw-'+receipt['payload_sha256'])
    original=raw.read_bytes()
    raw.write_bytes(original.replace(b'11',b'88',1))
    with pytest.raises(SourceFailure): await admission.admit(ref,datetime.now(timezone.utc))
    raw.unlink()
    with pytest.raises(SourceFailure): await admission.admit(ref,datetime.now(timezone.utc))


async def test_market_closed_is_explicit_and_does_not_admit_daily(archive):
    def mutate(payloads):
        for (api,_),rows in payloads.items():
            if api=='trade_cal': rows[0]['is_open']=0
    admission, ref, _, _=await archived_bundle(archive,mutate)
    with pytest.raises(SourceFailure,match='market_closed'): await admission.admit(ref,datetime.now(timezone.utc))


@pytest.mark.parametrize('status,category', [(401,'credential_invalid'),(403,'permission_denied'),
                                          (429,'rate_limited'),(500,'provider_error'),(302,'provider_error')])
async def test_transport_errors_have_stable_private_receipts(archive,status,category,caplog):
    transport=httpx.MockTransport(lambda request:httpx.Response(status,text='never-log-this-token'))
    client=ArchivedTushareClient('never-log-this-token',archive,FixturePermit(),**IDENTITY,transport=transport)
    with pytest.raises(SourceFailure) as failure:
        await client.fetch(uuid4(),'daily',{'trade_date':'20261116'})
    assert failure.value.category==category
    receipt=archive.read_signed('receipt',failure.value.receipt_ref)
    assert receipt['http_status']==status and receipt['error_category']==category
    assert 'never-log-this-token' not in caplog.text and 'token' not in receipt


@pytest.mark.parametrize('permit_value',[False,None,1,'yes'])
async def test_missing_unconfirmed_or_replayed_budget_never_sends_http(archive,permit_value):
    handler=Mock(side_effect=AssertionError('must not send'))
    permit=Mock();permit.account_ref=IDENTITY['account_ref'];permit.reserve=AsyncMock(return_value=permit_value)
    client=ArchivedTushareClient('fixture',archive,permit,**IDENTITY,transport=httpx.MockTransport(handler))
    with pytest.raises(SourceFailure,match='request_not_reserved'):
        await client.fetch(uuid4(),'daily',{'trade_date':'20261116'})
    handler.assert_not_called()


async def test_no_permit_is_fail_closed_before_http(archive):
    handler=Mock(side_effect=AssertionError('must not send'))
    client=ArchivedTushareClient('fixture',archive,None,**IDENTITY,transport=httpx.MockTransport(handler))
    with pytest.raises(SourceFailure,match='request_budget_required'):
        await client.fetch(uuid4(),'daily',{'trade_date':'20261116'})
    handler.assert_not_called()


@pytest.mark.parametrize('payload', [b'{"code":0,"code":0}', b'{"code":true}',
    b'{"code":0,"data":{"fields":["ts_code","ts_code"],"items":[]}}',
    b'{"code":0,"data":{"fields":null,"items":[]}}',
    b'{"code":0,"data":{"fields":[],"items":[[]]}}', b'[]', b'NaN'])
def test_invalid_json_and_schema_cannot_be_success(payload):
    assert parse_response('daily',200,payload)[2]=='response_schema_invalid'


def test_provider_error_text_is_not_guessed_as_a_permission_error():
    raw=canonical({'code':-12345,'msg':'permission denied TOKEN'})
    assert parse_response('daily',200,raw)==([],-12345,'provider_error')


@pytest.mark.parametrize('api,size',[('daily',6000),('index_member_all',2000)])
def test_row_limit_boundary_is_truncation_not_completeness(api,size):
    raw=canonical({'code':0,'data':{'fields':list(FIELDS[api]),'items':[[None]*len(FIELDS[api])]*size}})
    assert parse_response(api,200,raw)[2]=='truncation_suspected'


def test_archive_rejects_public_directory_symlink_and_path_references(tmp_path):
    public=tmp_path/'public';public.mkdir(mode=0o755);public.chmod(0o755)
    with pytest.raises(ArchiveError,match='PRIVATE_DIRECTORY'):PrivateSourceArchive(public,KEY)
    link=tmp_path/'link';link.symlink_to(public,target_is_directory=True)
    with pytest.raises(ArchiveError,match='SYMLINK'):PrivateSourceArchive(link,KEY)
    with PrivateSourceArchive(tmp_path/'private',KEY) as store:
        with pytest.raises(ArchiveError,match='REFERENCE'):store.read_raw('../secret')
        ref=hashlib.sha256(b'fixture').hexdigest()
        (tmp_path/'private'/('raw-'+ref)).symlink_to(public)
        with pytest.raises(ArchiveError):store.read_raw(ref)


async def test_parallel_archive_writers_do_not_overwrite_or_leave_temporary_links(tmp_path):
    import asyncio
    root=tmp_path/'private'
    first=PrivateSourceArchive(root,KEY)
    second=PrivateSourceArchive(root,KEY)
    try:
        refs=await asyncio.gather(*(asyncio.to_thread((first if n%2 else second).write_raw,b'one payload')
                                    for n in range(20)))
        assert len(set(refs))==1 and first.read_raw(refs[0])==b'one payload'
        assert not list(root.glob('.tmp-*'))
        assert os.stat(root/('raw-'+refs[0])).st_nlink==1
    finally:
        first.close();second.close()


@pytest.mark.parametrize('kind',['timeout','encoding','oversize','budget_exception','cancelled'])
async def test_bounded_transport_does_not_retry_on_failures(archive,kind):
    import asyncio
    from app.services.industry_source_archive import MAX_BYTES
    calls=0
    async def handler(request):
        nonlocal calls
        calls+=1
        if kind=='timeout':raise httpx.ReadTimeout('never-log-private-error')
        if kind=='cancelled':raise asyncio.CancelledError()
        if kind=='encoding':return httpx.Response(200,stream=httpx.ByteStream(b'encoded'),headers={'content-encoding':'br'})
        return httpx.Response(200,content=b'x'*(MAX_BYTES+1))
    permit=FixturePermit()
    if kind=='budget_exception':
        permit.reserve=AsyncMock(side_effect=RuntimeError('synthetic ledger failure'))
    client=ArchivedTushareClient('fixture',archive,permit,**IDENTITY,transport=httpx.MockTransport(handler))
    expected=asyncio.CancelledError if kind=='cancelled' else SourceFailure
    with pytest.raises(expected) as failure:await client.fetch(uuid4(),'daily',{'trade_date':'20261116'})
    if kind=='encoding':assert failure.value.category=='unsupported_content_encoding'
    assert calls==(0 if kind=='budget_exception' else 1)


@pytest.mark.parametrize('kind',['response_incomplete','request_reused','request_params','raw_size'])
async def test_authenticated_receipts_still_require_their_full_request_and_response(archive,kind):
    admission,ref,bundle,_=await archived_bundle(archive)
    receipt=archive.read_signed('receipt',bundle['daily'])
    if kind=='response_incomplete':receipt['response_complete']=False
    if kind=='request_reused':receipt['request_id']=archive.read_signed('receipt',bundle['calendar'])['request_id']
    if kind=='request_params':receipt['params']['trade_date']='20000101'
    if kind=='raw_size':receipt['row_count']+=1
    bundle['daily']=archive.write_signed('receipt',receipt)
    ref=archive.write_signed('bundle',bundle)
    with pytest.raises(SourceFailure):await admission.admit(ref,datetime.now(timezone.utc))


async def test_invalid_api_and_extra_params_do_not_reserve_or_send(archive):
    handler=Mock(side_effect=AssertionError('must not send'))
    permit=Mock();permit.account_ref=IDENTITY['account_ref'];permit.reserve=AsyncMock(return_value=True)
    client=ArchivedTushareClient('fixture',archive,permit,**IDENTITY,transport=httpx.MockTransport(handler))
    for api,params in [('https://other.test',{}),('daily',{'trade_date':'20261116','offset':'1'}),
                       ('index_member_all',{'l1_code':'801780.SI','is_new':'Y','token':'fixture'})]:
        with pytest.raises(SourceFailure,match='request_invalid'):await client.fetch(uuid4(),api,params)
    handler.assert_not_called();permit.reserve.assert_not_awaited()


async def test_a_consumed_timed_out_request_is_not_automatically_executed_twice(archive):
    calls=0
    async def handler(request):
        nonlocal calls
        calls+=1
        raise httpx.ReadTimeout('synthetic timeout')
    permit=FixturePermit()
    client=ArchivedTushareClient('fixture',archive,permit,**IDENTITY,transport=httpx.MockTransport(handler))
    request=uuid4()
    with pytest.raises(SourceFailure,match='transport_timeout'):
        await client.fetch(request,'daily',{'trade_date':'20261116'})
    with pytest.raises(SourceFailure,match='request_not_reserved'):
        await client.fetch(request,'daily',{'trade_date':'20261116'})
    assert calls==1


def test_response_row_width_is_checked_against_requested_fields():
    raw=canonical({'code':0,'data':{'fields':list(FIELDS['daily']),'items':[['600001.SH']]}})
    assert parse_response('daily',200,raw)[2]=='response_schema_invalid'


@pytest.mark.parametrize('more,category',[(True,'truncation_suspected'),(1,'response_schema_invalid'),
                                         ('false','response_schema_invalid'),(None,'response_schema_invalid')])
def test_explicit_continuation_cannot_be_mistaken_for_complete_rows(more,category):
    raw=canonical({'code':0,'data':{'fields':list(FIELDS['daily']),'items':[],'has_more':more}})
    assert parse_response('daily',200,raw)[2]==category


async def test_budget_for_a_different_account_cannot_authorize_source_access(archive):
    permit=FixturePermit();permit.account_ref='f'*64
    with pytest.raises(SourceFailure,match='request_budget_scope_invalid'):
        ArchivedTushareClient('fixture',archive,permit,**IDENTITY)


def test_archive_writes_are_idempotent_across_two_processes(tmp_path):
    import subprocess
    import sys
    root=tmp_path/'private'
    with PrivateSourceArchive(root,KEY) as archive:
        worker="""from pathlib import Path
import sys
from app.services.industry_source_archive import PrivateSourceArchive
with PrivateSourceArchive(Path(sys.argv[1]), b'isolated-source-archive-key-000001') as archive:
    for _ in range(25):
        ref = archive.write_raw(b'parallel synthetic payload')
    print(ref)
"""
        commands=[subprocess.Popen([sys.executable,'-c',worker,str(root)],stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,text=True) for _ in range(2)]
        try:
            outputs=[process.communicate(timeout=10) for process in commands]
            assert [process.returncode for process in commands]==[0,0],outputs
            refs=[output[0].strip() for output in outputs]
            assert len(set(refs))==1 and archive.read_raw(refs[0])==b'parallel synthetic payload'
            assert not list(root.glob('.tmp-*'))
        finally:
            for process in commands:
                if process.poll() is None:process.kill();process.wait(timeout=5)


async def test_cancelled_http_stays_cancelled_when_ledger_settlement_is_unavailable(archive):
    import asyncio
    permit=FixturePermit()
    permit.outcome=AsyncMock(side_effect=RuntimeError('synthetic unavailable ledger'))
    async def handler(request):raise asyncio.CancelledError()
    client=ArchivedTushareClient('fixture',archive,permit,**IDENTITY,transport=httpx.MockTransport(handler))
    with pytest.raises(asyncio.CancelledError):await client.fetch(uuid4(),'daily',{'trade_date':'20261117'})
    assert len(permit.keys)==1
