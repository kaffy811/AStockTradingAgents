"""Real isolated PostgreSQL; only synthetic recordings and controlled time."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import func, select, text, update, delete
from sqlalchemy.exc import DBAPIError

from app.models.industry_publication import (IndustryCollectionRun as Run,
    IndustryMembershipVersion as Members, IndustryQuoteBatch as Quotes,
    IndustryQuoteRow, IndustryPublication as Publication,
    IndustryPublicationHead as Head, IndustryPublicationEvent as Event)
from app.services.industry_publication_quality import RecordedInputs, QualityRejected, DATASET, digest
from app.services.industry_publication_repository import IndustryPublicationRepository, PublicationStateError, SCHEMA
from app.services.industry_publication_reader import read_publication
from tests.industry_v2_fixtures import inputs_for, SyntheticRecordingAdmission
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401


def migration():
    return ScriptDirectory(str(Path(__file__).resolve().parents[1] / 'alembic')).get_revision(SCHEMA).module


@pytest.fixture
async def v2_db(isolated_pg):
    sessions, _ = isolated_pg
    def install(conn):
        with Operations.context(MigrationContext.configure(conn)):
            ScriptDirectory(str(Path(__file__).resolve().parents[1] / 'alembic')).get_revision('i3d4e5f6g7h8').module.upgrade()
            migration().upgrade()
    async with sessions.begin() as db:
        connection = await db.connection()
        await connection.run_sync(install)
        await db.execute(text('CREATE TABLE alembic_version(version_num varchar(32) PRIMARY KEY)'))
        await db.execute(text('INSERT INTO alembic_version VALUES (:version)'), {'version': SCHEMA})
    return sessions


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    async def __call__(self, db):
        return self.now

    def advance(self, minutes=11):
        self.now += timedelta(minutes=minutes)


def repository(sessions):
    clock = Clock()
    return IndustryPublicationRepository(sessions, enabled=True, admission=SyntheticRecordingAdmission(), _clock=clock), clock


async def candidate(repo, data=None):
    data = data or inputs_for()
    claim = await repo.claim(uuid4(), data.trade_date, digest({'fixture': 'approved'}))
    return claim, await repo.seal_recorded_inputs(claim, data)


async def test_disabled_repository_stops_before_opening_any_db_session():
    sessions = Mock(side_effect=AssertionError('must not connect'))
    repo = IndustryPublicationRepository(sessions)
    with pytest.raises(PublicationStateError, match='DISABLED'):
        await repo.claim(uuid4(), inputs_for().trade_date, digest('fixture'))
    sessions.assert_not_called()


async def test_no_verified_l1_leaves_no_publication_or_head(v2_db):
    repo, _ = repository(v2_db)
    data = inputs_for().model_dump(mode='python'); data['membership'] = {}
    data = RecordedInputs.model_validate(data)
    claim = await repo.claim(uuid4(), data.trade_date, digest('rejected-fixture'))
    with pytest.raises(QualityRejected, match='NO_VERIFIED_L1'):
        await repo.seal_recorded_inputs(claim, data)
    async with v2_db() as db:
        run = await db.get(Run, claim.run_id)
        assert run.status == 'quality_rejected' and run.finished_at is not None
        assert await db.scalar(select(func.count()).select_from(Publication)) == 0
        assert await db.scalar(select(func.count()).select_from(Head)) == 0
        assert await db.scalar(select(func.count()).select_from(Event)) == 0


async def test_sealed_shadow_does_not_gain_production_availability(v2_db):
    repo, clock = repository(v2_db)
    claim, pub = await candidate(repo)
    async with v2_db() as db:
        assert (await read_publication(db, clock.now))['records'] == []
    await repo.promote(claim, pub, expected_generation=0, actor='fixture:operator', reason='shadow validation')
    async with v2_db() as db:
        assert (await read_publication(db, clock.now))['records'] == []
        shadow = await read_publication(db, clock.now, environment='shadow')
        assert len(shadow['records']) == 2
        assert 'raw_ref' not in str(shadow)
    clock.advance(1)
    promoted = await repo.promote(claim, pub, environment='production', expected_generation=0,
                                  actor='fixture:operator', reason='explicit production acceptance')
    async with v2_db() as db:
        current = await read_publication(db, clock.now)
        assert current['scope']['published_at'] == promoted['available_at']
        assert current['scope']['batch_id'] == str(pub)


async def test_same_request_is_idempotent_across_two_db_connections(v2_db):
    repo, _ = repository(v2_db); data = inputs_for(); request = uuid4(); spec = digest('same-spec')
    first, second = await asyncio.gather(repo.claim(request, data.trade_date, spec), repo.claim(request, data.trade_date, spec))
    assert first.run_id == second.run_id
    assert sorted([first.should_collect, second.should_collect]) == [False, True]
    with pytest.raises(PublicationStateError, match='REQUEST_ID_CONFLICT'):
        await repo.claim(request, data.trade_date, digest('different-spec'))
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Run)) == 1


async def test_same_key_conflicting_dates_is_a_domain_conflict(v2_db):
    repo, _ = repository(v2_db)
    request, day = uuid4(), inputs_for().trade_date
    results = await asyncio.gather(
        repo.claim(request, day, digest('fixture')),
        repo.claim(request, day - timedelta(days=1), digest('fixture')),
        return_exceptions=True)
    assert sum(not isinstance(result, Exception) for result in results) == 1
    errors = [result for result in results if isinstance(result, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], PublicationStateError)
    assert str(errors[0]) == 'INDUSTRY_REQUEST_ID_CONFLICT'


async def test_retry_limits_do_not_count_replays_or_rejected_early_attempts(v2_db):
    repo, clock = repository(v2_db)
    day, request, spec = inputs_for().trade_date, uuid4(), digest('bounded fixture')
    first = await repo.claim(request, day, spec)
    await repo.cancel(first)
    with pytest.raises(PublicationStateError, match='RETRY_TOO_EARLY'):
        await repo.claim(uuid4(), day, spec)
    for _ in range(2):
        clock.advance()
        claim = await repo.claim(uuid4(), day, spec)
        await repo.cancel(claim)
    clock.advance()
    with pytest.raises(PublicationStateError, match='ATTEMPTS_EXHAUSTED'):
        await repo.claim(uuid4(), day, spec)
    replay = await repo.claim(request, day, spec)
    assert replay.run_id == first.run_id and not replay.should_collect
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Run)) == 3


async def test_sealed_input_hash_is_reconstructible_from_stored_versions(v2_db):
    repo, _ = repository(v2_db)
    _, pub = await candidate(repo)
    async with v2_db() as db:
        publication = await db.get(Publication, pub)
        membership = await db.get(Members, publication.membership_id)
        quotes = await db.get(Quotes, publication.quote_batch_id)
        rows = (await db.scalars(select(IndustryQuoteRow).where(
            IndustryQuoteRow.batch_id == quotes.id))).all()
        content = {**membership.payload, **quotes.metadata_payload,
            'trade_date': publication.trade_date.isoformat(), 'dataset_key': publication.dataset_key,
            'calculation_version': publication.calculation_version,
            'quotes': {row.ts_code: row.values for row in rows}}
        assert digest(content) == publication.input_hash


async def test_same_day_revision_and_asof_replay_preserve_previous_versions(v2_db):
    repo, clock = repository(v2_db)
    claim1, first = await candidate(repo)
    event1 = await repo.promote(claim1, first, environment='production', expected_generation=0,
                               actor='fixture:operator', reason='first')
    old_cutoff = clock.now
    async with v2_db() as db:
        old_snapshot = deepcopy(await read_publication(db, old_cutoff))
        original = (await db.get(Publication, first)).payload
    clock.advance()
    changed = inputs_for().model_dump(mode='python')
    for row in changed['quote_rows']:
        row.update(close=10.5, change=0.5, pct_chg=5)
    claim2, second = await candidate(repo, RecordedInputs.model_validate(changed))
    await repo.promote(claim2, second, environment='production', expected_generation=1,
                       actor='fixture:operator', reason='same day corrected input')
    async with v2_db() as db:
        assert (await db.get(Publication, first)).payload == original
        assert (await db.get(Publication, first)).revision == 1
        assert (await db.get(Publication, second)).revision == 2
        assert await read_publication(db, old_cutoff) == old_snapshot
        assert (await read_publication(db, clock.now))['scope']['batch_id'] == str(second)
        assert await db.scalar(select(func.count()).select_from(Event)) == 2
    # A lost response retry returns the original event; never moves the head back.
    replay = await repo.promote(claim1, first, environment='production', expected_generation=0,
                                actor='fixture:operator', reason='retry lost response')
    assert replay['replayed'] and replay['available_at'] == event1['available_at']
    async with v2_db() as db:
        assert (await read_publication(db, clock.now))['scope']['batch_id'] == str(second)


async def test_new_rejected_revision_cannot_hide_the_old_valid_head(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    await repo.promote(claim, pub, environment='production', expected_generation=0, actor='fixture:operator', reason='valid')
    clock.advance()
    invalid = inputs_for().model_dump(mode='python'); invalid['membership'] = {}
    invalid = RecordedInputs.model_validate(invalid)
    second = await repo.claim(uuid4(), invalid.trade_date, digest('new rejected input'))
    with pytest.raises(QualityRejected):
        await repo.seal_recorded_inputs(second, invalid)
    async with v2_db() as db:
        result = await read_publication(db, clock.now)
        assert result['scope']['batch_id'] == str(pub)
        assert (await db.get(Head, ('production', DATASET, invalid.trade_date))).generation == 1


async def test_expired_fencing_needs_explicit_recovery_and_cannot_publish(v2_db):
    repo, clock = repository(v2_db); data = inputs_for()
    first = await repo.claim(uuid4(), data.trade_date, digest('first'))
    clock.advance(16)
    with pytest.raises(PublicationStateError, match='RECOVERY_CONFIRMATION_REQUIRED'):
        await repo.claim(uuid4(), data.trade_date, digest('second'))
    async with v2_db.begin() as db:
        await db.execute(text("INSERT INTO industry_run_events(run_id,fencing_token,kind,actor,payload) VALUES(:id,:token,'death_confirmed','synthetic-state-test','{}')"), {'id':first.run_id,'token':first.fencing_token})
    second = await repo.claim(uuid4(), data.trade_date, digest('second'), recovered_run_id=first.run_id)
    assert second.fencing_token > first.fencing_token
    with pytest.raises(PublicationStateError, match='STALE_FENCING_TOKEN'):
        await repo.seal_recorded_inputs(first, data)
    await repo.seal_recorded_inputs(second, data)


async def test_cas_and_cancel_race_has_one_explicit_outcome(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    results = await asyncio.gather(repo.promote(claim, pub, environment='production', expected_generation=0,
        actor='fixture:operator', reason='race'), repo.cancel(claim), return_exceptions=True)
    async with v2_db() as db:
        run = await db.get(Run, claim.run_id)
        head = await db.get(Head, ('production', DATASET, run.trade_date))
        assert run.status in ('cancelled', 'published')
        assert (head is not None) == (run.status == 'published')
    assert not any(isinstance(r, DBAPIError) for r in results)


async def test_wrong_generation_does_not_append_an_event_or_change_head(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    with pytest.raises(PublicationStateError, match='HEAD_VERSION_CONFLICT'):
        await repo.promote(claim, pub, expected_generation=2, actor='fixture:operator', reason='stale read')
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Event)) == 0


async def test_commit_failure_rolls_back_head_event_and_run_together(v2_db):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    repo, _ = repository(v2_db)
    claim, pub = await candidate(repo)

    def fail_after_flush(session):
        # Fail after INSERT/UPDATE SQL has executed, immediately before COMMIT.
        session.flush()
        raise RuntimeError('synthetic commit failure')

    event.listen(Session, 'before_commit', fail_after_flush)
    try:
        with pytest.raises(RuntimeError, match='synthetic commit failure'):
            await repo.promote(claim, pub, environment='production', expected_generation=0,
                               actor='fixture:operator', reason='rollback acceptance')
    finally:
        event.remove(Session, 'before_commit', fail_after_flush)
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Event)) == 0
        assert await db.scalar(select(func.count()).select_from(Head)) == 0
        assert (await db.get(Run, claim.run_id)).status == 'ready'
        assert await db.scalar(select(func.count()).select_from(Head)) == 0


async def test_revoke_and_explicit_rollback_are_append_only(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    await repo.promote(claim, pub, environment='production', expected_generation=0, actor='fixture:operator', reason='initial')
    day = inputs_for().trade_date; clock.advance(1)
    await repo.change_head(day, None, environment='production', expected_generation=1,
        event_id=uuid4(), actor='fixture:operator', reason='revoke for investigation')
    async with v2_db() as db:
        assert (await read_publication(db, clock.now))['records'] == []
        assert await db.get(Publication, pub) is not None
    clock.advance(1)
    await repo.change_head(day, pub, environment='production', expected_generation=2,
        event_id=uuid4(), actor='fixture:operator', reason='explicit operator restoration')
    async with v2_db() as db:
        assert (await read_publication(db, clock.now))['scope']['batch_id'] == str(pub)
        assert await db.scalar(select(func.count()).select_from(Event)) == 3


async def test_database_blocks_immutable_mutation_unaudited_head_and_orphan_event(v2_db):
    repo, _ = repository(v2_db); claim, pub = await candidate(repo)
    await repo.promote(claim, pub, environment='production', expected_generation=0, actor='fixture:operator', reason='initial')
    for statement in (update(Publication).where(Publication.id == pub).values(input_hash='f' * 64),
                      delete(Publication).where(Publication.id == pub),
                      update(Head).values(generation=2),
                      update(Head).values(environment='shadow'), delete(Event)):
        with pytest.raises(DBAPIError):
            async with v2_db.begin() as db:
                await db.execute(statement)
    with pytest.raises(DBAPIError):
        async with v2_db.begin() as db:
            db.add(Event(id=uuid4(), environment='production', dataset_key=DATASET,
                trade_date=inputs_for().trade_date, generation=2, from_publication_id=pub,
                to_publication_id=pub, event_type='promote', actor='fixture:operator',
                reason='orphan event without atomic head movement', occurred_at=datetime.now(timezone.utc)))
    with pytest.raises(DBAPIError, match='HEAD_REQUIRES_EVENT'):
        async with v2_db.begin() as db:
            db.add(Event(id=uuid4(), environment='production', dataset_key=DATASET,
                trade_date=inputs_for().trade_date, generation=2, from_publication_id=None,
                to_publication_id=None, event_type='revoke', actor='fixture:operator',
                reason='incorrect previous pointer', occurred_at=datetime.now(timezone.utc)))
            await db.flush()
            await db.execute(update(Head).values(publication_id=None, generation=2))


async def test_downgrade_refuses_any_recorded_audit_data(v2_db):
    repo, _ = repository(v2_db)
    await repo.claim(uuid4(), inputs_for().trade_date, digest('retained audit'))
    def downgrade(conn):
        with Operations.context(MigrationContext.configure(conn)):
            migration().downgrade()
    with pytest.raises(DBAPIError, match='DATA_PRESENT_BLOCKS_DOWNGRADE'):
        async with v2_db.begin() as db:
            await (await db.connection()).run_sync(downgrade)
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Run)) == 1


async def test_empty_migration_roundtrip_is_allowed(v2_db):
    def roundtrip(conn):
        with Operations.context(MigrationContext.configure(conn)):
            migration().downgrade(); migration().upgrade()
    async with v2_db.begin() as db:
        await (await db.connection()).run_sync(roundtrip)
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Publication)) == 0


async def test_v2_read_mode_never_silently_uses_legacy_batches(v2_db, monkeypatch):
    from app.core.config import settings
    from app.services.industry_market_brief import read_industry_market
    from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
    from tests.test_industry_market_brief import fixture
    from app.services.shared_daily import batch_hash
    batch, quotes = fixture(inputs_for().trade_date)
    batch.fetched_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    batch.published_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    batch.input_hash = batch_hash(batch.trade_date, quotes, batch.coverage)
    async with v2_db.begin() as db:
        connection = await db.connection()
        for model in (SharedDailyBatch, SharedDailyQuote):
            await connection.run_sync(lambda conn: model.__table__.create(conn, checkfirst=True))
        db.add(SharedDailyBatch(id=batch.id, trade_date=batch.trade_date, state='published',
            attempts=1, requests={}, coverage=batch.coverage, input_hash=batch.input_hash,
            fetched_at=batch.fetched_at, published_at=batch.published_at))
        await db.flush()
        db.add_all(SharedDailyQuote(batch_id=batch.id, ts_code=symbol, values=values)
                   for symbol, values in quotes.items())
    monkeypatch.setattr(settings, 'industry_publication_read_v2_enabled', False)
    async with v2_db() as db:
        legacy = await read_industry_market(db, datetime.now(timezone.utc))
        assert len(legacy['records']) == 2
    monkeypatch.setattr(settings, 'industry_publication_read_v2_enabled', True)
    monkeypatch.setattr(settings, 'industry_dataset_key', DATASET)
    async with v2_db() as db:
        result = await read_industry_market(db, datetime.now(timezone.utc))
        assert result['records'] == [] and result['fulfillment'] == 'unavailable'
        original = await db.get(SharedDailyBatch, batch.id)
        assert original.input_hash == batch.input_hash and original.state == 'published'


async def test_wrong_date_publication_cannot_be_attached_to_a_head(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    with pytest.raises(PublicationStateError, match='PUBLICATION_SCOPE_MISMATCH'):
        await repo.change_head(inputs_for().trade_date - timedelta(days=1), pub, expected_generation=0,
            event_id=uuid4(), actor='fixture:operator', reason='wrong date')
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Head)) == 0


async def test_clock_regression_is_rejected_without_overwriting_history(v2_db):
    repo, clock = repository(v2_db); claim, pub = await candidate(repo)
    clock.advance(2)
    await repo.promote(claim, pub, expected_generation=0, actor='fixture:operator', reason='published')
    clock.now -= timedelta(minutes=1)
    with pytest.raises(PublicationStateError, match='CLOCK_REGRESSION'):
        await repo.change_head(inputs_for().trade_date, pub, expected_generation=1,
            event_id=uuid4(), actor='fixture:operator', reason='bad clock')
    async with v2_db() as db:
        assert await db.scalar(select(func.count()).select_from(Event)) == 1


@pytest.mark.parametrize('protocol', ['messages', 'messages/stream'])
async def test_chat_v2_snapshot_survives_revoke_and_cross_protocol_replay(
        v2_db, turn_env, monkeypatch, protocol):
    from app.core.config import settings
    from app.services import industry_market_brief as service
    from app.services.chat_data_readiness import chat_data_readiness

    sessions, sqlstates, owner, outsider, sid = turn_env
    repo = IndustryPublicationRepository(v2_db, enabled=True, admission=SyntheticRecordingAdmission())
    claim, pub = await candidate(repo)
    await repo.promote(claim, pub, environment='production', expected_generation=0,
                       actor='fixture:operator', reason='synthetic API acceptance')
    monkeypatch.setattr(settings, 'industry_publication_read_v2_enabled', True)
    monkeypatch.setattr(settings, 'industry_dataset_key', DATASET)
    async with sessions() as db:
        readiness = (await chat_data_readiness(db))['capabilities']['industry_market']
        assert readiness['publication_id'] == str(pub)
        assert readiness['target_industries'] == 9
        assert readiness['verified_sample_industries'] == 2

    reader = AsyncMock(wraps=service.read_industry_market)
    monkeypatch.setattr(service, 'read_industry_market', reader)
    model = Mock(side_effect=AssertionError('publication chat must not invoke a model'))
    monkeypatch.setattr('app.llm.factory.get_llm_client', model)
    route = f'/api/v1/chat/sessions/{sid}'
    body = {'content': '今天哪些行业值得关注', 'client_turn_id': str(uuid4())}
    async with turn_app(sessions, owner) as api, turn_app(sessions, outsider) as foreign:
        first = await api.post(f'{route}/{protocol}', json=body)
        assert first.status_code == 200
        reply = (await api.post(f'{route}/messages', json=body)).json()
        assert reply['metadata']['response_kind'] == 'industry_market'
        assert '食品饮料' in reply['answer']
        path = f"{route}/messages/{reply['assistant_message_id']}/evidence"
        evidence = (await api.get(path)).json()['payload']
        assert evidence['version'] == 5 and evidence['source_count'] == 2
        assert evidence['scope']['batch_id'] == str(pub)
        assert 'raw_ref' not in str(evidence)
        await repo.change_head(inputs_for().trade_date, None, expected_generation=1,
            event_id=uuid4(), environment='production', actor='fixture:operator', reason='synthetic revoke')
        assert (await api.get(path)).json()['payload'] == evidence
        assert (await api.get(route)).json()['messages'][-1]['metadata'] == reply['metadata']
        assert (await api.post(f'{route}/messages', json=body)).json() == reply
        assert (await foreign.get(path)).status_code == 404
    reader.assert_awaited_once()
    model.assert_not_called()
    async with sessions() as db:
        assert (await chat_data_readiness(db))['status'] == 'unavailable'
    assert not sqlstates
