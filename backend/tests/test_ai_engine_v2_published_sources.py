"""Real private archives + PG, synthetic HTTP/documents; no supplier acceptance."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.published_sources import PublishedSourceAdapter, REQUIRED_ENDPOINTS
from app.services.industry_publication_quality import digest, validate_and_aggregate
from app.services.industry_source_archive import PrivateSourceArchive
from tests.industry_source_fixtures import KEY, IDENTITY, archived_bundle
from tests.test_ai_engine_v2_postgres import database


@pytest_asyncio.fixture
async def source_database(database, tmp_path):
    sessions, owner, other, _ = database
    tables = ('industry_publication_events','industry_quote_rows','industry_publications','industry_quote_batches')
    async with sessions.begin() as db:
        await db.execute(text('''CREATE TABLE industry_quote_batches(id uuid PRIMARY KEY,
            trade_date date,content_hash text,fetched_at timestamptz,metadata_payload jsonb)'''))
        await db.execute(text('''CREATE TABLE industry_quote_rows(batch_id uuid,ts_code text,
            values jsonb,row_hash text,PRIMARY KEY(batch_id,ts_code))'''))
        await db.execute(text('''CREATE TABLE industry_publications(id uuid PRIMARY KEY,
            dataset_key text,trade_date date,revision int,quote_batch_id uuid,
            input_hash text,output_hash text,payload jsonb,policy_version text,
            calculation_version text,observed_at timestamptz,validated_at timestamptz,sealed_at timestamptz)'''))
        await db.execute(text('''CREATE TABLE industry_publication_events(environment text,
            dataset_key text,trade_date date,generation bigint,to_publication_id uuid,occurred_at timestamptz)'''))
    try:
        with PrivateSourceArchive(tmp_path/'sources', KEY) as archive:
            admission, ref, bundle, _ = await archived_bundle(archive)
            cutoff = datetime.now(timezone.utc)
            inputs = await admission.admit(ref, cutoff)
            candidate = validate_and_aggregate(inputs, cutoff)
            content = candidate['inputs']
            metadata = {k:content[k] for k in ('quote_source','units','calendar','calendar_source',
                'security_master_ref','security_master_codes','excluded_quotes','archive_bundle_ref')}
            publication, batch = uuid4(), uuid4()
            observed = datetime.fromisoformat(candidate['observed_at'])
            payload = {'metrics':candidate['metrics'],'quality':candidate['quality']}
            async with sessions.begin() as db:
                await db.execute(text('''INSERT INTO industry_quote_batches VALUES
                    (:id,:day,:hash,:fetched,CAST(:metadata AS jsonb))'''), {
                    'id':batch,'day':inputs.trade_date,'fetched':inputs.quote_source.observed_at,
                    'hash':digest({'metadata':metadata,'rows':content['quotes']}),'metadata':json.dumps(metadata),
                })
                for code, values in content['quotes'].items():
                    await db.execute(text('''INSERT INTO industry_quote_rows VALUES
                        (:id,:code,CAST(:values AS jsonb),:hash)'''),
                        {'id':batch,'code':code,'values':json.dumps(values),'hash':digest(values)})
                await db.execute(text('''INSERT INTO industry_publications VALUES
                    (:id,:dataset,:day,1,:batch,:input,:output,CAST(:payload AS jsonb),
                     :policy,:calculation,:observed,:validated,:sealed)'''), {
                    'id':publication,'dataset':candidate['dataset_key'],'day':inputs.trade_date,'batch':batch,
                    'input':candidate['input_hash'],'output':candidate['output_hash'],'payload':json.dumps(payload),
                    'policy':candidate['policy_version'],'calculation':candidate['calculation_version'],
                    'observed':observed,'validated':observed+timedelta(seconds=1),'sealed':observed+timedelta(seconds=2),
                })
                await db.execute(text('''INSERT INTO industry_publication_events VALUES
                    ('shadow',:dataset,:day,1,:id,:at)'''), {
                    'dataset':candidate['dataset_key'],'day':inputs.trade_date,'id':publication,
                    'at':observed+timedelta(seconds=3),
                })
            document = archive.write_raw(b'Synthetic review document; not a supplier agreement.')
            review = {'kind':'source_use_review.v1','account_ref':IDENTITY['account_ref'],
                'scope':'website_display','reviewer_ref':'isolated-review-fixture',
                'reviewed_at':(cutoff-timedelta(hours=1)).isoformat(),
                'valid_from':(cutoff-timedelta(days=2)).isoformat(),
                'valid_until':(cutoff+timedelta(days=1)).isoformat(),
                'owner_ids':[str(owner)],'endpoints':sorted(REQUIRED_ENDPOINTS),
                'environments':['shadow'],'supplier_document_ref':document}
            grant = archive.write_signed('bundle', review)
            adapter = PublishedSourceAdapter(sessions, admission, source_use_review_ref=grant)
            args = {'owner_id':owner,'publication_id':publication,'entity_id':'CN/SSE/600001','as_of':cutoff}
            yield sessions, adapter, args, archive, admission, review, bundle, batch, other
    finally:
        async with sessions.begin() as db:
            for table in tables:
                await db.execute(text(f'DROP TABLE {table}'))


async def test_read_quote_reconstructs_archive_and_keeps_units_and_time_unknown(source_database, monkeypatch):
    sessions, adapter, args, _, admission, *_ = source_database
    original = admission.admit
    async def outside_transaction(*a):
        assert sessions.kw['bind'].pool.checkedout() == 0
        return await original(*a)
    monkeypatch.setattr(admission,'admit',outside_transaction)
    result = await adapter.read_quote(**args)
    assert result.values['close'] == '11' and result.close_unit == 'CNY'
    assert result.units['amount'] == 'CNY_thousand' and result.units['pct_chg'] == '%'
    assert result.source_time is None and result.freshness == 'unknown'
    assert result.publication_id == args['publication_id']
    with pytest.raises(TypeError):
        result.values['close'] = '888.88'
    assert sessions.kw['bind'].pool.checkedout() == 0


@pytest.mark.parametrize('kind',['owner','account','expired','endpoint','environment','extra_approved_flag'])
async def test_source_use_scope_cannot_be_claimed_by_flags_or_another_owner(source_database, kind):
    _, adapter, args, archive, admission, review, _, _, other = source_database
    if kind == 'owner':args = {**args,'owner_id':other}
    if kind == 'account':review['account_ref'] = 'different-operator-account'
    if kind == 'expired':review['valid_until'] = (args['as_of']-timedelta(seconds=1)).isoformat()
    if kind == 'endpoint':review['endpoints'].remove('daily')
    if kind == 'environment':review['environments'] = ['production']
    if kind == 'extra_approved_flag':review['approved'] = True
    ref = archive.write_signed('bundle',review)
    adapter = PublishedSourceAdapter(adapter.sessions, admission, source_use_review_ref=ref)
    with pytest.raises(RuntimeFailure):
        await adapter.read_quote(**args)


@pytest.mark.parametrize('kind',['revoked','other_revision','future_event'])
async def test_publication_membership_uses_events_at_cutoff_without_fallback(source_database, kind):
    sessions, adapter, args, *_ = source_database
    async with sessions.begin() as db:
        if kind == 'future_event':
            await db.execute(text("UPDATE industry_publication_events SET occurred_at=:at"),
                             {'at':args['as_of']+timedelta(days=1)})
        else:
            await db.execute(text('UPDATE industry_publication_events SET to_publication_id=:id'),
                             {'id':None if kind=='revoked' else uuid4()})
    with pytest.raises(RuntimeFailure, match='PUBLICATION_NOT_CURRENT_AT_CUTOFF'):
        await adapter.read_quote(**args)


@pytest.mark.parametrize('kind',['wrong_close_and_hash','other_row_missing','metadata','payload','future_seal'])
async def test_signed_archive_not_db_hash_alone_is_the_binding_authority(source_database, kind):
    sessions, adapter, args, _, _, _, _, batch, _ = source_database
    async with sessions.begin() as db:
        if kind == 'wrong_close_and_hash':
            values = dict((await db.scalar(text("SELECT values FROM industry_quote_rows WHERE ts_code='600001.SH'"))))
            values['close'] = '888.88'
            await db.execute(text("UPDATE industry_quote_rows SET values=CAST(:v AS jsonb),row_hash=:h WHERE ts_code='600001.SH'"),
                             {'v':json.dumps(values),'h':digest(values)})
        elif kind == 'other_row_missing':
            await db.execute(text("DELETE FROM industry_quote_rows WHERE ts_code='600002.SH'"))
        elif kind == 'metadata':
            await db.execute(text("UPDATE industry_quote_batches SET metadata_payload='{}'::jsonb"))
        elif kind == 'payload':
            await db.execute(text("UPDATE industry_publications SET payload=jsonb_set(payload,'{metrics,0,avg_change_pct}','\"888.88\"')"))
        else:
            await db.execute(text('UPDATE industry_publications SET sealed_at=:at'),
                             {'at':args['as_of']+timedelta(days=1)})
    with pytest.raises(RuntimeFailure, match='PUBLISHED_SOURCE_NOT_ADMITTED'):
        await adapter.read_quote(**args)


@pytest.mark.parametrize('kind',['source_raw','review_document','review_signature'])
async def test_original_files_are_required_even_if_publication_is_sealed(source_database, kind):
    _, adapter, args, archive, _, review, bundle, *_ = source_database
    if kind == 'source_raw':
        receipt = archive.read_signed('receipt',bundle['daily'])
        # Fixture files are private and local; deletion simulates lost originals.
        import os
        os.unlink('raw-'+receipt['payload_sha256'], dir_fd=archive._fd)
    elif kind == 'review_document':
        import os
        os.unlink('raw-'+review['supplier_document_ref'], dir_fd=archive._fd)
    else:
        adapter.review_ref = 'f'*64
    with pytest.raises(RuntimeFailure):
        await adapter.read_quote(**args)


async def test_wrong_exchange_is_not_guessed_from_code_prefix(source_database):
    _, adapter, args, *_ = source_database
    with pytest.raises(RuntimeFailure, match='PUBLISHED_QUOTE_NOT_AVAILABLE'):
        await adapter.read_quote(**{**args,'entity_id':'CN/SZSE/600001'})
