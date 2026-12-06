"""Real isolated PostgreSQL + authenticated synthetic source archive."""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.datasource.industry_source_client import SourceFailure
from app.models.industry_publication import IndustryCollectionRun as Run, IndustryPublication as Publication
from app.models.industry_publication import IndustryPublicationEvent as Event, IndustryPublicationHead as Head
from app.services.industry_publication_quality import RecordedInputs, digest
from app.services.industry_publication_repository import IndustryPublicationRepository, PublicationStateError
from app.services.industry_publication_reader import read_publication
from app.services.industry_source_archive import PrivateSourceArchive
from tests.industry_source_fixtures import KEY, archived_bundle
from tests.test_industry_publication_transactions import v2_db  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_round2_turns import turn_env, turn_app  # noqa: F401


async def prepared(tmp_path, sessions):
    archive=PrivateSourceArchive(tmp_path/'private',KEY)
    admission, ref, bundle, _=await archived_bundle(archive)
    repo=IndustryPublicationRepository(sessions,enabled=True,admission=admission)
    data=await admission.admit(ref,datetime.now(timezone.utc))
    claim=await repo.claim(uuid4(),data.trade_date,digest('approved synthetic source configuration'))
    return archive, admission, repo, claim, data, bundle


async def test_authenticated_source_sealing_and_publication_replay(v2_db,tmp_path):
    archive, admission, repo, claim, data, bundle=await prepared(tmp_path,v2_db)
    try:
        pub=await repo.seal_recorded_inputs(claim,data)
        event=await repo.promote(claim,pub,environment='production',expected_generation=0,
                                 actor='fixture:operator',reason='synthetic source acceptance')
        assert await repo.seal_recorded_inputs(claim,data)==pub
        replay=await repo.promote(claim,pub,environment='production',expected_generation=0,
                                 actor='fixture:operator',reason='lost response replay')
        assert replay['available_at']==event['available_at'] and replay['replayed']
        async with v2_db() as db:
            snapshot=await read_publication(db,datetime.now(timezone.utc))
            assert snapshot['scope']['batch_id']==str(pub)
            assert len(snapshot['records'])==2
            assert await db.scalar(select(func.count()).select_from(Event))==1
    finally:archive.close()


async def test_source_binding_rejection_is_a_terminal_recorded_admission_failure(v2_db,tmp_path):
    archive, admission, repo, claim, data, bundle=await prepared(tmp_path,v2_db)
    try:
        changed=data.model_dump(mode='python');changed['quote_rows'][0]['close']=888.88
        with pytest.raises(SourceFailure,match='archived_input_binding_mismatch'):
            await repo.seal_recorded_inputs(claim,RecordedInputs.model_validate(changed))
        async with v2_db() as db:
            run=await db.get(Run,claim.run_id)
            assert run.status=='quality_rejected' and run.phase=='admission'
            assert run.reason_code=='SOURCE_ADMISSION_REJECTED' and run.finished_at
            assert run.quality['source_error_category']=='archived_input_binding_mismatch'
            assert await db.scalar(select(func.count()).select_from(Publication))==0
            assert await db.scalar(select(func.count()).select_from(Head))==0
    finally:archive.close()


async def test_missing_archive_blocks_promote_and_rollback_without_moving_head(v2_db,tmp_path):
    archive, admission, repo, claim, data, bundle=await prepared(tmp_path,v2_db)
    try:
        pub=await repo.seal_recorded_inputs(claim,data)
        receipt=archive.read_signed('receipt',bundle['daily'])
        raw=tmp_path/'private'/('raw-'+receipt['payload_sha256'])
        original=raw.read_bytes();raw.unlink()
        with pytest.raises(SourceFailure):
            await repo.promote(claim,pub,environment='production',expected_generation=0,
                               actor='fixture:operator',reason='must refuse missing archive')
        with pytest.raises(SourceFailure):
            await repo.change_head(data.trade_date,pub,environment='production',expected_generation=0,
                                   event_id=uuid4(),actor='fixture:operator',reason='must not bypass via rollback')
        async with v2_db() as db:
            assert await db.scalar(select(func.count()).select_from(Event))==0
            assert await db.scalar(select(func.count()).select_from(Head))==0
        raw.write_bytes(original);raw.chmod(0o600)
        await repo.promote(claim,pub,environment='production',expected_generation=0,
                           actor='fixture:operator',reason='restored same immutable original')
    finally:archive.close()


