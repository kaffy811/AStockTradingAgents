"""Write cleanup and durable-state regressions in synthetic isolated PostgreSQL."""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai_engine_v2.contracts import ChatRequest
from app.ai_engine_v2.turn_store import PostgresAdmissionStore
from tests.test_ai_engine_v2_postgres import (
    _registered_quote,
    _runtime,
    database,  # Reuse the private-socket/CI-only database fixture.
)

Database = tuple[async_sessionmaker[AsyncSession], UUID, UUID, UUID]


def checked_out(sessions: async_sessionmaker[AsyncSession]) -> int:
    return sessions.kw['bind'].pool.checkedout()


async def assert_single_registration(
    sessions: async_sessionmaker[AsyncSession], run: UUID,
) -> None:
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.turn_requests')) == 1
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.dispatch_outbox')) == 1
        assert await db.scalar(text('SELECT revision FROM ai_v2.conversation_state')) == 1
        assert await db.scalar(text('SELECT run_id FROM ai_v2.turn_requests')) == run
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
    assert checked_out(sessions) == 0


@pytest.mark.parametrize('path', ['admission', 'claim'])
async def test_other_write_paths_return_connection_after_commit_callback_error(
    database: Database, path: str,
) -> None:
    """Preserve the independent R35 probes, adding durable recovery assertions."""
    sessions, owner, _, conversation = database
    created: list[AsyncSession] = []

    class FaultSession(AsyncSession):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            created.append(self)

            def fault(session: Any) -> None:
                raise ConnectionError('isolated after_commit callback failure')

            event.listen(self.sync_session, 'after_commit', fault, once=True)

    injected = async_sessionmaker(
        sessions.kw['bind'], class_=FaultSession, expire_on_commit=False,
    )
    try:
        if path == 'admission':
            body = ChatRequest(
                conversation_id=conversation, expected_context_revision=0, query='报价',
            )
            key = uuid4()
            with pytest.raises(ConnectionError, match='after_commit'):
                await PostgresAdmissionStore(injected).accept(owner, key, body)
            # Must be checked BEFORE the test's defensive cleanup below.
            assert checked_out(sessions) == 0
            async with sessions() as db:
                run = await db.scalar(text(
                    'SELECT run_id FROM ai_v2.turn_requests '
                    'WHERE owner_id=:owner AND idempotency_key=:key'
                ), {'owner': owner, 'key': key})
                assert run is not None
                assert await db.scalar(text(
                    'SELECT execution_status FROM ai_v2.turn_requests WHERE run_id=:run'
                ), {'run': run}) == 'queued'
                assert await db.scalar(text(
                    'SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'
                ), {'run': run}) is None
            assert await PostgresAdmissionStore(sessions).accept(owner, key, body) == run
        else:
            runtime, run, body, key = await _registered_quote(database)
            token = uuid4()
            with pytest.raises(ConnectionError, match='after_commit'):
                await _runtime(injected)._claim(run, token)
            assert checked_out(sessions) == 0
            async with sessions() as db:
                assert await db.scalar(text(
                    'SELECT execution_status FROM ai_v2.turn_requests WHERE run_id=:run'
                ), {'run': run}) == 'running'
                assert await db.scalar(text(
                    'SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'
                ), {'run': run}) == token
                assert await db.scalar(text(
                    'SELECT count(*) FROM ai_v2.outbox WHERE run_id=:run'
                ), {'run': run}) == 1
                assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 0
            assert await runtime.accept(owner, key, body) == run
            assert await runtime._claim(run, uuid4()) is None
            assert not await runtime.process(run)
        await assert_single_registration(sessions, run)
    finally:
        # A failing regression must still clean its private fixture explicitly.
        for db in created:
            await db.close()
        assert checked_out(sessions) == 0


@pytest.mark.parametrize('path', ['admission', 'claim'])
async def test_normal_admission_and_claim_release_their_connections(
    database: Database, path: str,
) -> None:
    sessions, owner, _, conversation = database
    if path == 'admission':
        body = ChatRequest(
            conversation_id=conversation, expected_context_revision=0, query='报价',
        )
        store = PostgresAdmissionStore(sessions)
        key = uuid4()
        run = await store.accept(owner, key, body)
        assert checked_out(sessions) == 0
        assert await store.accept(owner, key, body) == run
    else:
        runtime, run, _, _ = await _registered_quote(database)
        row = await runtime._claim(run, uuid4())
        assert row is not None and row['execution_status'] == 'running'
        assert checked_out(sessions) == 0
        assert await runtime._claim(run, uuid4()) is None
    await assert_single_registration(sessions, run)


