"""Short, PostgreSQL-only transactions for industry publication/recovery.

No source calls occur here. This is an operator/data-task boundary, not a chat
tool or HTTP endpoint. The default is disabled; callers must explicitly enable
the new domain after migration. All dates/availability are server-clock based.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Awaitable, Callable, Protocol
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.industry_publication import (IndustryCollectionRun as Run,
    IndustryMembershipVersion as Members, IndustryQuoteBatch as Quotes,
    IndustryQuoteRow, IndustryPublication as Publication,
    IndustryPublicationHead as Head, IndustryPublicationEvent as Event)
from app.services.industry_publication_quality import (
    DATASET, POLICY, RecordedInputs, QualityRejected, digest, validate_and_aggregate,
)

log = logging.getLogger(__name__)
SCHEMA = 'j4e5f6g7h8i9'


class PublicationStateError(ValueError):
    pass


class InputAdmission(Protocol):
    async def verify_inputs(self, inputs: RecordedInputs, cutoff: datetime) -> None: ...

    async def verify_publication(self, publication: Publication, cutoff: datetime) -> None: ...


@dataclass(frozen=True)
class Claim:
    run_id: UUID
    fencing_token: int
    status: str
    should_collect: bool


async def server_clock(db: AsyncSession) -> datetime:
    return await db.scalar(select(func.clock_timestamp()))


def timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


async def job_lock(db: AsyncSession, day: date) -> None:
    # Transaction scoped: released only by this transaction, never another job.
    await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                     {'key': f'industry-v2:{DATASET}:{day.isoformat()}'})


class IndustryPublicationRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], *, enabled: bool = False,
                 admission: InputAdmission | None = None,
                 _clock: Callable[[AsyncSession], Awaitable[datetime]] = server_clock) -> None:
        self.sessions = sessions
        self.enabled = enabled
        self.admission = admission
        self.clock = _clock  # Test clock only; no user/API time parameter.

    async def _guard(self, db: AsyncSession) -> None:
        if not self.enabled:
            raise PublicationStateError('INDUSTRY_COLLECTION_V2_DISABLED')
        exists = await db.scalar(text("SELECT to_regclass('alembic_version')"))
        if exists is None or (await db.scalars(text('SELECT version_num FROM alembic_version'))).all() != [SCHEMA]:
            raise PublicationStateError('INDUSTRY_V2_SCHEMA_REQUIRED')

    def _enabled(self) -> None:
        if not self.enabled:
            raise PublicationStateError('INDUSTRY_COLLECTION_V2_DISABLED')

    async def _live(self, db: AsyncSession, run_id: UUID, token: int, now: datetime, *,
                    allow_published: bool = False) -> Run:
        row = await db.get(Run, run_id, populate_existing=True)
        if row is None:
            raise PublicationStateError('INDUSTRY_RUN_NOT_FOUND')
        newest = await db.scalar(select(func.max(Run.fencing_token)).where(
            Run.dataset_key == DATASET, Run.trade_date == row.trade_date))
        if row.fencing_token != token or token != newest or row.lease_expires_at <= now:
            raise PublicationStateError('INDUSTRY_STALE_FENCING_TOKEN')
        if row.status not in (('collecting', 'validating', 'ready', 'published') if allow_published
                              else ('collecting', 'validating', 'ready')):
            raise PublicationStateError('INDUSTRY_RUN_ALREADY_FINAL')
        return row

    async def claim(self, request_id: UUID, day: date, spec_hash: str, *,
                    recovered_run_id: UUID | None = None, initial_metadata: dict | None = None) -> Claim:
        """Same request is read-only replay; recovery requires an explicit dead-run ID.

        The operator must establish that the old process is dead before supplying
        recovered_run_id. Lease expiry alone does not authorize process recovery.
        """
        self._enabled()
        if type(day) is not date or not re.fullmatch(r'[a-f0-9]{64}', spec_hash):
            raise PublicationStateError('INDUSTRY_JOB_SPEC_INVALID')
        async with self.sessions.begin() as db:
            await self._guard(db)
            # The idempotency key is global, including conflicting dates. Lock
            # it before the day lock so concurrent reuse returns a domain error
            # instead of leaking a database uniqueness exception.
            await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                             {'key': f'industry-v2:request:{request_id}'})
            await job_lock(db, day)
            previous = await db.scalar(select(Run).where(Run.request_id == request_id))
            if previous is not None:
                if (previous.dataset_key, previous.trade_date, previous.policy_version, previous.spec_hash) != (DATASET, day, POLICY, spec_hash):
                    raise PublicationStateError('INDUSTRY_REQUEST_ID_CONFLICT')
                return Claim(previous.id, previous.fencing_token, previous.status, False)
            now = await self.clock(db)
            from app.services.chat_industry_ranking import MARKET_ZONE
            if day > now.astimezone(MARKET_ZONE).date():
                raise PublicationStateError('INDUSTRY_JOB_DATE_FUTURE')
            latest = await db.scalar(select(Run).where(Run.dataset_key == DATASET, Run.trade_date == day)
                                     .order_by(Run.fencing_token.desc()).limit(1))
            if latest is not None:
                if latest.status in ('collecting', 'validating', 'ready'):
                    if latest.lease_expires_at > now:
                        raise PublicationStateError('INDUSTRY_JOB_BUSY')
                    confirmed = await db.scalar(text("SELECT count(*) FROM industry_run_events WHERE run_id=:id AND fencing_token=:token AND kind='death_confirmed'"), {'id':latest.id,'token':latest.fencing_token})
                    untouched = not latest.requests and not await db.scalar(text('SELECT count(*) FROM provider_requests WHERE run_id=:id'), {'id':latest.id})
                    if recovered_run_id != latest.id or not (confirmed or untouched):
                        raise PublicationStateError('INDUSTRY_RECOVERY_CONFIRMATION_REQUIRED')
                    latest.status, latest.reason_code, latest.finished_at = 'failed', 'LEASE_EXPIRED_RECOVERED', now
                if now - latest.started_at < timedelta(minutes=10):
                    raise PublicationStateError('INDUSTRY_RETRY_TOO_EARLY')
            attempts = await db.scalar(select(func.count()).select_from(Run).where(
                Run.dataset_key == DATASET, Run.trade_date == day, Run.policy_version == POLICY))
            if attempts >= 3:
                raise PublicationStateError('INDUSTRY_ATTEMPTS_EXHAUSTED')
            identifier = uuid4()
            metadata = dict(initial_metadata or {})
            if metadata:
                deadline = datetime.fromisoformat(metadata['deadline'])
                if (metadata.get('manifest_hash') != spec_hash or deadline.utcoffset() is None
                        or not now < deadline <= now + timedelta(hours=2)
                        or type(metadata.get('max_requests')) is not int or not 1 <= metadata['max_requests'] <= 300
                        or not metadata.get('worker')):
                    raise PublicationStateError('INDUSTRY_INITIAL_METADATA_INVALID')
                metadata['budget_root'] = metadata.get('budget_root') or str(identifier)
                UUID(metadata['budget_root'])
            row = Run(id=identifier, request_id=request_id, dataset_key=DATASET, trade_date=day,
                policy_version=POLICY, spec_hash=spec_hash, attempt_no=attempts + 1,
                status='collecting', phase='collecting', started_at=now,
                lease_expires_at=min(now + timedelta(minutes=15), deadline) if metadata else now + timedelta(minutes=15), quality={}, requests=metadata)
            db.add(row)
            await db.flush()
            return Claim(row.id, row.fencing_token, row.status, True)

    async def seal_recorded_inputs(self, claim: Claim, inputs: RecordedInputs) -> UUID:
        self._enabled()
        if self.admission is None:
            raise PublicationStateError('INDUSTRY_ARCHIVE_ADMISSION_REQUIRED')
        # Obtain a server cutoff, then perform bounded CPU validation outside a
        # write transaction. No lock/connection is held waiting for a supplier.
        async with self.sessions() as db:
            await self._guard(db)
            cutoff = await self.clock(db)
            existing = await db.scalar(select(Publication).where(Publication.run_id == claim.run_id))
            if existing is not None:
                owner = await db.get(Run, claim.run_id)
                if owner.fencing_token != claim.fencing_token:
                    raise PublicationStateError('INDUSTRY_STALE_FENCING_TOKEN')
        if existing is not None:
            # Recover a previously sealed ID, without admitting or writing any
            # new facts. Promotion still requires source verification.
            candidate = validate_and_aggregate(inputs, cutoff)
            if existing.input_hash != candidate['input_hash']:
                raise PublicationStateError('INDUSTRY_REQUEST_INPUT_CHANGED')
            return existing.id
        from app.datasource.industry_source_client import SourceFailure
        try:
            await self.admission.verify_inputs(inputs, cutoff)
            candidate = validate_and_aggregate(inputs, cutoff)
        except (QualityRejected, SourceFailure) as exc:
            source_failure = isinstance(exc, SourceFailure)
            code = 'SOURCE_ADMISSION_REJECTED' if source_failure else exc.code
            report = ({'verified_count': 0, 'source_error_category': exc.category}
                      if source_failure else exc.report)
            async with self.sessions.begin() as db:
                await self._guard(db)
                await job_lock(db, inputs.trade_date)
                row = await self._live(db, claim.run_id, claim.fencing_token, await self.clock(db))
                if row.trade_date != inputs.trade_date:
                    raise PublicationStateError('INDUSTRY_INPUT_SCOPE_MISMATCH')
                row.status, row.phase, row.reason_code = 'quality_rejected', 'admission' if source_failure else 'validation', code
                row.quality, row.finished_at = report, await self.clock(db)
            log.warning('industry_publication_rejected code=%s', code)
            raise
        async with self.sessions.begin() as db:
            await self._guard(db)
            await job_lock(db, inputs.trade_date)
            existing = await db.scalar(select(Publication).where(Publication.run_id == claim.run_id))
            if existing is not None:
                owner = await db.get(Run, claim.run_id)
                if owner.fencing_token != claim.fencing_token:
                    raise PublicationStateError('INDUSTRY_STALE_FENCING_TOKEN')
                if existing.input_hash != candidate['input_hash']:
                    raise PublicationStateError('INDUSTRY_REQUEST_INPUT_CHANGED')
                return existing.id
            now = await self.clock(db)
            row = await self._live(db, claim.run_id, claim.fencing_token, now)
            if row.trade_date != inputs.trade_date:
                raise PublicationStateError('INDUSTRY_INPUT_SCOPE_MISMATCH')
            content = candidate['inputs']
            member_payload = {key: content[key] for key in ('membership', 'classification_version',
                'classification_ref', 'security_master_ref', 'policy_version')}
            if inputs.membership_source_failures:
                member_payload['membership_source_failures'] = inputs.membership_source_failures
            member_hash = digest(member_payload)
            membership = await db.scalar(select(Members).where(Members.content_hash == member_hash))
            if membership is None:
                membership = Members(id=uuid4(), trade_date=inputs.trade_date, content_hash=member_hash,
                    observed_at=datetime.fromisoformat(candidate['observed_at']), payload=member_payload)
                db.add(membership)
            quote_payload = {key: content[key] for key in ('quote_source', 'units', 'calendar',
                'calendar_source', 'security_master_ref', 'security_master_codes', 'excluded_quotes')}
            if inputs.archive_bundle_ref is not None:
                quote_payload['archive_bundle_ref'] = inputs.archive_bundle_ref
            quote_hash = digest({'metadata': quote_payload, 'rows': content['quotes']})
            quotes = await db.scalar(select(Quotes).where(Quotes.content_hash == quote_hash))
            new_quotes = quotes is None
            if quotes is None:
                quotes = Quotes(id=uuid4(), trade_date=inputs.trade_date, content_hash=quote_hash,
                    fetched_at=inputs.quote_source.observed_at, metadata_payload=quote_payload)
                db.add(quotes)
            await db.flush()
            if new_quotes:
                await db.execute(insert(IndustryQuoteRow), [{'batch_id': quotes.id, 'ts_code': symbol,
                    'values': values, 'row_hash': digest(values)} for symbol, values in content['quotes'].items()])
            revision = (await db.scalar(select(func.max(Publication.revision)).where(
                Publication.dataset_key == DATASET, Publication.trade_date == inputs.trade_date)) or 0) + 1
            publication = Publication(id=uuid4(), dataset_key=DATASET, trade_date=inputs.trade_date,
                revision=revision, run_id=row.id, membership_id=membership.id, quote_batch_id=quotes.id,
                input_hash=candidate['input_hash'], output_hash=candidate['output_hash'],
                payload={'metrics': candidate['metrics'], 'quality': candidate['quality']},
                policy_version=candidate['policy_version'], calculation_version=candidate['calculation_version'],
                observed_at=datetime.fromisoformat(candidate['observed_at']), validated_at=now, sealed_at=now)
            db.add(publication)
            row.status, row.phase, row.quality = 'ready', 'publication', candidate['quality']
            await db.flush()
            return publication.id

    async def _move(self, db: AsyncSession, *, day: date, publication_id: UUID | None,
                    environment: str, expected_generation: int, event_id: UUID,
                    event_type: str, actor: str, reason: str) -> dict:
        if environment not in ('shadow', 'production') or not 1 <= len(actor) <= 128 or not 1 <= len(reason) <= 256:
            raise PublicationStateError('INDUSTRY_PROMOTION_ARGUMENT_INVALID')
        old_event = await db.get(Event, event_id)
        if old_event is not None:
            if (old_event.environment, old_event.trade_date, old_event.to_publication_id, old_event.event_type) != (
                    environment, day, publication_id, event_type):
                raise PublicationStateError('INDUSTRY_EVENT_ID_CONFLICT')
            return {'generation': old_event.generation, 'publication_id': str(publication_id) if publication_id else None,
                    'available_at': timestamp(old_event.occurred_at), 'replayed': True}
        head = await db.get(Head, (environment, DATASET, day))
        generation = head.generation if head is not None else 0
        if generation != expected_generation:
            raise PublicationStateError('INDUSTRY_HEAD_VERSION_CONFLICT')
        now = await self.clock(db)
        if head is not None:
            previous_event = await db.scalar(select(Event).where(Event.environment == environment,
                Event.dataset_key == DATASET, Event.trade_date == day, Event.generation == generation))
            if previous_event is None or previous_event.occurred_at > now:
                raise PublicationStateError('INDUSTRY_PUBLICATION_CLOCK_REGRESSION')
        if publication_id is not None:
            publication = await db.get(Publication, publication_id)
            if (publication is None or publication.dataset_key != DATASET or publication.trade_date != day
                    or publication.sealed_at > now):
                raise PublicationStateError('INDUSTRY_PUBLICATION_SCOPE_MISMATCH')
        event = Event(id=event_id, environment=environment, dataset_key=DATASET, trade_date=day,
            generation=generation + 1, from_publication_id=head.publication_id if head else None,
            to_publication_id=publication_id, event_type=event_type, actor=actor, reason=reason, occurred_at=now)
        db.add(event)
        await db.flush()  # The DB head guard requires the matching audit event.
        if head is None:
            db.add(Head(environment=environment, dataset_key=DATASET, trade_date=day,
                        publication_id=publication_id, generation=generation + 1))
        else:
            head.publication_id, head.generation = publication_id, generation + 1
        await db.flush()
        return {'generation': generation + 1, 'publication_id': str(publication_id) if publication_id else None,
                'available_at': timestamp(now), 'replayed': False}

    async def _event_exists(self, event_id: UUID) -> bool:
        async with self.sessions() as db:
            await self._guard(db)
            return await db.get(Event, event_id) is not None

    async def _verify_archived_publication(self, publication_id: UUID) -> None:
        if self.admission is None:
            raise PublicationStateError('INDUSTRY_ARCHIVE_ADMISSION_REQUIRED')
        async with self.sessions() as db:
            await self._guard(db)
            publication = await db.get(Publication, publication_id)
            if publication is None:
                raise PublicationStateError('INDUSTRY_PUBLICATION_NOT_FOUND')
            cutoff = await self.clock(db)
        # Read immutable files outside the transaction and connection pool.
        await self.admission.verify_publication(publication, cutoff)

    async def promote(self, claim: Claim, publication_id: UUID, *, expected_generation: int,
                      environment: str = 'shadow', actor: str, reason: str) -> dict:
        self._enabled()
        event_id = uuid5(NAMESPACE_URL, f'industry-v2:{environment}:{claim.run_id}:{publication_id}')
        if not await self._event_exists(event_id):
            await self._verify_archived_publication(publication_id)
        async with self.sessions.begin() as db:
            await self._guard(db)
            run = await db.get(Run, claim.run_id)
            if run is None:
                raise PublicationStateError('INDUSTRY_RUN_NOT_FOUND')
            await job_lock(db, run.trade_date)
            publication = await db.get(Publication, publication_id)
            if publication is None or publication.run_id != run.id:
                raise PublicationStateError('INDUSTRY_PUBLICATION_RUN_MISMATCH')
            event_id = uuid5(NAMESPACE_URL, f'industry-v2:{environment}:{run.id}:{publication_id}')
            if await db.get(Event, event_id) is None:
                run = await self._live(db, claim.run_id, claim.fencing_token, await self.clock(db), allow_published=True)
                if run.status not in ('ready', 'published'):
                    raise PublicationStateError('INDUSTRY_RUN_NOT_READY')
            result = await self._move(db, day=run.trade_date, publication_id=publication_id,
                environment=environment, expected_generation=expected_generation, event_id=event_id,
                event_type='promote', actor=actor, reason=reason)
            if result['replayed']:
                return result
            run.status, run.phase, run.finished_at = 'published', 'published', await self.clock(db)
            return result

    async def change_head(self, day: date, publication_id: UUID | None, *, expected_generation: int,
                          event_id: UUID, environment: str = 'shadow', actor: str, reason: str) -> dict:
        """Explicit operator revoke/rollback, never an automatic fallback to old facts."""
        self._enabled()
        if publication_id is not None and not await self._event_exists(event_id):
            await self._verify_archived_publication(publication_id)
        async with self.sessions.begin() as db:
            await self._guard(db)
            await job_lock(db, day)
            return await self._move(db, day=day, publication_id=publication_id, environment=environment,
                expected_generation=expected_generation, event_id=event_id,
                event_type='revoke' if publication_id is None else 'rollback', actor=actor, reason=reason)

    async def cancel(self, claim: Claim) -> str:
        self._enabled()
        async with self.sessions.begin() as db:
            await self._guard(db)
            row = await db.get(Run, claim.run_id)
            if row is None or row.fencing_token != claim.fencing_token:
                raise PublicationStateError('INDUSTRY_RUN_NOT_FOUND')
            await job_lock(db, row.trade_date)
            await db.refresh(row)
            if row.status in ('collecting', 'validating', 'ready'):
                row.status, row.phase, row.finished_at = 'cancelled', 'cancelled', await self.clock(db)
            return row.status
