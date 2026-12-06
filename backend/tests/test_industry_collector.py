# ruff: noqa: F811
# Imported pytest fixtures intentionally share test parameter names.
"""The real collector and real quota ledger, with synthetic HTTP / scope attestations."""

import asyncio
from datetime import datetime, timedelta
import json
from uuid import uuid4, UUID
import socket
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text, select

from app.core.config import settings
from app.datasource.industry_source_client import FIELDS
from app.models.industry_publication import (
    IndustryCollectionRun as Run,
)
from app.services.industry_collector import CollectorManifest, IndustryCollector
from app.services.industry_source_archive import PrivateSourceArchive
from app.services.industry_publication_quality import L1
from app.services.industry_publication_repository import PublicationStateError
from app.services.industry_run_lifecycle import linux_identity, inspect_run
from app.services.provider_request_budget import approve_policy, PostgresAccountPermit
from tests.industry_source_fixtures import KEY, IDENTITY, archived_bundle
from tests.test_industry_publication_transactions import v2_db, Clock  # noqa:F401
from tests.test_chat_review_r7 import isolated_pg  # noqa:F401

TOKEN = "collector-fixture-token"


async def setup(sessions, tmp_path, monkeypatch, mutate=None, max_seconds=900):
    archive = PrivateSourceArchive(tmp_path / "archive", KEY)
    clock = Clock()
    today = (
        datetime.now()
        .astimezone(__import__("zoneinfo").ZoneInfo("Asia/Shanghai"))
        .date()
    )
    clock.now = datetime.combine(
        today, datetime.min.time(), __import__("zoneinfo").ZoneInfo("Asia/Shanghai")
    ).replace(hour=16, minute=10)
    admission, ref, bundle, payloads = await archived_bundle(
        archive, mutate, day=today, sectors={c: (n, 2) for c, n in L1.items()}
    )
    daily = next(rows for (api, _), rows in payloads.items() if api == "daily")
    master_codes = [r["ts_code"] for r in daily]
    independent_raw = archive.write_raw(
        b"synthetic independently reviewed scope, NOT real market evidence"
    )
    scope = archive.write_signed(
        "bundle",
        {
            "kind": "independent_scope_v1",
            "trade_date": today.isoformat(),
            "profile_ref": admission.profile_ref,
            "reviewed_by": "fixture:reviewer",
            "security_codes": master_codes,
            "memberships": {
                c: [
                    r["ts_code"]
                    for (api, p), rows in payloads.items()
                    if api == "index_member_all" and dict(p).get("l1_code") == c + ".SI"
                    for r in rows
                ]
                for c in L1
            },
            "sources": [
                {
                    "url": "https://www.swsresearch.com/synthetic-test",
                    "payload_sha256": independent_raw,
                }
            ],
        },
    )
    manifest = CollectorManifest(
        account_ref=IDENTITY["account_ref"],
        release_id=IDENTITY["release_id"],
        image_sha256=IDENTITY["image_sha256"],
        trade_date=today,
        window_start=clock.now - timedelta(minutes=1),
        window_end=clock.now + timedelta(minutes=30),
        max_requests=80,
        max_seconds=max_seconds,
        profile=admission.profile,
        independent_scope_ref=scope,
    )
    calls = []

    async def handler(request):
        data = json.loads(request.content)
        calls.append((data["api_name"], data["params"]))
        rows = payloads[(data["api_name"], tuple(sorted(data["params"].items())))]
        fields = FIELDS[data["api_name"]]
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "fields": list(fields),
                    "items": [[r[k] for k in fields] for r in rows],
                },
            },
        )

    worker = {
        "host": socket.gethostname(),
        "boot_id": "fixture-boot",
        "namespace": 1,
        "pid": 123456,
        "start_ticks": 10,
    }
    collector = IndustryCollector(
        sessions,
        archive,
        manifest,
        TOKEN,
        _transport=httpx.MockTransport(handler),
        _clock=clock,
        _http_clock=lambda: clock.now,
        _worker=lambda: worker,
    )
    await approve_policy(
        sessions,
        account_ref=manifest.account_ref,
        token=TOKEN,
        daily_limit=500,
        minute_limit=500,
        valid_from=clock.now - timedelta(minutes=2),
        valid_until=manifest.window_end,
        approved_by="fixture:operator",
        manifest_hash=collector.manifest_hash,
    )
    monkeypatch.setattr(settings, "industry_collection_v2_enabled", True)
    return collector, archive, calls, clock, handler