@pytest.mark.parametrize('path', ['admission', 'claim'])
@pytest.mark.parametrize('interruption', ['exception', 'cancel'])
async def test_before_commit_exception_or_cancellation_rolls_back_and_releases(
    database: Database, path: str, interruption: str,
) -> None:
    sessions, owner, _, conversation = database
    entered = asyncio.Event()
    prefix = (
        'INSERT INTO ai_v2.dispatch_outbox' if path == 'admission'
        else 'INSERT INTO ai_v2.outbox '
    )

    class InterruptedSession(AsyncSession):
        async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
            result = await super().execute(statement, *args, **kwargs)
            if str(statement).startswith(prefix):
                # The real INSERT ran; interrupt BEFORE this transaction commits.
                entered.set()
                if interruption == 'exception':
                    raise RuntimeError('isolated pre-commit interruption')
                await asyncio.Event().wait()
            return result

    injected = async_sessionmaker(
        sessions.kw['bind'], class_=InterruptedSession, expire_on_commit=False,
    )
    if path == 'admission':
        body = ChatRequest(
            conversation_id=conversation, expected_context_revision=0, query='报价',
        )
        key = uuid4()
        call = PostgresAdmissionStore(injected).accept(owner, key, body)
    else:
        runtime, run, _, _ = await _registered_quote(database)
        call = _runtime(injected)._claim(run, uuid4())

    task = asyncio.create_task(call)
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if interruption == 'cancel':
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(RuntimeError, match='pre-commit interruption'):
                await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert checked_out(sessions) == 0
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.outbox')) == 0
        if path == 'admission':
            for table in ('turn_requests', 'dispatch_outbox', 'conversation_state'):
                # Identifiers are fixed test-owned constants, never user input.
                assert await db.scalar(text(f'SELECT count(*) FROM ai_v2.{table}')) == 0
        else:
            assert await db.scalar(text(
                'SELECT execution_status FROM ai_v2.turn_requests WHERE run_id=:run'
            ), {'run': run}) == 'queued'
            assert await db.scalar(text(
                'SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'
            ), {'run': run}) is None
    # An explicit fresh attempt after confirmed rollback can succeed normally.
    if path == 'admission':
        run = await PostgresAdmissionStore(sessions).accept(owner, key, body)
    else:
        assert await runtime._claim(run, uuid4()) is not None
    await assert_single_registration(sessions, run)


async def test_failure_record_post_commit_error_keeps_failure_and_releases_connection(
    database: Database, monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions, owner, _, _ = database
    runtime, run, body, key = await _registered_quote(database)

    class FailureRecordSession(AsyncSession):
        async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
            result = await super().execute(statement, *args, **kwargs)
            if str(statement).startswith(
                "UPDATE ai_v2.turn_requests SET execution_status='failed'"
            ):
                def fault(session: Any) -> None:
                    raise ConnectionError('isolated failure-record after_commit')

                event.listen(self.sync_session, 'after_commit', fault, once=True)
            return result

    async def reject_before_answer_commit(db: AsyncSession) -> None:
        raise RuntimeError('isolated rejected candidate')

    runtime.sessions = async_sessionmaker(
        sessions.kw['bind'], class_=FailureRecordSession, expire_on_commit=False,
    )
    monkeypatch.setattr(runtime, '_after_answer_insert', reject_before_answer_commit)
    with pytest.raises(ConnectionError, match='failure-record after_commit'):
        await runtime.process(run)
    assert checked_out(sessions) == 0
    healthy = _runtime(sessions)
    state = await healthy.status(owner, run)
    assert state['execution_status'] == 'failed' and state['result'] is None
    events = [entry async for entry in healthy.events(owner, run, 0)]
    assert [entry.event for entry in events] == ['status', 'failed']
    assert events[-1].payload == {'error_code': 'TEMPLATE_EXECUTION_FAILED'}
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 0
        assert await db.scalar(text(
            'SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'
        ), {'run': run}) is not None
    assert await healthy.accept(owner, key, body) == run
    assert not await healthy.process(run)
    await assert_single_registration(sessions, run)
