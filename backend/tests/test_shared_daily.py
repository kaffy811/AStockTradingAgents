"""Coverage and exact batch lineage through the shared close paths."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pandas as pd
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents import chat_orchestrator
from app.core.config import settings
from app.models.chat import ChatSession
from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
from app.models.user import User
from app.routers import chat
from app.services import tushare_eod_gateway as gateway
from app.services.chat_evidence import build_evidence_payload
from app.services.security_entity_resolver import SecurityEntityResolver
from app.services.shared_daily import (
    MARKET_ZONE, PILOT_INDUSTRIES, batch_hash, industry_manifest, normalize_daily, read_shared_industry_coverage,
)
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_round2_turns import turn_app


def daily_row(ts_code, day, **overrides):
    return {
        "ts_code": ts_code, "trade_date": day.strftime("%Y%m%d"),
        "open": 10, "high": 12, "low": 9, "close": 11, "pre_close": 10,
        "change": 1, "pct_chg": 10, "vol": 1000, "amount": 250.5,
        **overrides,
    }


@pytest.mark.parametrize("bad", ["duplicate", "date", "exchange", "cap"])
def test_daily_batch_rejects_global_identity_and_truncation_errors(bad):
    day = date(2026, 11, 10)
    first = daily_row("688146.SH", day)
    if bad == "cap":
        rows = [first] * 6000
    else:
        rows = [first, {
            "duplicate": first,
            "date": daily_row("600519.SH", date(2026, 11, 9)),
            "exchange": daily_row("600519.SZ", day),
        }[bad]]
    with pytest.raises(ValueError, match="DAILY_"):
        normalize_daily(rows, day)


def test_membership_gaps_block_only_the_affected_industry():
    day = date(2026, 11, 10)
    quotes, invalid = normalize_daily([
        daily_row("688146.SH", day),
        daily_row("600519.SH", day, amount=0),
        daily_row("601398.SH", day),
        daily_row("601288.SH", day),
    ], day)
    memberships = {code: {"688146.SH": "中船特气"} for code in PILOT_INDUSTRIES}
    memberships["801081"].update({"600519.SH": "无效行情", "000001.SZ": "无日线"})
    memberships["801780"] = {"601398.SH": "工商银行", "601288.SH": "农业银行"}
    coverage = industry_manifest(memberships, quotes, invalid, {})
    assert len(coverage) == 10
    assert coverage["801081"]["status"] == "INSUFFICIENT_COVERAGE"
    assert coverage["801081"]["missing"] == {"invalid_daily": 1, "daily_row_missing": 1}
    assert coverage["801780"]["status"] == "published"
    assert [row["ts_code"] for row in coverage["801780"]["rankings"]] == ["601288.SH", "601398.SH"]


async def test_chat_stock_and_industries_use_same_published_batch(isolated_pg, monkeypatch):
    sessions, _ = isolated_pg
    monkeypatch.setattr(settings, "tushare_shared_daily_enabled", True)
    monkeypatch.setattr(gateway, "AsyncSessionLocal", sessions)
    fake_client = Mock(
        get_daily=AsyncMock(side_effect=AssertionError("shared path must not fetch daily")),
        get_daily_basic=AsyncMock(return_value=pd.DataFrame()),
        get_stock_basic=AsyncMock(return_value=pd.DataFrame()),
        get_fina_indicator=AsyncMock(return_value=pd.DataFrame()),
    )
    monkeypatch.setattr(gateway.tushare_eod_gateway, "client", fake_client)
    monkeypatch.setattr(gateway.company_v2_snapshot_cache_service, "get_swr", AsyncMock(return_value=(None, "miss", None)))
    monkeypatch.setattr(gateway.company_v2_snapshot_cache_service, "set_swr", AsyncMock())
    monkeypatch.setattr(chat_orchestrator, "security_entity_resolver", SecurityEntityResolver(sample_rows=[
        {"market": "CN", "symbol": "688146", "short_name": "中船特气", "exchange": "SSE"},
        {"market": "CN", "symbol": "600519", "short_name": "贵州茅台", "exchange": "SSE"},
    ]))
    now = datetime.now(timezone.utc)
    day = (now - timedelta(days=1)).astimezone(MARKET_ZONE).date()
    quotes, invalid = normalize_daily([daily_row("688146.SH", day)], day)
    coverage = industry_manifest({code: {"688146.SH": "中船特气"} for code in PILOT_INDUSTRIES}, quotes, invalid, {})
    batch_id = uuid4()
    digest = batch_hash(day, quotes, coverage)
    async with sessions.begin() as db:
        connection = await db.connection()
        for model in (SharedDailyBatch, SharedDailyQuote):
            await connection.run_sync(model.__table__.create)
        db.add_all([
            SharedDailyBatch(
                id=batch_id, trade_date=day, state="published", input_hash=digest,
                fetched_at=now - timedelta(minutes=5), published_at=now - timedelta(minutes=4), coverage=coverage,
            ),
            SharedDailyBatch(
                trade_date=day + timedelta(days=1), state="published", input_hash=digest,
                fetched_at=now, published_at=now + timedelta(hours=1), coverage={},
            ),
        ])
        await db.flush()
        db.add(SharedDailyQuote(batch_id=batch_id, ts_code="688146.SH", values=quotes["688146.SH"]))
    async with sessions() as db:
        summaries = await read_shared_industry_coverage(db, {"801780", "unknown"}, now)
        assert list(summaries) == ["801780"]
        assert summaries["801780"]["trade_date"] == day.isoformat()
        assert summaries["801780"]["data_quality"]["batch_id"] == str(batch_id)
        assert summaries["801780"]["data_quality"]["coverage_pct"] == 100
        assert "amount" not in summaries["801780"]
        for label in ("半导体收盘榜", "银行收盘榜"):
            ranking = await chat_orchestrator.process_message(label, db, uuid4())
            evidence = build_evidence_payload(ranking.metadata)
            assert evidence["scope"]["batch_id"] == str(batch_id)
            assert evidence["scope"]["input_hash"] == digest
            assert evidence["records"][0]["amount_cny"] == 250500
        stock = await chat_orchestrator.process_message("688146 盘后行情", db, uuid4())
        evidence = build_evidence_payload(stock.metadata)
        close = next(row for row in evidence["facts"] if row["metric"] == "close")
        assert close["batch_id"] == str(batch_id) and close["input_hash"] == digest
        assert close["ts_code"] == "688146.SH" and close["canonical_value"] == "11"
        missing = await gateway.tushare_eod_gateway.get_company_snapshot("CN", "600519", use_cache=False)
        assert missing["modules"]["quote"]["reason_code"] == "EOD_BATCH_QUOTE_UNAVAILABLE"
    fake_client.get_daily.assert_not_awaited()


async def test_eight_stock_turns_release_connections_before_provider_io(isolated_pg, monkeypatch):
    sessions, _ = isolated_pg
    owner = uuid4()
    session_ids = [uuid4() for _ in range(8)]
    now = datetime.now(timezone.utc)
    day = (now - timedelta(days=1)).astimezone(MARKET_ZONE).date()
    ts_code = "688146.SH"
    quotes, _ = normalize_daily([daily_row(ts_code, day)], day)
    batch_id = uuid4()
    digest = batch_hash(day, quotes, {})
    async with sessions.begin() as db:
        schema = await db.scalar(select(func.current_schema()))
        connection = await db.connection()
        for model in (SharedDailyBatch, SharedDailyQuote):
            await connection.run_sync(model.__table__.create)
        db.add(User(id=owner, username="pool-owner", email="pool-owner@example.test", hashed_password="fixture"))
        db.add(SharedDailyBatch(id=batch_id, trade_date=day, state="published", input_hash=digest, coverage={},
                                fetched_at=now - timedelta(minutes=5), published_at=now - timedelta(minutes=4)))
        await db.flush()
        db.add_all(ChatSession(id=sid, user_id=owner, title="Pool regression") for sid in session_ids)
        db.add(SharedDailyQuote(batch_id=batch_id, ts_code=ts_code, values=quotes[ts_code]))

    engine = create_async_engine(sessions.kw["bind"].url, pool_size=4, max_overflow=0, pool_timeout=2,
                                 connect_args={"server_settings": {"search_path": schema}})
    limited_sessions = async_sessionmaker(engine, expire_on_commit=False)
    resolution_ready, providers_ready, release_providers = asyncio.Event(), asyncio.Event(), asyncio.Event()
    resolving = providers = 0
    resolver = SecurityEntityResolver(sample_rows=[
        {"market": "CN", "symbol": "688146", "short_name": "中船特气", "exchange": "SSE"},
    ])
    resolve = resolver.resolve

    async def resolve_with_read(db, *args, **kwargs):
        nonlocal resolving
        await db.scalar(select(1))
        resolving += 1
        if resolving == 4:
            resolution_ready.set()
        await resolution_ready.wait()
        return await resolve(db, *args, **kwargs)

    async def slow_profile(**kwargs):
        nonlocal providers
        providers += 1
        if providers == 8:
            providers_ready.set()
        await release_providers.wait()
        return pd.DataFrame()

    fake_client = Mock(get_daily=AsyncMock(side_effect=AssertionError("unexpected vendor daily request")),
                       get_daily_basic=AsyncMock(return_value=pd.DataFrame()), get_stock_basic=slow_profile,
                       get_fina_indicator=AsyncMock(return_value=pd.DataFrame()))
    monkeypatch.setattr(settings, "tushare_shared_daily_enabled", True)
    monkeypatch.setattr(chat, "AsyncSessionLocal", limited_sessions)
    monkeypatch.setattr(gateway, "AsyncSessionLocal", limited_sessions)
    monkeypatch.setattr(gateway.tushare_eod_gateway, "client", fake_client)
    monkeypatch.setattr(gateway.company_v2_snapshot_cache_service, "get_swr", AsyncMock(return_value=(None, "miss", None)))
    monkeypatch.setattr(gateway.company_v2_snapshot_cache_service, "set_swr", AsyncMock())
    monkeypatch.setattr(resolver, "resolve", resolve_with_read)
    monkeypatch.setattr(chat_orchestrator, "security_entity_resolver", resolver)
    try:
        async with turn_app(limited_sessions, owner) as client:
            requests = [asyncio.create_task(client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "688146 盘后行情", "client_turn_id": str(uuid4())},
            )) for sid in session_ids]
            try:
                await asyncio.wait_for(providers_ready.wait(), 7)
                assert engine.pool.checkedout() == 0
            finally:
                release_providers.set()
                results = await asyncio.gather(*requests, return_exceptions=True)
            for sid, response in zip(session_ids, results, strict=True):
                assert response.status_code == 200, response.text
                answer = response.json()
                assert answer["metadata"]["evidence_available"] is True
                evidence = await client.get(f"/api/v1/chat/sessions/{sid}/messages/{answer['assistant_message_id']}/evidence")
                assert evidence.status_code == 200
                payload = evidence.json()["payload"]
                close = next(fact for fact in payload["facts"] if fact["metric"] == "close")
                assert close["batch_id"] == str(batch_id) and close["input_hash"] == digest
        fake_client.get_daily.assert_not_awaited()
    finally:
        await engine.dispose()
