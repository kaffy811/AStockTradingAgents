"""R7 lock regression. Real PostgreSQL cases use an opt-in private socket."""
from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import event, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tests.stream_turn_harness import stream_chat_message
from app.services import chat_service
from app.routers import chat as chat_router
from app.agents import chat_memory
from app.agents.chat_context_delta import ContextDelta
from app.agents.chat_orchestrator import OrchestratorResult
from app.models.chat import ChatEvidenceSnapshot, ChatMessage, ChatSession
from app.models.user import User
from app.services.chat_service import soft_delete_session
from tests.test_chat_review_r2 import _stream_fixtures

_BODY = "R7_CHECKED_BODY +10.00%"
_CARD = "R7_CHECKED_CARD"


@pytest.mark.asyncio
async def test_memory_writer_locks_non_key_fields_and_refreshes_loaded_row() -> None:
    owner, session_id = uuid4(), uuid4()
    execute = AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None))
    await chat_memory._load(SimpleNamespace(execute=execute), session_id, owner, for_update=True)
    stmt = execute.call_args.args[0]
    compiled = stmt.compile(dialect=postgresql.dialect())
    assert str(compiled).endswith("FOR NO KEY UPDATE")
    assert {owner, session_id, "deleted"} <= set(compiled.params.values())
    assert stmt.get_execution_options()["populate_existing"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("reason,expected", [
    ("CHAT_CONTEXT_VERSION_CONFLICT", "CHAT_CONTEXT_CHANGED_RETRY"),
    ("CHAT_CONTEXT_STALE_TURN", "CHAT_CONTEXT_CHANGED_RETRY"),
    ("CHAT_SESSION_NOT_AVAILABLE", "CHAT_SESSION_NOT_AVAILABLE"),
])
async def test_session_rejection_stream_is_explicit_and_has_no_uncommitted_content(monkeypatch, reason, expected) -> None:
    _stream_fixtures(monkeypatch)
    monkeypatch.setattr(chat_router, "process_message", AsyncMock(return_value=_research_result()))
    monkeypatch.setattr(chat_service, "save_assistant_message", AsyncMock(side_effect=ValueError(reason)))
    db = AsyncMock()
    wire = await _read_stream(uuid4(), uuid4(), db=db)
    assert expected in wire and "CHAT_TURN_EXECUTION_FAILED" not in wire
    assert _BODY not in wire and _CARD not in wire and "message_persisted" not in wire
    db.rollback.assert_awaited()


def _install_schema(conn: Connection) -> None:
    for table in (User.__table__, ChatSession.__table__, ChatMessage.__table__):
        table.create(conn)
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    with Operations.context(MigrationContext.configure(conn)):
        for revision in ("u9v0w1x2y3z4", "v0w1x2y3z4a5"):
            scripts.get_revision(revision).module.upgrade()


@pytest.fixture
async def isolated_pg(monkeypatch) -> AsyncIterator[tuple[async_sessionmaker[AsyncSession], list[str]]]:
    dsn = os.environ.get("TRADING_CHAT_TEST_PG_URL")
    if not dsn:
        pytest.skip("set TRADING_CHAT_TEST_PG_URL for the private PostgreSQL fixture")
    url = make_url(dsn)
    socket = url.query.get("host")
    if (
        url.drivername != "postgresql+asyncpg" or url.host is not None or url.password is not None
        or not isinstance(socket, str) or not Path(socket).is_dir() or Path(socket).stat().st_mode & 0o077
    ):
        pytest.fail("use an isolated PostgreSQL instance with a private Unix socket directory")

    schema = f"chat_r7_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sqlstates: list[str] = []

    @event.listens_for(engine.sync_engine, "handle_error")
    def record_state(context) -> None:
        state = getattr(context.original_exception, "sqlstate", None)
        if state:
            sqlstates.append(state)

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.run_sync(_install_schema)
        monkeypatch.setattr(chat_router, "AsyncSessionLocal", sessions)
        yield sessions, sqlstates
    finally:
        try:
            async with engine.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        finally:
            await engine.dispose()


def _research_result() -> OrchestratorResult:
    context = ContextDelta(expected_version=0, issued_at=datetime.now(timezone.utc), publishable=True)
    return OrchestratorResult(
        answer=_BODY,
        cards=[{"type": "stock_summary", "data": {"summary": _CARD}}],
        metadata={
            "context_delta": context.model_dump(mode="json"),
            "_pending_memory_update": {"message": "这只股票为什么涨", "output_language": "zh-CN"},
            "skill_data": {"verified_facts": [{
                "fact_id": "a" * 64, "entity": "CN/600519", "metric": "period_change_pct",
                "period": "2024-06-28T15:59:59.999999+00:00", "interval_start": "2024-06-27T15:59:59.999999+00:00",
                "start_close": "100", "end_close": "110", "unit": "%", "value": "10.00",
            }]},
        },
    )


async def _read_stream(sid: UUID, owner: UUID, *, db: AsyncSession | None = None) -> str:
    return "".join([
        chunk async for chunk in stream_chat_message(sid, owner, "这只股票为什么涨", "zh-CN", db=db)
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["same_session", "separate_sessions", "soft_delete"])
async def test_postgresql_serializes_chat_publication(monkeypatch, isolated_pg, scenario) -> None:
    sessions, sqlstates = isolated_pg
    owner, first, second = uuid4(), uuid4(), uuid4()
    session_ids = [first, second] if scenario == "separate_sessions" else [first]
    async with sessions.begin() as db:
        db.add(User(id=owner, username="r7-test", email="r7@example.test", hashed_password="test-fixture"))
        await db.flush()
        db.add_all([ChatSession(id=sid, user_id=owner, title="R7 fixture") for sid in session_ids])

    release, inserted = asyncio.Event(), asyncio.Event()
    pending_runs = 1 if scenario == "soft_delete" else 2

    async def process(**kwargs) -> OrchestratorResult:
        nonlocal pending_runs
        result = _research_result()
        pending_runs -= 1
        if pending_runs == 0:
            inserted.set()
        await asyncio.wait_for(release.wait(), 4.0)
        return result

    monkeypatch.setattr(chat_router, "process_message", process)
    count = 1 if scenario == "soft_delete" else 2
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(_read_stream(session_ids[i % len(session_ids)], owner)) for i in range(count)]
        try:
            await asyncio.wait_for(inserted.wait(), 4.0)
            if scenario == "soft_delete":
                async with sessions() as db:
                    assert await asyncio.wait_for(soft_delete_session(db, first, owner), 3.0)
        finally:
            release.set()

    wires = [task.result() for task in tasks]
    assert "40P01" not in sqlstates
    assert all("CHAT_TURN_EXECUTION_FAILED" not in wire for wire in wires)
    if scenario == "same_session":
        assert sum("CHAT_CONTEXT_CHANGED_RETRY" in wire for wire in wires) == 1
    if scenario == "soft_delete":
        assert "CHAT_SESSION_NOT_AVAILABLE" in wires[0]
    expected = 0 if scenario == "soft_delete" else len(session_ids)
    assert sum(_BODY in wire and _CARD in wire and "message_persisted" in wire for wire in wires) == expected
    assert all(_BODY not in wire and _CARD not in wire for wire in wires if "agent_error" in wire)

    async with sessions() as db:
        messages = (await db.scalars(select(ChatMessage).where(ChatMessage.role == "assistant"))).all()
        snapshots = (await db.scalars(select(ChatEvidenceSnapshot))).all()
        persisted_sessions = (await db.scalars(select(ChatSession))).all()
    assert len(messages) == len(snapshots) == expected
    assert {msg.id for msg in messages} == {snapshot.message_id for snapshot in snapshots}
    if scenario == "soft_delete":
        assert persisted_sessions[0].status == "deleted"
        assert not persisted_sessions[0].session_metadata
    else:
        assert all(row.session_metadata[chat_memory.MEMORY_KEY]["context_version"] == 1 for row in persisted_sessions)