@pytest.mark.parametrize('protocol',['messages','messages/stream'])
async def test_archived_sources_reach_chat_and_old_evidence_survives_source_loss(
        v2_db,turn_env,tmp_path,monkeypatch,protocol):
    from app.core.config import settings
    sessions,_,owner,outsider,sid=turn_env
    archive, admission, repo, claim, data, bundle=await prepared(tmp_path,v2_db)
    try:
        pub=await repo.seal_recorded_inputs(claim,data)
        await repo.promote(claim,pub,environment='production',expected_generation=0,
                           actor='fixture:operator',reason='synthetic archived chat acceptance')
        monkeypatch.setattr(settings,'industry_publication_read_v2_enabled',True)
        route=f'/api/v1/chat/sessions/{sid}'
        body={'content':'今天哪些行业值得关注','client_turn_id':str(uuid4())}
        async with turn_app(sessions,owner) as api,turn_app(sessions,outsider) as foreign:
            assert (await api.post(f'{route}/{protocol}',json=body)).status_code==200
            reply=(await api.post(f'{route}/messages',json=body)).json()
            path=f"{route}/messages/{reply['assistant_message_id']}/evidence"
            evidence=(await api.get(path)).json()['payload']
            assert evidence['scope']['batch_id']==str(pub) and evidence['version']==5
            assert data.archive_bundle_ref not in str(evidence) and 'raw_ref' not in str(evidence)
            for raw in (tmp_path/'private').glob('raw-*'):raw.unlink()
            assert (await api.get(path)).json()['payload']==evidence
            assert (await api.get(route)).json()['messages'][-1]['metadata']==reply['metadata']
            assert (await foreign.get(path)).status_code==404
    finally:archive.close()


async def test_lost_response_recovery_does_not_require_source_republication(v2_db,tmp_path):
    archive,admission,repo,claim,data,bundle=await prepared(tmp_path,v2_db)
    try:
        pub=await repo.seal_recorded_inputs(claim,data)
        first=await repo.promote(claim,pub,environment='production',expected_generation=0,
                                actor='fixture:operator',reason='original accepted promotion')
        receipt=archive.read_signed('receipt',bundle['daily'])
        (tmp_path/'private'/('raw-'+receipt['payload_sha256'])).unlink()
        assert await repo.seal_recorded_inputs(claim,data)==pub
        replay=await repo.promote(claim,pub,environment='production',expected_generation=0,
                                 actor='fixture:operator',reason='recover committed receipt')
        assert replay['replayed'] and replay['available_at']==first['available_at']
        with pytest.raises(SourceFailure):
            await repo.change_head(data.trade_date,pub,environment='production',expected_generation=1,
                                   event_id=uuid4(),actor='fixture:operator',reason='new publication action must still verify')
        async with v2_db() as db:
            assert await db.scalar(select(func.count()).select_from(Event))==1
    finally:archive.close()


async def test_per_sector_source_failure_keeps_a_verified_sector_and_a_replayable_hash(v2_db,tmp_path):
    from app.models.industry_publication import IndustryMembershipVersion as Members
    from app.models.industry_publication import IndustryQuoteBatch as Quotes, IndustryQuoteRow
    with PrivateSourceArchive(tmp_path/'private',KEY) as archive:
        def mutate(payloads):
            for (api,params),rows in payloads.items():
                if api=='index_member_all' and dict(params).get('l2_code')=='801781.SI':rows.pop()
        admission,ref,bundle,_=await archived_bundle(archive,mutate)
        data=await admission.admit(ref,datetime.now(timezone.utc))
        repo=IndustryPublicationRepository(v2_db,enabled=True,admission=admission)
        claim=await repo.claim(uuid4(),data.trade_date,digest('partial source fixture'))
        pub=await repo.seal_recorded_inputs(claim,data)
        await repo.promote(claim,pub,environment='production',expected_generation=0,
                           actor='fixture:operator',reason='verified partial scope only')
        async with v2_db() as db:
            publication=await db.get(Publication,pub)
            membership=await db.get(Members,publication.membership_id)
            quotes=await db.get(Quotes,publication.quote_batch_id)
            rows=(await db.scalars(select(IndustryQuoteRow).where(IndustryQuoteRow.batch_id==quotes.id))).all()
            reconstructed={**membership.payload,**quotes.metadata_payload,
                'trade_date':data.trade_date.isoformat(),'dataset_key':publication.dataset_key,
                'calculation_version':publication.calculation_version,
                'quotes':{row.ts_code:row.values for row in rows}}
            assert digest(reconstructed)==publication.input_hash
            snapshot=await read_publication(db,datetime.now(timezone.utc))
            assert [row['industry_code'] for row in snapshot['records']]==['801120']
            assert publication.payload['quality']['failed_industries']['801780']=='MEMBERSHIP_SOURCE_REJECTED'
