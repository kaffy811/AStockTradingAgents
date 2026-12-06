# ruff: noqa: F811
# Imported pytest fixtures intentionally share test parameter names.
"""Real private PostgreSQL, fake credentials, no external HTTP."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text, event
from sqlalchemy.orm import Session

from app.services.provider_request_budget import (
    PostgresAccountPermit,
    ProviderBudgetError,
    approve_policy,
)
from tests.test_industry_publication_transactions import v2_db  # noqa:F401
from tests.test_chat_review_r7 import isolated_pg  # noqa:F401

ACCOUNT = "3" * 64
TOKEN = "fixture-provider-token"
HASH = "4" * 64


async def configured(
    sessions, daily=20, minute=20, token=TOKEN, account=ACCOUNT, clock=None
):
    now = clock.now if clock else datetime.now(timezone.utc)
    await approve_policy(
        sessions,
        account_ref=account,
        token=token,
        daily_limit=daily,
        minute_limit=minute,
        valid_from=now - timedelta(minutes=1),
        valid_until=now + timedelta(hours=1),
        approved_by="fixture:operator",
        manifest_hash=HASH,
    )
    return PostgresAccountPermit(
        sessions, account, token, **({"_clock": clock} if clock else {})
    )


async def test_concurrent_atomic_quota_and_same_id_replay(v2_db):
    permit = await configured(v2_db, daily=3)

    async def call():
        try:
            return await permit.reserve(uuid4(), "daily", HASH)
        except ProviderBudgetError:
            return False

    assert sum(await asyncio.gather(*(call() for _ in range(12)))) == 3
    async with v2_db() as db:
        assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 3


async def test_same_id_two_connections_execute_once_and_conflicts_are_domain_errors(
    v2_db,
):
    permit = await configured(v2_db)
    key = uuid4()
    assert sorted(
        await asyncio.gather(
            permit.reserve(key, "daily", HASH), permit.reserve(key, "daily", HASH)
        )
    ) == [False, True]
    with pytest.raises(ProviderBudgetError, match="ID_CONFLICT"):
        await permit.reserve(key, "stock_basic", HASH)


async def test_timeout_unknown_is_charged_and_only_registered_failed_429_can_retry(
    v2_db,
):
    permit = await configured(v2_db, daily=2)
    key = uuid4()
    assert await permit.reserve(key, "daily", HASH)
    await permit.outcome(key, "unknown", "transport_timeout")
    with pytest.raises(ProviderBudgetError, match="RETRY_NOT_REGISTERED"):
        await permit.reserve(uuid4(), "daily", HASH, retry_of=key)
    second = uuid4()
    assert await permit.reserve(second, "daily", HASH)
    with pytest.raises(ProviderBudgetError, match="EXHAUSTED"):
        await permit.reserve(uuid4(), "daily", HASH)


async def test_registered_rate_limit_retry_is_single_use(v2_db):
    permit = await configured(v2_db)
    key = uuid4()
    await permit.reserve(key, "daily", HASH)
    await permit.outcome(key, "failed", "rate_limited")
    assert await permit.reserve(uuid4(), "daily", HASH, retry_of=key)
    with pytest.raises(ProviderBudgetError, match="RETRY_ALREADY_USED"):
        await permit.reserve(uuid4(), "daily", HASH, retry_of=key)


async def test_token_rotation_keeps_account_usage_and_same_token_cannot_create_new_scope(
    v2_db,
):
    first = await configured(v2_db, daily=1)
    await first.reserve(uuid4(), "daily", HASH)
    rotated = await configured(v2_db, daily=1, token="rotated-fixture-token")
    with pytest.raises(ProviderBudgetError, match="EXHAUSTED"):
        await rotated.reserve(uuid4(), "daily", HASH)
    with pytest.raises(ProviderBudgetError, match="ALREADY_BOUND"):
        await configured(v2_db, token=TOKEN, account="f" * 64)


async def test_commit_failure_does_not_issue_a_permit(v2_db):
    permit = await configured(v2_db)

    def fail(session):
        session.flush()
        raise RuntimeError("synthetic commit rejection")

    event.listen(Session, "before_commit", fail)
    try:
        with pytest.raises(RuntimeError):
            await permit.reserve(uuid4(), "daily", HASH)
    finally:
        event.remove(Session, "before_commit", fail)
    async with v2_db() as db:
        assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 0


async def test_missing_or_expired_policy_is_closed(v2_db):
    permit = PostgresAccountPermit(v2_db, ACCOUNT, TOKEN)
    with pytest.raises(ProviderBudgetError, match="CREDENTIAL_SCOPE"):
        await permit.reserve(uuid4(), "daily", HASH)


async def test_budget_records_are_append_only(v2_db):
    from sqlalchemy.exc import DBAPIError

    permit = await configured(v2_db)
    await permit.reserve(uuid4(), "daily", HASH)
    for table in (
        "provider_accounts",
        "provider_credentials",
        "provider_budget_policies",
        "provider_requests",
    ):
        with pytest.raises(DBAPIError):
            async with v2_db.begin() as db:
                await db.execute(text(f"DELETE FROM {table}"))


async def test_outcome_cannot_be_rewritten_or_downgraded_by_late_unknown(v2_db):
    permit = await configured(v2_db)
    key = uuid4()
    await permit.reserve(key, "daily", HASH)
    await permit.outcome(key, "completed", "success", "f" * 64)
    await permit.outcome(key, "unknown", "cancelled")
    assert (await permit.lookup(key))["status"] == "completed"
    with pytest.raises(ProviderBudgetError, match="OUTCOME_CONFLICT"):
        await permit.outcome(key, "failed", "rate_limited")


async def test_commit_ack_loss_never_authorizes_an_outbound_request(v2_db, tmp_path):
    import httpx
    from app.datasource.industry_source_client import (
        ArchivedTushareClient,
        SourceFailure,
    )
    from app.services.industry_source_archive import PrivateSourceArchive
    from tests.industry_source_fixtures import KEY, IDENTITY

    await configured(v2_db)

    class LostAcknowledgement(PostgresAccountPermit):
        async def reserve(self, *args, **kwargs):
            result = await super().reserve(*args, **kwargs)
            if result:
                raise RuntimeError("synthetic commit acknowledgement loss")
            return result

    calls = []

    def handler(request):
        calls.append(request)
        raise AssertionError("HTTP must not start")

    with PrivateSourceArchive(tmp_path / "archive", KEY) as archive:
        permit = LostAcknowledgement(v2_db, ACCOUNT, TOKEN)
        client = ArchivedTushareClient(
            TOKEN, archive, permit, **IDENTITY, transport=httpx.MockTransport(handler)
        )
        key = uuid4()
        with pytest.raises(SourceFailure, match="budget_unavailable"):
            await client.fetch(key, "daily", {"trade_date": "20261117"})
        with pytest.raises(SourceFailure, match="not_reserved"):
            await client.fetch(key, "daily", {"trade_date": "20261117"})
        assert calls == []
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 1


@pytest.mark.parametrize("same_key", [True, False])
async def test_two_independent_processes_share_account_counter(v2_db, same_key):
    import sys

    await configured(v2_db, daily=1)
    async with v2_db() as db:
        schema = await db.scalar(text("SHOW search_path"))
    url = v2_db.kw["bind"].url.render_as_string(hide_password=False)
    first = uuid4()
    keys = [str(first), str(first if same_key else uuid4())]
    worker = """import asyncio,sys
