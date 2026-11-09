"""Round 2 tests for real PostgreSQL claims through both chat protocols."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.agents.chat_orchestrator import OrchestratorResult
from app.core.database import get_db
from app.dependencies import get_current_user
from app.models.chat import ChatMessage, ChatSession
from app.models.user import User
from app.routers import chat
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


@pytest.mark.asyncio
async def test_cross_protocol_same_key_executes_once_and_replays(isolated_pg, monkeypatch) -> None:
    sessions, sqlstates = isolated_pg
    user_id, sid, key = uuid4(), uuid4(), uuid4()
    async with sessions.begin() as db:
        db.add(User(id=user_id, username="turn-owner", email="turn-owner@example.test", hashed_password="fixture"))
        await db.flush()
        db.add(ChatSession(id=sid, user_id=user_id, title="Turn fixture"))

    started, release = asyncio.Event(), asyncio.Event()
    executions = 0

    async def process(**kwargs):
        nonlocal executions
        executions += 1
        started.set()
        await asyncio.wait_for(release.wait(), 5)
        return OrchestratorResult(answer="checked round two result")

    monkeypatch.setattr(chat, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(chat, "process_message", process)
    app = FastAPI()
    app.include_router(chat.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=user_id)

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    route = f"/api/v1/chat/sessions/{sid}"
    payload = {"content": "round two test", "client_turn_id": str(key)}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as worker_a, \
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as worker_b:
        running = asyncio.create_task(worker_a.post(f"{route}/messages/stream", json=payload))
        try:
            await asyncio.wait_for(started.wait(), 3)
            response = await worker_b.post(f"{route}/messages", json=payload)
            assert response.status_code == 202 and response.json()["status"] == "running"
        finally:
            release.set()
            first = await running
        assert "checked round two result" in first.text
        replay = (await worker_b.post(f"{route}/messages", json=payload)).json()
        recovered = await worker_b.get(f"{route}/turns/{key}")
        assert recovered.headers["cache-control"] == "no-store"
        assert recovered.json()["result"] == replay
        assert replay["answer"] == "checked round two result"
        assert executions == 1 and not sqlstates
    async with sessions() as db:
        count = await db.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id == sid))
        assert count == 2


@pytest.fixture
async def turn_env(isolated_pg, monkeypatch):
    sessions, sqlstates = isolated_pg
    owner, outsider, sid = uuid4(), uuid4(), uuid4()
    async with sessions.begin() as db:
        db.add_all([
            User(id=owner, username="turn-owner", email="turn-owner@example.test", hashed_password="fixture"),
            User(id=outsider, username="turn-outsider", email="turn-outsider@example.test", hashed_password="fixture"),
        ])
        await db.flush()
        db.add(ChatSession(id=sid, user_id=owner, title="Turn fixture"))
    monkeypatch.setattr(chat, "AsyncSessionLocal", sessions)
    return sessions, sqlstates, owner, outsider, sid


def turn_app(sessions, owner):
    app = FastAPI()
    app.include_router(chat.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=owner)

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_same_key_conflict_distinct_keys_and_hidden_session(turn_env, monkeypatch) -> None:
    sessions, sqlstates, owner, outsider, sid = turn_env
    key = str(uuid4())
    executions = 0

    async def process(**kwargs):
        nonlocal executions
        executions += 1
        return OrchestratorResult(answer="checked", metadata={"status": "failed", "error_code": "FIXTURE_FAILED"})

    monkeypatch.setattr(chat, "process_message", process)
    route = f"/api/v1/chat/sessions/{sid}"
    payload = {"content": "normalized question", "client_turn_id": key}
    async with turn_app(sessions, owner) as api, turn_app(sessions, outsider) as foreign:
        r = await api.post(f"{route}/messages", json={**payload, "content": "  normalized question  "})
        assert r.status_code == 200 and r.json()["status"] == "failed"
        for extra in ({"content": "different"}, {"output_language": "en-US"}):
            assert (await api.post(f"{route}/messages/stream", json={**payload, **extra})).status_code == 409
        replay = await api.get(f"{route}/turns/{key}")
        assert replay.json()["result"] == r.json()
        history = (await api.get(route)).json()
        assert history["messages"][-1]["metadata"]["status"] == "failed"
        assert (await foreign.get(f"{route}/turns/{key}")).status_code == 404
        assert (await foreign.post(f"{route}/messages", json=payload)).status_code == 404
        assert (await api.post(f"{route}/messages", json={**payload, "client_turn_id": str(uuid4())})).status_code == 200
        assert (await api.post(f"{route}/messages", json={"content": "legacy JSON"})).status_code == 200
        assert executions == 3
        assert (await api.delete(route)).status_code == 204
        assert (await api.get(f"{route}/turns/{key}")).status_code == 404
        assert (await api.post(f"{route}/messages", json=payload)).status_code == 404
    assert not sqlstates


@pytest.mark.asyncio
@pytest.mark.parametrize("first_protocol", ["messages", "messages/stream"])
async def test_orchestrator_failure_survives_all_result_projections(turn_env, monkeypatch, first_protocol) -> None:
    from app.agents import chat_orchestrator

    sessions, _, owner, _, sid = turn_env
    runs = 0

    async def empty_skill_result(*args, **kwargs):
        nonlocal runs
        runs += 1
        return OrchestratorResult(answer=" ", metadata={"skill_data": {
            "status": "completed", "error_code": "INTERNAL_SKILL_CODE",
        }})

    monkeypatch.setattr(chat_orchestrator, "_dispatch_message", empty_skill_result)
    route = f"/api/v1/chat/sessions/{sid}"
    key = str(uuid4())
    payload = {"content": "空白答复回归", "client_turn_id": key}
    async with turn_app(sessions, owner) as api:
        second_protocol = "messages/stream" if first_protocol == "messages" else "messages"
        responses = {}
        for protocol in (first_protocol, second_protocol):
            responses[protocol] = await api.post(f"{route}/{protocol}", json=payload)
            assert responses[protocol].status_code == 200
        result = responses["messages"].json()
        assert (result["status"], result["metadata"]["error_code"]) == ("failed", "EMPTY_FINAL_ANSWER")
        events = [json.loads(line[6:]) for line in responses["messages/stream"].text.splitlines()
                  if line.startswith("data: ")]
        for name in ("answer_completed", "agent_completed"):
            event = next(row for row in events if row["event_type"] == name)
            assert (event["payload"]["status"], event["payload"]["error_code"]) == ("failed", "EMPTY_FINAL_ANSWER")
        turn = (await api.get(f"{route}/turns/{key}")).json()
        assert turn["status"] == "completed" and turn["result"] == result
        assistant = (await api.get(route)).json()["messages"][-1]
        assert assistant["content"] == result["answer"]
        assert (assistant["metadata"]["status"], assistant["metadata"]["error_code"]) == ("failed", "EMPTY_FINAL_ANSWER")
        async with sessions.begin() as db:
            message = await db.get(ChatMessage, UUID(result["assistant_message_id"]))
            assert message.msg_metadata["status"] == "failed"
            assert message.msg_metadata["error_code"] == "EMPTY_FINAL_ANSWER"
            message.msg_metadata = {**message.msg_metadata, "status": "completed"}
        assert (await api.post(f"{route}/messages", json=payload)).json() == result
        assert (await api.get(f"{route}/turns/{key}")).json()["result"] == result
        history = (await api.get(route)).json()["messages"][-1]
        assert history["metadata"] == assistant["metadata"]
    assert runs == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("shadow_enabled", [False, True])
async def test_pdf_shadow_is_scheduled_once_across_protocol_replays(turn_env, monkeypatch, shadow_enabled) -> None:
    from unittest.mock import AsyncMock, MagicMock

    from app.agent_runtime.shadow_correlation import SHADOW_CORRELATION_HEADER
    from app.agent_runtime.shadow_diagnostics import pi_shadow_diagnostics_sink
    from app.agent_runtime.shadow_runner import pi_compatible_shadow_runner
    from app.core.config import settings
    from app.services.official_report_domain_service import official_report_domain_service

    sessions, _, owner, _, sid = turn_env
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", sessions)
    monkeypatch.setattr(settings, "chat_runtime_mode", "legacy")
    monkeypatch.setattr(settings, "agent_executor_mode", "pi_compatible_shadow" if shadow_enabled else "legacy")
    monkeypatch.setattr(settings, "pi_agent_shadow_enabled", shadow_enabled)
    monkeypatch.setattr(settings, "pi_agent_allowed_agents", "official_report_pdf_pi_v1")
    report = AsyncMock(return_value=[{"report_id": 15, "report_year": 2024, "pdf_url": "https://fixture.test/report.pdf"}])
    monkeypatch.setattr(official_report_domain_service, "list_official_annual_reports", report)
    observed = asyncio.Event()

    async def run_shadow(**kwargs):
        observed.set()
        return {"status": "success"}

    shadow = AsyncMock(side_effect=run_shadow)
    diagnostics = MagicMock()
    monkeypatch.setattr(pi_compatible_shadow_runner, "run_official_report_pdf_shadow_with_new_session", shadow)
    monkeypatch.setattr(pi_shadow_diagnostics_sink, "record", diagnostics)
    key = str(uuid4())
    route = f"/api/v1/chat/sessions/{sid}"
    body = {"content": "贵州茅台 年报PDF", "client_turn_id": key}
    correlation = {"request_trace_id": "round3-trace", "shadow_run_id": "round3-shadow"}
    headers = {SHADOW_CORRELATION_HEADER: json.dumps(correlation)}
    async with turn_app(sessions, owner) as api:
        first = await api.post(f"{route}/messages/stream", json=body, headers=headers)
        assert first.status_code == 200 and "fixture.test/report.pdf" in first.text
        if shadow_enabled:
            await asyncio.wait_for(observed.wait(), 1)
        replay = await api.post(f"{route}/messages", json=body, headers=headers)
        assert replay.status_code == 200 and replay.json() == (await api.get(f"{route}/turns/{key}")).json()["result"]
    report.assert_awaited_once()
    assert shadow.await_count == diagnostics.call_count == int(shadow_enabled)
    if shadow_enabled:
        assert shadow.await_args.kwargs["correlation"] == diagnostics.call_args.kwargs["correlation"] == correlation


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["answer", "answer_and_marker", "marker_only", "marker_without_snapshot"])
async def test_commit_response_lost_reconciles_committed_answer_and_evidence(turn_env, monkeypatch, tamper) -> None:
    from app.services.chat_turn_service import ChatTurnService

    sessions, _, owner, _, sid = turn_env
    original = ChatTurnService._complete
    key = str(uuid4())
    runs = 0

    async def commit_then_lose(self, claim, body, result):
        await original(self, claim, body, result)
        raise OSError("simulated lost commit acknowledgement")

    async def process(**kwargs):
        nonlocal runs
        runs += 1
        metadata = {} if tamper == "marker_without_snapshot" else {
            "skill_data": {"verified_facts": [{"metric": "operating_cashflow", "value": "1.00"}]},
        }
        return OrchestratorResult(answer="checked amount", metadata=metadata)

    monkeypatch.setattr(ChatTurnService, "_complete", commit_then_lose)
    monkeypatch.setattr(chat, "process_message", process)
    route = f"/api/v1/chat/sessions/{sid}"
    async with turn_app(sessions, owner) as api:
        payload = {"content": "commit lost", "client_turn_id": key}
        wire = await api.post(f"{route}/messages/stream", json=payload)
        assert "checked amount" in wire.text
        view = (await api.get(f"{route}/turns/{key}")).json()
        result = view["result"]
        assert result["answer"] == "checked amount" and runs == 1
        has_snapshot = tamper != "marker_without_snapshot"
        assert result["metadata"].get("evidence_available", False) is has_snapshot
        evidence_route = f"{route}/messages/{result['assistant_message_id']}/evidence"
        assert (await api.get(evidence_route)).status_code == (200 if has_snapshot else 404)
        assert (await api.get(route)).status_code == 200
        async with sessions.begin() as db:
            message = await db.get(ChatMessage, UUID(result["assistant_message_id"]))
            if tamper.startswith("answer"):
                message.content = "tampered"
            if tamper != "answer":
                metadata = dict(message.msg_metadata)
                if has_snapshot:
                    metadata.pop("evidence_available")
                else:
                    metadata["evidence_available"] = True
                message.msg_metadata = metadata
        for path in (route, f"{route}/turns/{key}", evidence_route):
            invalid = await api.get(path)
            assert invalid.status_code == 503 and "tampered" not in invalid.text
        assert (await api.post(f"{route}/messages", json=payload)).status_code == 503
        session_list = f"/api/v1/chat/sessions"
        for path in (session_list, f"{session_list}/search?q=tampered"):
            previews = await api.get(path)
            assert previews.status_code == 200 and "tampered" not in previews.text
        assert runs == 1



@pytest.mark.asyncio
async def test_final_commit_rollback_leaves_no_assistant_or_evidence(turn_env, monkeypatch) -> None:
    from sqlalchemy import event
    from app.models.chat import ChatEvidenceSnapshot, ChatTurn

    sessions, _, owner, _, sid = turn_env
    key = str(uuid4())

    async def process(**kwargs):
        return OrchestratorResult(
            answer="must not publish after rollback",
            metadata={"skill_data": {"verified_facts": [{"metric": "roe", "value": "1.00"}]}},
        )

    def fail_final_commit(db):
        if any(isinstance(item, ChatTurn) and item.status == "completed" for item in db.dirty):
            raise RuntimeError("injected final commit failure")

    listener = sessions.class_.sync_session_class
    event.listen(listener, "before_commit", fail_final_commit)
    monkeypatch.setattr(chat, "process_message", process)
    route = f"/api/v1/chat/sessions/{sid}"
    try:
        async with turn_app(sessions, owner) as api:
            wire = await api.post(f"{route}/messages/stream", json={"content": "commit rollback", "client_turn_id": key})
            assert "must not publish" not in wire.text and "message_persisted" not in wire.text
            view = (await api.get(f"{route}/turns/{key}")).json()
            assert view["status"] == "failed" and view["result"] is None
            assert (await api.get(route)).json()["messages"][0]["role"] == "user"
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(ChatEvidenceSnapshot)) == 0
            assert await db.scalar(select(func.count()).select_from(ChatMessage)) == 1
    finally:
        event.remove(listener, "before_commit", fail_final_commit)


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["expired", "deleted", "disconnected"])
async def test_late_worker_cannot_commit_or_reacquire(turn_env, condition) -> None:
    from sqlalchemy import update
    from app.models.chat import ChatMessageSendRequest, ChatTurn
    from app.services import chat_service
    from app.services.chat_turn_service import ChatTurnError, ChatTurnService

    sessions, sqlstates, owner, _, sid = turn_env
    service = ChatTurnService(sessions)
    body = ChatMessageSendRequest(content="late worker", client_turn_id=uuid4())
    claim = await service.register(sid, owner, body)
    calls = 0

    async def process(**kwargs):
        nonlocal calls
        calls += 1
        if condition == "disconnected":
            raise asyncio.CancelledError
        async with sessions.begin() as db:
            if condition == "expired":
                await db.execute(update(ChatTurn).where(ChatTurn.id == claim.view.turn_id).values(deadline_at=func.now()))
            else:
                await chat_service.soft_delete_session(db, sid, owner)
        return OrchestratorResult(answer="late result")

    if condition == "deleted":
        with pytest.raises(ChatTurnError, match="CHAT_SESSION_NOT_AVAILABLE"):
            await service.execute(claim, body, process)
        with pytest.raises(ChatTurnError, match="CHAT_TURN_NOT_FOUND"):
            await service.read(sid, owner, body.client_turn_id)
    else:
        if condition == "disconnected":
            with pytest.raises(asyncio.CancelledError):
                await service.execute(claim, body, process)
        else:
            await service.execute(claim, body, process)
        replay = await service.register(sid, owner, body)
        assert not replay.acquired and replay.view.status == "interrupted"
        assert (await service.execute(replay, body, process)).result is None
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ChatMessage)) == 1
    assert calls == 1 and not sqlstates


@pytest.mark.asyncio
async def test_confirm_cancel_race_and_lost_response_readback(turn_env, monkeypatch) -> None:
    from app.agents.chat_confirmation import make_confirmation

    sessions, sqlstates, owner, outsider, sid = turn_env
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def prepare(**kwargs):
        return OrchestratorResult(answer="", confirmation=make_confirmation("add_watchlist", "confirm?", {"symbol": "600519"}))

    async def execute_action(**kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await asyncio.wait_for(release.wait(), 5)
        return SimpleNamespace(ok=True, answer="action executed", cards=[], tool_events=[])

    monkeypatch.setattr(chat, "process_message", prepare)
    monkeypatch.setattr(chat, "process_confirm", execute_action)
    route = f"/api/v1/chat/sessions/{sid}"
    async with turn_app(sessions, owner) as first, turn_app(sessions, owner) as second, turn_app(sessions, outsider) as other:
        result = (await first.post(f"{route}/messages", json={"content": "prepare confirmation"})).json()
        body = {"confirmation_id": result["confirmation"]["id"]}
        confirmed = asyncio.create_task(first.post(f"{route}/confirm", json={**body, "confirmed": True}))
        await asyncio.wait_for(started.wait(), 3)
        cancelled = asyncio.create_task(second.post(f"{route}/confirm", json={**body, "confirmed": False}))
        assert (await other.post(f"{route}/confirm", json={**body, "confirmed": False})).status_code == 404
        release.set()
        assert (await confirmed).status_code == 200
        assert (await cancelled).status_code == 409
        history = (await second.get(route)).json()["messages"]
        assert next(m["confirmation"]["status"] for m in history if m["confirmation"]) == "executed"
        assert len([m for m in history if m["content"] == "action executed"]) == 1
    assert calls == 1 and not sqlstates


@pytest.mark.asyncio
async def test_registration_rolls_back_user_and_claim_together(turn_env, monkeypatch) -> None:
    from sqlalchemy import text

    sessions, _, owner, _, sid = turn_env
    key = str(uuid4())
    runs = 0

    async def process(**kwargs):
        nonlocal runs
        runs += 1
        return OrchestratorResult(answer="checked")

    # A deferred database trigger fires at transaction commit, after the user insert.
    async with sessions.begin() as db:
        await db.execute(text("""
            CREATE FUNCTION round2_reject_registration() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'registration commit rejected'; END;
            $$
        """))
        await db.execute(text("""
            CREATE CONSTRAINT TRIGGER round2_reject_registration AFTER INSERT ON chat_turns
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION round2_reject_registration()
        """))

    monkeypatch.setattr(chat, "process_message", process)
    route = f"/api/v1/chat/sessions/{sid}"
    payload = {"content": "registration rollback", "client_turn_id": key}
    async with turn_app(sessions, owner) as api:
        assert (await api.post(f"{route}/messages", json=payload)).status_code == 503
        assert (await api.get(f"{route}/turns/{key}")).status_code == 404
        assert (await api.get(route)).json()["messages"] == []
        assert runs == 0
        async with sessions.begin() as db:
            await db.execute(text("DROP TRIGGER round2_reject_registration ON chat_turns"))
            await db.execute(text("DROP FUNCTION round2_reject_registration()"))
        assert (await api.post(f"{route}/messages", json=payload)).status_code == 200
        assert runs == 1


@pytest.mark.asyncio
async def test_chat_turn_migration_roundtrip_preserves_legacy_history(turn_env) -> None:
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect
    from app.services.chat_service import save_user_message

    sessions, _, owner, _, sid = turn_env
    async with sessions.begin() as db:
        await save_user_message(db, sid, owner, "legacy retained", "zh-CN")

    def cycle(conn):
        migration = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic")).get_revision("v0w1x2y3z4a5").module
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
            assert not inspect(conn).has_table("chat_turns")
            assert conn.execute(select(ChatMessage.content)).scalar_one() == "legacy retained"
            migration.upgrade()
            assert inspect(conn).has_table("chat_turns")

    async with sessions.begin() as db:
        conn = await db.connection()
        await conn.run_sync(cycle)