async def test_all_nine_sectors_real_pipeline_seals_without_automatic_promote(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    try:
        key = uuid4()
        result = await collector.execute(key)
        assert result["status"] == "ready" and result["quality"]["verified_count"] == 9
        assert len(calls) == len(collector.manifest.plan()) == 31
        report = await inspect_run(collector.repo, UUID(result["run_id"]))
        assert sum(row["reserved"] for row in report["requests"]) == 31
        assert sum(row["completed"] for row in report["requests"]) == 31
        assert report["status_query_source_calls"] == 0 and len(calls) == 31
        import os

        proof_path = os.environ.get("INDUSTRY_COLLECTOR_SYNTHETIC_PROOF")
        if proof_path:
            Path(proof_path).write_text(
                json.dumps(
                    {
                        "synthetic_only": True,
                        "live_acceptance": False,
                        "result": result,
                        "manifest_hash": collector.manifest_hash,
                        "http_attempts": len(calls),
                        "planned_requests": len(collector.manifest.plan()),
                        "fixture_scope": "9 synthetic L1 / 1 synthetic L2 each / fake HTTP / private PostgreSQL",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
            )
        replay = await collector.execute(key)
        assert replay["replayed"] and len(calls) == 31
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 31
            assert (
                await db.scalar(text("SELECT count(*) FROM industry_publication_heads"))
                == 0
            )
    finally:
        archive.close()


async def test_switch_closed_stops_before_connection_or_source(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "industry_collection_v2_enabled", False)
    try:
        with pytest.raises(PublicationStateError, match="DISABLED"):
            await collector.execute(uuid4())
        assert calls == []
    finally:
        archive.close()


async def test_closed_market_records_one_calendar_request_only(
    v2_db, tmp_path, monkeypatch
):
    def mutate(payloads):
        next(rows for (api, _), rows in payloads.items() if api == "trade_cal")[0][
            "is_open"
        ] = 0

    collector, archive, calls, clock, _ = await setup(
        v2_db, tmp_path, monkeypatch, mutate
    )
    try:
        result = await collector.execute(uuid4())
        assert result["status"] == "market_closed" and len(calls) == 1
        async with v2_db() as db:
            assert (
                await db.scalar(text("SELECT count(*) FROM industry_publications")) == 0
            )
    finally:
        archive.close()


async def test_resume_reuses_confirmed_slots_and_stops_at_unknown_request(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, handler = await setup(
        v2_db, tmp_path, monkeypatch
    )

    async def fail_second(request):
        data = json.loads(request.content)
        if data["api_name"] == "index_classify":
            raise httpx.ReadTimeout("synthetic unknown request")
        return await handler(request)

    collector.transport = httpx.MockTransport(fail_second)
    try:
        with pytest.raises(Exception):
            await collector.execute(uuid4())
        async with v2_db() as db:
            old = await db.scalar(select(Run))
        assert len(calls) == 1
        clock.advance(11)
        collector.transport = httpx.MockTransport(handler)
        with pytest.raises(PublicationStateError, match="NEEDS_RECONCILIATION"):
            await collector.execute(uuid4(), resume_run=old.id)
        assert len(calls) == 1
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 2
    finally:
        archive.close()


async def test_confirmed_failure_resume_does_not_repeat_finished_slots(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, handler = await setup(
        v2_db, tmp_path, monkeypatch
    )
    limited = True

    async def first_rate_limit(request):
        nonlocal limited
        if json.loads(request.content)["api_name"] == "index_classify" and limited:
            limited = False
            return httpx.Response(429, json={"code": -1})
        return await handler(request)

    collector.transport = httpx.MockTransport(first_rate_limit)
    try:
        with pytest.raises(Exception):
            await collector.execute(uuid4())
        async with v2_db() as db:
            old = await db.scalar(select(Run))
        clock.advance(11)
        collector.transport = httpx.MockTransport(handler)
        result = await collector.execute(
            uuid4(), resume_run=old.id, retry_slot="class_l1"
        )
        assert (
            result["status"] == "ready"
            and sum(api == "trade_cal" for api, _ in calls) == 1
        )
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 32
    finally:
        archive.close()


async def test_timeout_records_terminal_failure_and_keeps_unknown_reservation(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(
        v2_db, tmp_path, monkeypatch, max_seconds=1
    )

    async def hanging(request):
        await asyncio.sleep(20)

    collector.transport = httpx.MockTransport(hanging)
    try:
        with pytest.raises(TimeoutError):
            await collector.execute(uuid4())
        async with v2_db() as db:
            run = await db.scalar(select(Run))
            assert run.status == "failed" and run.reason_code == "COLLECTION_TIMEOUT"
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 1
    finally:
        archive.close()


async def test_one_member_permission_failure_keeps_other_eight_verified_sectors(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, handler = await setup(
        v2_db, tmp_path, monkeypatch
    )

    async def permission(request):
        data = json.loads(request.content)
        if data["params"].get("l1_code") == "801780.SI":
            return httpx.Response(403, json={"code": -1})
        return await handler(request)

    collector.transport = httpx.MockTransport(permission)
    try:
        result = await collector.execute(uuid4())
        assert result["quality"]["verified_count"] == 8
        assert result["quality"]["source_failures"]["801780"] == "permission_denied"
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 30
    finally:
        archive.close()


async def test_lease_renew_cancel_and_death_confirmation_reject_old_writer(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    proc = tmp_path / "proc"
    (proc / "sys/kernel/random").mkdir(parents=True)
    (proc / "sys/kernel/random/boot_id").write_text("fixture-boot")
    (proc / "self/ns").mkdir(parents=True)
    (proc / "self/ns/pid").write_text("namespace")
    pid = 123456
    (proc / str(pid)).mkdir()
    process_stat = proc / str(pid) / "stat"
    process_stat.write_text(
        f"{pid} (synthetic worker) " + " ".join(["S"] + ["0"] * 18 + ["10"])
    )
    worker = linux_identity(pid, _proc=proc)
    try:
        first = await collector.repo.claim(
            uuid4(), collector.manifest.trade_date, collector.manifest_hash
        )
        await collector.lifecycle.attach(
            first,
            worker=worker,
            deadline=clock.now + timedelta(hours=1),
            manifest_hash=collector.manifest_hash,
        )
        clock.advance(5)
        await collector.lifecycle.renew(first)
        async with v2_db() as db:
            assert (
                await db.get(Run, first.run_id)
            ).lease_expires_at == clock.now + timedelta(minutes=15)
        clock.advance(16)
        with pytest.raises(PublicationStateError, match="STALE"):
            await collector.lifecycle.renew(first)
        with pytest.raises(PublicationStateError, match="STILL_ALIVE"):
            await collector.lifecycle.confirm_dead(
                first, archive, "fixture:operator", _proc=proc
            )
        process_stat.unlink()
        certificate = await collector.lifecycle.confirm_dead(
            first, archive, "fixture:operator", _proc=proc
        )
        assert (
            archive.read_signed("bundle", certificate)["fencing_token"]
            == first.fencing_token
        )
        second = await collector.repo.claim(
            uuid4(),
            collector.manifest.trade_date,
            collector.manifest_hash,
            recovered_run_id=first.run_id,
        )
        with pytest.raises(PublicationStateError, match="STALE"):
            await collector.lifecycle.checkpoint(first, "slot", "f" * 64, "collection")
        assert await collector.repo.cancel(second) == "cancelled"
    finally:
        archive.close()


async def test_cancelled_or_replaced_worker_cannot_reserve_another_request(
    v2_db, tmp_path, monkeypatch
):
    from app.services.provider_request_budget import ProviderBudgetError

    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    try:
        claim = await collector.repo.claim(
            uuid4(), collector.manifest.trade_date, collector.manifest_hash
        )
        await collector.lifecycle.attach(
            claim,
            worker={"fixture": True},
            deadline=clock.now + timedelta(minutes=20),
            manifest_hash=collector.manifest_hash,
        )
        assert await collector.repo.cancel(claim) == "cancelled"
        permit = PostgresAccountPermit(
            v2_db,
            collector.manifest.account_ref,
            TOKEN,
            run_id=claim.run_id,
            lease_run_id=claim.run_id,
            fencing_token=claim.fencing_token,
            max_run_requests=80,
            manifest_hash=collector.manifest_hash,
            _clock=clock,
        )
        with pytest.raises(ProviderBudgetError, match="LEASE_STALE"):
            await permit.reserve(uuid4(), "daily", "4" * 64)
        async with v2_db() as db:
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 0
    finally:
        archive.close()


async def test_hard_deadline_does_not_prevent_owner_recording_a_terminal_timeout(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    try:
        claim = await collector.repo.claim(
            uuid4(), collector.manifest.trade_date, collector.manifest_hash
        )
        await collector.lifecycle.attach(
            claim,
            worker={"fixture": True},
            deadline=clock.now + timedelta(seconds=1),
            manifest_hash=collector.manifest_hash,
        )
        clock.advance(1)
        await collector.lifecycle.finish(
            claim, "failed", "COLLECTION_TIMEOUT", "collection"
        )
        async with v2_db() as db:
            assert (await db.get(Run, claim.run_id)).status == "failed"
    finally:
        archive.close()


async def test_same_key_after_window_only_reads_existing_result(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    try:
        key = uuid4()
        await collector.execute(key)
        clock.advance(40)
        assert (await collector.execute(key))["replayed"] and len(calls) == 31
    finally:
        archive.close()


async def test_window_and_job_budget_stop_before_sources(v2_db, tmp_path, monkeypatch):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    try:
        clock.advance(40)
        with pytest.raises(PublicationStateError, match="WINDOW_CLOSED"):
            await collector.execute(uuid4())
        assert not calls
    finally:
        archive.close()


async def test_worker_and_budget_identity_survive_claim_commit_ack_loss(
    v2_db, tmp_path, monkeypatch
):
    collector, archive, calls, clock, _ = await setup(v2_db, tmp_path, monkeypatch)
    original = collector.repo.claim

    async def lost(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("synthetic acknowledgement lost after run commit")

    monkeypatch.setattr(collector.repo, "claim", lost)
    try:
        key = uuid4()
        with pytest.raises(RuntimeError):
            await collector.execute(key)
        async with v2_db() as db:
            row = await db.scalar(select(Run))
            assert row.requests["worker"] and row.requests["budget_root"] == str(row.id)
            assert row.requests["max_requests"] == collector.manifest.max_requests
            assert await db.scalar(text("SELECT count(*) FROM provider_requests")) == 0
        replay = await collector.execute(key)
        assert replay["replayed"] and not calls
    finally:
        archive.close()