from uuid import UUID
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.services.provider_request_budget import PostgresAccountPermit,ProviderBudgetError
async def main():
 e=create_async_engine(sys.argv[1],connect_args={'server_settings':{'search_path':sys.argv[2]}})
 try:
  p=PostgresAccountPermit(async_sessionmaker(e,expire_on_commit=False),'3'*64,'fixture-provider-token')
  try:print(str(await p.reserve(UUID(sys.argv[3]),'daily','4'*64)).lower())
  except ProviderBudgetError as x:print(str(x))
 finally:await e.dispose()
asyncio.run(main())
"""
    processes = [
        await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            worker,
            url,
            schema,
            key,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        for key in keys
    ]
    try:
        outputs = await asyncio.wait_for(
            asyncio.gather(*(p.communicate() for p in processes)), 15
        )
        assert all(p.returncode == 0 for p in processes), outputs
        values = sorted(out[0].decode().strip() for out in outputs)
        assert values == (
            ["false", "true"] if same_key else ["PROVIDER_BUDGET_EXHAUSTED", "true"]
        )
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 1
    finally:
        for process in processes:
            if process.returncode is None:
                process.kill()
                await process.wait()


async def test_legacy_http_sdk_and_archived_client_consume_the_same_counter(
    v2_db, tmp_path, monkeypatch
):
    import httpx
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool
    from app.core.config import settings
    from app.datasource.tushare_http import fetch_tushare_rows
    from app.datasource.tushare_client import TushareClient
    from app.datasource.industry_source_client import (
        ArchivedTushareClient,
        SourceFailure,
    )
    from app.services import provider_budget_bridge as bridge
    from app.services.industry_source_archive import PrivateSourceArchive
    from tests.industry_source_fixtures import KEY, IDENTITY

    await configured(v2_db, daily=2)
    async with v2_db() as db:
        schema = await db.scalar(text("SHOW search_path"))
    monkeypatch.setattr(
        bridge,
        "create_async_engine",
        lambda *a, **kw: create_async_engine(
            v2_db.kw["bind"].url,
            poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema}},
        ),
    )
    monkeypatch.setattr(settings, "tushare_account_ref", ACCOUNT)
    monkeypatch.setattr(settings, "tushare_token", TOKEN)
    real_client = httpx.Client
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"code": 0, "data": {"fields": ["ts_code"], "items": [["600001.SH"]]}},
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handle)),
    )
    assert await asyncio.to_thread(
        fetch_tushare_rows, "daily", {"trade_date": "20261117"}, "ts_code"
    )
    sdk = TushareClient()
    await sdk.initialize(TOKEN)
    assert len(await sdk.get_stock_basic()) == 1
    with PrivateSourceArchive(tmp_path / "archive", KEY) as archive:
        permit = PostgresAccountPermit(v2_db, ACCOUNT, TOKEN)
        client = ArchivedTushareClient(
            TOKEN,
            archive,
            permit,
            **IDENTITY,
            transport=httpx.MockTransport(
                lambda r: (_ for _ in ()).throw(AssertionError("quota exhausted"))
            ),
        )
        with pytest.raises(SourceFailure, match="budget_unavailable"):
            await client.fetch(uuid4(), "daily", {"trade_date": "20261117"})
    assert len(calls) == 2


async def test_rolling_minute_crosses_midnight_without_resetting_account_history(v2_db):
    from tests.test_industry_publication_transactions import Clock
    from app.services.chat_industry_ranking import MARKET_ZONE

    clock = Clock()
    clock.now = datetime.now(MARKET_ZONE).replace(
        hour=23, minute=59, second=50, microsecond=0
    )
    permit = await configured(v2_db, daily=2, minute=1, clock=clock)
    await permit.reserve(uuid4(), "daily", HASH)
    clock.now += timedelta(seconds=20)
    with pytest.raises(ProviderBudgetError, match="EXHAUSTED"):
        await permit.reserve(uuid4(), "daily", HASH)
    clock.now += timedelta(minutes=1)
    assert await permit.reserve(uuid4(), "daily", HASH)


async def test_expired_approval_cannot_authorize_a_new_request(v2_db):
    from tests.test_industry_publication_transactions import Clock

    clock = Clock()
    permit = await configured(v2_db, clock=clock)
    clock.now += timedelta(hours=2)
    with pytest.raises(ProviderBudgetError, match="NOT_APPROVED"):
        await permit.reserve(uuid4(), "daily", HASH)


async def test_legacy_async_cancellation_before_send_keeps_reservation_without_http(
    monkeypatch,
):
    import threading
    import httpx
    from app.datasource import tushare_http as transport
    from app.datasource.tushare_client import TushareClient

    started, release, settled = threading.Event(), threading.Event(), threading.Event()
    records = []

    def budget(operation, *args, **kwargs):
        records.append((operation, kwargs))
        if operation == "reserve":
            started.set()
            release.wait(timeout=5)
            return True
        settled.set()

    monkeypatch.setattr(transport, "legacy_budget", budget)
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("cancelled before send")),
    )
    client = TushareClient()
    await client.initialize(TOKEN)
    task = asyncio.create_task(client.get_stock_basic())
    await asyncio.wait_for(asyncio.to_thread(started.wait), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert await asyncio.wait_for(asyncio.to_thread(settled.wait), 3)
    assert [r[0] for r in records] == ["reserve", "outcome"]
    assert (
        records[-1][1]["status"] == "unknown"
        and records[-1][1]["category"] == "cancelled_before_send"
    )
