"""Supervised, provider-free recovery using real local child processes and PG."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import multiprocessing
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.ai_engine_v2.api import RuntimeFailure
from app.ai_engine_v2.recovery import SupervisedTemplateRecovery
from app.ai_engine_v2.supervision import ChildSupervisor
from tests.test_ai_engine_v2_postgres import database, _registered_quote, _runtime


@pytest_asyncio.fixture
async def recovery_db(database):
    sessions = database[0]
    source = Path(__file__).resolve().parents[2] / 'docs/implementation/ai-engine-v2/sql/002_supervised_template_recovery.sql'
    # Execute the checked-in draft verbatim through asyncpg (including function
    # bodies); only the base fixture's verified private test target is used.
    import asyncpg
    url = sessions.kw['bind'].url
    connection = await asyncpg.connect(
        host=url.host or url.query['host'],
        port=url.port or int(url.query.get('port', 54731)),
        user=url.username, password=url.password, database=url.database,
    )
    try:
        await connection.execute(source.read_text())
    finally:
        await connection.close()
    yield database


def child_claim(url, run, control, finish, completed):
    async def main():
        engine = create_async_engine(url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            worker = UUID(control.recv())
            runtime = _runtime(sessions)
            token = uuid4()
            row = await runtime._claim(UUID(run), token, worker_id=worker)
            assert row is not None
            if completed:
                assert await runtime._process_claimed(UUID(run), row, token)
            control.send(('claimed', str(token)))
        finally:
            await engine.dispose()
    try:
        asyncio.run(main())
        finish.wait(30)
    except BaseException as exc:
        control.send(('error', type(exc).__name__))
        raise
    finally:
        control.close()


@asynccontextmanager
async def supervised_run(database, *, completed=False):
    sessions, owner, _, _ = database
    runtime, run, body, key = await _registered_quote(database)
    supervisor = ChildSupervisor()
    recovery = SupervisedTemplateRecovery(sessions, runtime, supervisor)
    context = multiprocessing.get_context('spawn')
    parent, child = context.Pipe()
    finish = context.Event()
    process = context.Process(target=child_claim, args=(
        sessions.kw['bind'].url.render_as_string(hide_password=False),
        str(run), child, finish, completed,
    ))
    process.start()
    child.close()
    try:
        worker = await recovery.register(process)
        parent.send(str(worker))
        assert await asyncio.to_thread(parent.poll, 15)
        kind, value = parent.recv()
        assert kind == 'claimed', value
        yield runtime, recovery, run, UUID(value), process, finish, worker, body, key
    finally:
        finish.set()
        await asyncio.to_thread(process.join, 5)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
        assert not process.is_alive()
        process.close()
        parent.close()


async def exit_child(process, finish):
    finish.set()
    await asyncio.to_thread(process.join, 10)
    assert not process.is_alive() and process.exitcode == 0


async def assert_no_attempt(sessions, run, token):
    async with sessions() as db:
        assert await db.scalar(text('SELECT count(*) FROM ai_v2.template_recovery_attempts')) == 0
        assert await db.scalar(text('SELECT claim_token FROM ai_v2.dispatch_outbox WHERE run_id=:run'), {'run':run}) == token
    assert sessions.kw['bind'].pool.checkedout() == 0


async def test_live_worker_is_not_dead_even_with_ancient_dispatch_timestamp(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, *rest):
        async with sessions.begin() as db:
            await db.execute(text("UPDATE ai_v2.dispatch_outbox SET dispatched_at='2000-01-01T00:00:00Z' WHERE run_id=:run"), {'run':run})
        with pytest.raises(RuntimeFailure, match='WORKER_NOT_CONFIRMED_DEAD'):
            await recovery.recover(owner, run, token)
        await assert_no_attempt(sessions, run, token)


async def test_real_child_exit_recovers_once_and_replays_same_answer(recovery_db, monkeypatch):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, recovery, run, token, process, finish, worker, body, key):
        await exit_child(process, finish)
        original = runtime._process_claimed
        calls = []
        async def counted(*args):
            calls.append(args)
            return await original(*args)
        monkeypatch.setattr(runtime, '_process_claimed', counted)
        state = await recovery.recover(owner, run, token)
        assert state['execution_status'] == 'succeeded' and state['model_status'] == 'disabled'
        assert state['run_id'] == str(run) and state['last_seq'] == 3
        assert (await recovery.recover(owner, run, token)) == state
        assert len(calls) == 1 and calls[0][-1] != token
        assert await runtime.accept(owner, key, body) == run
        assert not await runtime.process(run)
        assert (await runtime.evidence(owner, run))['snapshot_id'] == str(body.page_context.snapshot_id)
        events = [item async for item in runtime.events(owner, run, 0)]
        assert [item.event for item in events] == ['status', 'answer_committed', 'done']
        async with sessions() as db:
            for table in ('answer_commits','dispatch_outbox','template_recovery_attempts'):
                assert await db.scalar(text(f'SELECT count(*) FROM ai_v2.{table}')) == 1
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
        assert sessions.kw['bind'].pool.checkedout() == 0


async def test_concurrent_recovery_and_stale_writer_do_not_overwrite_new_fence(recovery_db, monkeypatch):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        async with sessions() as db:
            old_row = dict((await db.execute(text('SELECT * FROM ai_v2.turn_requests WHERE run_id=:run'), {'run':run})).mappings().one())
        original = runtime._process_claimed
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def paused(*args):
            calls.append(args)
            entered.set()
            await release.wait()
            return await original(*args)
        monkeypatch.setattr(runtime, '_process_claimed', paused)
        first = asyncio.create_task(recovery.recover(owner, run, token))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            second = await recovery.recover(owner, run, token)
            assert second['execution_status'] == 'running' and second['result'] is None
            with pytest.raises(RuntimeFailure, match='WORKER_FENCE_REJECTED'):
                await original(run, old_row, token)
            held = await runtime.status(owner, run)
            assert held['execution_status'] == 'running' and held['last_seq'] == 1
            release.set()
            assert (await first)['execution_status'] == 'succeeded'
            assert len(calls) == 1
        finally:
            release.set()
            if not first.done():
                first.cancel()
            await asyncio.gather(first, return_exceptions=True)


@pytest.mark.parametrize('wrong', ['owner', 'token'])
async def test_recovery_owner_and_expected_fence_are_required(recovery_db, wrong):
    sessions, owner, other, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        with pytest.raises(RuntimeFailure) as denied:
            await recovery.recover(other if wrong == 'owner' else owner, run, uuid4() if wrong == 'token' else token)
        assert denied.value.status == (404 if wrong == 'owner' else 409)
        await assert_no_attempt(sessions, run, token)


async def test_new_controller_cannot_certify_another_controllers_child(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, _, run, token, process, finish, *rest):
        await exit_child(process, finish)
        other = SupervisedTemplateRecovery(sessions, runtime, ChildSupervisor())
        with pytest.raises(RuntimeFailure, match='WORKER_SCOPE_UNVERIFIABLE'):
            await other.recover(owner, run, token)
        await assert_no_attempt(sessions, run, token)


@pytest.mark.parametrize('status', ['reserved','dispatched','settled','unknown_hold','cancelled_confirmed'])
async def test_any_model_call_record_blocks_template_takeover(recovery_db, status):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        async with sessions.begin() as db:
            await db.execute(text('''INSERT INTO ai_v2.model_call_reservations
                (call_id,run_id,call_number,status,input_tokens,output_reserved,request_hash,budget_reservation_id)
                VALUES(:id,:run,1,:status,0,0,:hash,:budget)'''),
                {'id':uuid4(),'run':run,'status':status,'hash':'a'*64,'budget':uuid4()})
        with pytest.raises(RuntimeFailure, match='TEMPLATE_RECOVERY_NOT_ADMITTED'):
            await recovery.recover(owner, run, token)
        await assert_no_attempt(sessions, run, token)


async def test_legacy_untracked_worker_remains_held(recovery_db):
    sessions, owner, _, _ = recovery_db
    runtime, run, _, _ = await _registered_quote(recovery_db)
    token = uuid4()
    assert await runtime._claim(run, token)
    recovery = SupervisedTemplateRecovery(sessions, runtime, ChildSupervisor())
    with pytest.raises(RuntimeFailure, match='TEMPLATE_RECOVERY_NOT_ADMITTED'):
        await recovery.recover(owner, run, token)
    await assert_no_attempt(sessions, run, token)


async def test_committed_answer_is_replayed_even_if_child_still_alive(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db, completed=True) as (runtime, recovery, run, token, *rest):
        before = await runtime.status(owner, run)
        assert (await recovery.recover(owner, run, token)) == before
        await assert_no_attempt(sessions, run, token)


async def test_recovery_commit_confirmation_loss_holds_replacement_without_rerun(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        class FaultSession(AsyncSession):
            async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
                result = await super().execute(statement, *args, **kwargs)
                if str(statement).startswith('INSERT INTO ai_v2.template_recovery_attempts'):
                    def fault(session):
                        raise ConnectionError('isolated recovery commit confirmation loss')
                    event.listen(self.sync_session, 'after_commit', fault, once=True)
                return result
        injected = async_sessionmaker(sessions.kw['bind'], class_=FaultSession, expire_on_commit=False)
        runtime = _runtime(injected)
        controller = SupervisedTemplateRecovery(injected, runtime, recovery.supervisor)
        with pytest.raises(ConnectionError, match='confirmation loss'):
            await controller.recover(owner, run, token)
        assert sessions.kw['bind'].pool.checkedout() == 0
        state = await controller.recover(owner, run, token)
        assert state['execution_status'] == 'running' and state['result'] is None
        async with sessions() as db:
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 0
            assert await db.scalar(text('SELECT count(*) FROM ai_v2.template_recovery_attempts')) == 1


async def test_claim_cannot_borrow_other_process_identity(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, _, run, token, process, finish, worker, *rest):
        with pytest.raises(RuntimeFailure, match='WORKER_IDENTITY_MISMATCH'):
            await runtime._claim(run, uuid4(), worker_id=worker)
        await assert_no_attempt(sessions, run, token)


async def test_terminated_child_is_observed_through_original_process_handle(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, process, finish, *rest):
        process.terminate()
        await asyncio.to_thread(process.join, 10)
        assert process.exitcode is not None and process.exitcode != 0
        result = await recovery.recover(owner, run, token)
        assert result['execution_status'] == 'succeeded'
        async with sessions() as db:
            assert await db.scalar(text('SELECT exit_code FROM ai_v2.template_recovery_attempts')) == process.exitcode


async def test_model_reservation_after_recovery_fence_is_rejected_in_database(recovery_db, monkeypatch):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        entered, release = asyncio.Event(), asyncio.Event()
        original = runtime._process_claimed
        async def paused(*args):
            entered.set()
            await release.wait()
            return await original(*args)
        monkeypatch.setattr(runtime, '_process_claimed', paused)
        task = asyncio.create_task(recovery.recover(owner, run, token))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            with pytest.raises(DBAPIError, match='RECOVERED_TEMPLATE_MODEL_CALL_FORBIDDEN'):
                async with sessions.begin() as db:
                    await db.execute(text('''INSERT INTO ai_v2.model_call_reservations
                        (call_id,run_id,call_number,status,input_tokens,output_reserved,request_hash,budget_reservation_id)
                        VALUES(:id,:run,1,'reserved',0,0,:hash,:budget)'''),
                        {'id':uuid4(),'run':run,'hash':'a'*64,'budget':uuid4()})
            release.set()
            assert (await task)['execution_status'] == 'succeeded'
            async with sessions() as db:
                assert await db.scalar(text('SELECT count(*) FROM ai_v2.model_call_reservations')) == 0
                assert await db.scalar(text('SELECT count(*) FROM ai_v2.answer_commits')) == 1
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_inflight_model_reservation_waits_for_recovery_transaction_then_is_denied(recovery_db):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (_, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        entered, release = asyncio.Event(), asyncio.Event()
        class PausingSession(AsyncSession):
            async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
                result = await super().execute(statement, *args, **kwargs)
                if str(statement).startswith('INSERT INTO ai_v2.template_recovery_attempts'):
                    entered.set()
                    await release.wait()
                return result
        injected = async_sessionmaker(sessions.kw['bind'], class_=PausingSession, expire_on_commit=False)
        runtime = _runtime(injected)
        controller = SupervisedTemplateRecovery(injected, runtime, recovery.supervisor)
        recovering = asyncio.create_task(controller.recover(owner, run, token))
        reserving = None
        async def reserve():
            async with sessions.begin() as db:
                await db.execute(text('''INSERT INTO ai_v2.model_call_reservations
                    (call_id,run_id,call_number,status,input_tokens,output_reserved,request_hash,budget_reservation_id)
                    VALUES(:id,:run,1,'reserved',0,0,:hash,:budget)'''),
                    {'id':uuid4(),'run':run,'hash':'a'*64,'budget':uuid4()})
        try:
            await asyncio.wait_for(entered.wait(), 5)
            reserving = asyncio.create_task(reserve())
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(reserving), .1)
            release.set()
            with pytest.raises(DBAPIError, match='RECOVERED_TEMPLATE_MODEL_CALL_FORBIDDEN'):
                await reserving
            assert (await recovering)['execution_status'] == 'succeeded'
        finally:
            release.set()
            tasks = [recovering] + ([reserving] if reserving is not None else [])
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert sessions.kw['bind'].pool.checkedout() == 0


async def test_cancelled_replacement_is_held_not_restarted_on_replay(recovery_db, monkeypatch):
    sessions, owner, _, _ = recovery_db
    async with supervised_run(recovery_db) as (runtime, recovery, run, token, process, finish, *rest):
        await exit_child(process, finish)
        entered = asyncio.Event()
        calls = []
        async def paused(*args):
            calls.append(args)
            entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(runtime, '_process_claimed', paused)
        task = asyncio.create_task(recovery.recover(owner, run, token))
        try:
            await asyncio.wait_for(entered.wait(), 5)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        state = await recovery.recover(owner, run, token)
        assert state['execution_status'] == 'running' and state['result'] is None
        assert len(calls) == 1
        assert sessions.kw['bind'].pool.checkedout() == 0
