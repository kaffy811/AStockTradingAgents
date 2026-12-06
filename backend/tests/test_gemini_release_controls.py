"""Regression checks for Gemini diagnostics and the persisted release receipt."""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from redis.asyncio import Redis

from app.core import database, release_model_probe
from app.dependencies import get_current_user
from app.routers import llm
from app.services.report_analysis_trace_service import ReportAnalysisTraceRecorder
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def diagnostic_app(admin: bool) -> FastAPI:
    app = FastAPI()
    app.include_router(llm.router)
    actor = SimpleNamespace(id=uuid4(), is_admin=admin)
    app.dependency_overrides[get_current_user] = lambda: actor
    return app


@pytest.mark.parametrize("path", ["/llm/test", "/llm/test-pro"])
async def test_diagnostics_reject_ordinary_accounts_before_reservation(monkeypatch, path):
    reserve = AsyncMock()
    invoke = AsyncMock()
    monkeypatch.setattr(llm, "_reserve_diagnostic_call", reserve)
    monkeypatch.setattr(llm, "_test_model", invoke)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=diagnostic_app(False)), base_url="http://test") as client:
        response = await client.post(path, json={"message": "diagnose"})
    assert response.status_code == 403 and response.json()["detail"] == "Admin access required"
    reserve.assert_not_awaited()
    invoke.assert_not_awaited()


async def test_diagnostics_limit_input_and_fail_closed_without_redis(monkeypatch):
    invoke = AsyncMock()
    monkeypatch.setattr(llm, "_test_model", invoke)
    monkeypatch.setattr(llm, "get_redis", lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=diagnostic_app(True)), base_url="http://test") as client:
        for message in (" ", "x" * 513):
            assert (await client.post("/llm/test", json={"message": message})).status_code == 422
        response = await client.post("/llm/test", json={"message": "ok"})
    assert response.status_code == 503 and response.json()["detail"] == "LLM_DIAGNOSTIC_BUDGET_UNAVAILABLE"
    invoke.assert_not_awaited()


async def test_real_redis_shares_diagnostic_budget_across_endpoints_and_accounts(monkeypatch):
    socket = os.environ.get("TRADING_GEMINI_TEST_REDIS_SOCKET")
    if not socket:
        pytest.skip("provide a private Redis Unix socket for this integration test")
    assert Path(socket).parent.stat().st_mode & 0o077 == 0
    redis = Redis(unix_socket_path=socket)
    invoke = AsyncMock(return_value=llm.ChatResponse(model="gemini-fixture", reply="ok"))
    monkeypatch.setattr(llm, "_test_model", invoke)
    monkeypatch.setattr(llm, "get_redis", lambda: redis)
    monkeypatch.setattr(llm.settings, "app_env", f"gemini-test-{uuid4().hex}")

    async def run(app: FastAPI, count: int) -> list[int]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            responses = await asyncio.gather(*(client.post(
                "/llm/test-pro" if i % 2 else "/llm/test", json={"message": "probe"},
            ) for i in range(count)))
        assert all(r.headers.get("Retry-After") for r in responses if r.status_code == 429)
        return [r.status_code for r in responses]

    try:
        assert sorted(await run(diagnostic_app(True), 4)) == [200, 200, 429, 429]
        responses = await asyncio.gather(*(run(diagnostic_app(True), 2) for _ in range(6)))
        assert sorted(status for pair in responses for status in pair) == [200] * 8 + [429] * 4
        assert invoke.await_count == 10
    finally:
        await redis.aclose()


async def test_release_receipt_requires_one_actual_model_call_from_the_pinned_runtime(isolated_pg, monkeypatch):
    sessions, _ = isolated_pg
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))

    def create_schema(conn):
        with Operations.context(MigrationContext.configure(conn)):
            for revision in ("q5r6s7t8u9v0", "r6s7t8u9v0w1"):
                scripts.get_revision(revision).module.upgrade()

    async with sessions.begin() as db:
        await (await db.connection()).run_sync(create_schema)
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(release_model_probe, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(release_model_probe.settings, "deployment_release_id", "fixture")
    commit, image, nonce, request_id = "a" * 40, "image@sha256:" + "b" * 64, uuid4().hex, uuid4().hex
    model = "gemini-3.8-flash"
    monkeypatch.setenv("GIT_SHA", commit)
    monkeypatch.setenv("IMAGE_DIGEST", image)
    trace = ReportAnalysisTraceRecorder(request_id=request_id)
    await trace.initialize(question="累计基本每股收益", session_id=None, market="CN", symbol="002428", report_id=42, years=None)
    await trace.start("S0", {"force_refresh": True, "release_smoke_nonce": nonce})
    await trace.finish("S0")
    await trace.skip("S6", "FINAL_ANSWER_CACHE_HIT")
    await trace.start("S7")
    await trace.finish("S7")
    await trace.finalize({"status": "partial_success"})
    args = dict(request_id=request_id, nonce=nonce, report_id=42, model=model, commit=commit, image=image, release_id="fixture")
    assert not await release_model_probe.verify_receipt(**args)

    for upstream, attempts in (("gemini-other", 1), (model, 2), (model, 1)):
        await trace.start("S6")
        await trace.finish("S6", payload={"model_call": {
            "provider": "gemini", "model": model, "upstream_model": upstream, "attempts": attempts, "successes": 1,
        }})
        assert await release_model_probe.verify_receipt(**args) is (upstream == model and attempts == 1)
    assert not await release_model_probe.verify_receipt(**{**args, "nonce": uuid4().hex})
    assert not await release_model_probe.verify_receipt(**{**args, "image": "other"})


async def test_pdf_preparation_respects_shared_global_and_actor_limits(monkeypatch):
    from contextlib import AsyncExitStack
    from app.services import report_generation_budget as budget

    socket = os.environ.get("TRADING_GEMINI_TEST_REDIS_SOCKET")
    if not socket:
        pytest.skip("provide a private Redis Unix socket for this integration test")
    redis = Redis(unix_socket_path=socket)
    monkeypatch.setattr(budget.limits, "_get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(budget.settings, "enable_report_chat_rate_limit", True)
    monkeypatch.setattr(budget.settings, "report_chat_global_concurrency", 12)
    monkeypatch.setattr(budget.settings, "report_chat_user_concurrency", 2)
    actors = [str(uuid4()) for _ in range(3)]
    async def admission(actor, stack):
        return await stack.enter_async_context(budget.report_generation_admission(
            actor, global_concurrency=2, user_concurrency=1,
        ))
    try:
        async with AsyncExitStack() as stack:
            assert (await admission(actors[0], stack)).allowed
            assert not (await admission(actors[0], stack)).allowed
            assert (await admission(actors[1], stack)).allowed
            assert not (await admission(actors[2], stack)).allowed
        async with AsyncExitStack() as stack:
            assert (await admission(actors[2], stack)).allowed
    finally:
        await redis.aclose()
