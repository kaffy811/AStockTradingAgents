"""Offline Linux/PG probe with synthetic users, prices and authentication only."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from app.models.user import User
from app.models.chat import ChatSession
from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
from app.services.industry_publication_repository import (
    IndustryPublicationRepository,
    PublicationStateError,
)
from app.services.industry_run_lifecycle import RunLifecycle, linux_identity
from app.services.industry_source_archive import PrivateSourceArchive
from app.services.industry_publication_quality import digest
from tests.industry_source_fixtures import KEY
from tests.test_chat_round2_turns import turn_app
from tests.test_industry_market_brief import fixture


async def process_death(directory: Path) -> dict:
    repo = IndustryPublicationRepository(AsyncSessionLocal, enabled=True)
    lifecycle = RunLifecycle(repo)
    child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(90)"])
    try:
        now = datetime.now(timezone.utc)
        worker = linux_identity(child.pid)
        claim = await repo.claim(
            uuid4(),
            now.astimezone(ZoneInfo("Asia/Shanghai")).date(),
            digest("linux-live-process-probe"),
            initial_metadata={
                "worker": worker,
                "manifest_hash": digest("linux-live-process-probe"),
                "deadline": (now + timedelta(seconds=2)).isoformat(),
                "budget_root": None,
                "max_requests": 1,
                "slots": {},
            },
        )
        await asyncio.sleep(2.2)
        with PrivateSourceArchive(directory / "archive", KEY) as archive:
            try:
                await lifecycle.confirm_dead(claim, archive, "synthetic:linux-probe")
            except PublicationStateError as exc:
                assert str(exc) == "INDUSTRY_PROCESS_STILL_ALIVE"
            else:
                raise AssertionError("live worker must be rejected")
            child.terminate()
            child.wait(timeout=5)
            certificate = await lifecycle.confirm_dead(
                claim, archive, "synthetic:linux-probe"
            )
            # Observe the real ten-minute guard before advancing only the test
            # repository clock. Kernel identity and process death are real.
            try:
                await repo.claim(
                    uuid4(),
                    now.astimezone(ZoneInfo("Asia/Shanghai")).date(),
                    digest("linux-live-process-probe"),
                    recovered_run_id=claim.run_id,
                )
            except PublicationStateError as exc:
                assert str(exc) == "INDUSTRY_RETRY_TOO_EARLY"
            else:
                raise AssertionError("recovery cooldown must be retained")
            database_clock = repo.clock

            async def after_cooldown(db):
                return await database_clock(db) + timedelta(minutes=11)

            repo.clock = after_cooldown
            recovered = await repo.claim(
                uuid4(),
                now.astimezone(ZoneInfo("Asia/Shanghai")).date(),
                digest("linux-live-process-probe"),
                recovered_run_id=claim.run_id,
            )
            try:
                await lifecycle.checkpoint(
                    claim, "should_not_write", "f" * 64, "collection"
                )
            except PublicationStateError as exc:
                assert "STALE_FENCING_TOKEN" in str(exc)
            else:
                raise AssertionError("old worker must not write")
            assert await repo.cancel(recovered) == "cancelled"
        return {
            "real_linux_proc": True,
            "live_worker_refused": True,
            "terminated_worker_confirmed": True,
            "stale_token_refused": True,
            "cooldown_refused_before_test_clock_advance": True,
            "cooldown_clock": "test_repository_clock_plus_11_minutes",
            "certificate_ref": certificate,
            "provider_calls": 0,
        }
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


async def seed(directory: Path) -> dict:
    owner, outsider, sid, turn = uuid4(), uuid4(), uuid4(), uuid4()
    batch, quotes = fixture()
    async with AsyncSessionLocal.begin() as db:
        db.add_all(
            [
                User(
                    id=owner,
                    username="linux-fixture-owner",
                    email="linux-owner@example.test",
                    hashed_password="synthetic",
                ),
                User(
                    id=outsider,
                    username="linux-fixture-other",
                    email="linux-other@example.test",
                    hashed_password="synthetic",
                ),
            ]
        )
        await db.flush()
        db.add(
            ChatSession(id=sid, user_id=owner, title="synthetic Linux rollback probe")
        )
        db.add(
            SharedDailyBatch(
                id=batch.id,
                state="published",
                trade_date=batch.trade_date,
                coverage=batch.coverage,
                input_hash=batch.input_hash,
                fetched_at=batch.fetched_at,
                published_at=batch.published_at,
            )
        )
        await db.flush()
        db.add_all(
            SharedDailyQuote(batch_id=batch.id, ts_code=c, values=v)
            for c, v in quotes.items()
        )
    route = f"/api/v1/chat/sessions/{sid}"
    async with turn_app(AsyncSessionLocal, owner) as api:
        response = await api.post(
            route + "/messages",
            json={"content": "今天哪些行业值得关注", "client_turn_id": str(turn)},
        )
        assert response.status_code == 200, response.text
        reply = response.json()
        message = reply["assistant_message_id"]
        evidence = (await api.get(route + f"/messages/{message}/evidence")).json()[
            "payload"
        ]
        assert evidence["version"] == 5
    state = {
        "owner": str(owner),
        "outsider": str(outsider),
        "session": str(sid),
        "turn": str(turn),
        "message": message,
        "answer_hash": digest(reply),
        "evidence_hash": digest(evidence),
    }
    (directory / "state.json").write_text(json.dumps(state))
    return {
        "synthetic_only": True,
        "seeded": True,
        "v5_evidence_hash": state["evidence_hash"],
        "provider_calls": 0,
    }


async def replay(directory: Path) -> dict:
    state = json.loads((directory / "state.json").read_text())
    route = "/api/v1/chat/sessions/" + state["session"]
    path = route + "/messages/" + state["message"] + "/evidence"
    async with (
        turn_app(AsyncSessionLocal, UUID(state["owner"])) as api,
        turn_app(AsyncSessionLocal, UUID(state["outsider"])) as other,
    ):
        reply = (
            await api.post(
                route + "/messages",
                json={
                    "content": "今天哪些行业值得关注",
                    "client_turn_id": state["turn"],
                },
            )
        ).json()
        evidence = (await api.get(path)).json()["payload"]
        assert digest(reply) == state["answer_hash"]
        assert digest(evidence) == state["evidence_hash"]
        assert (await other.get(path)).status_code == 404
    async with AsyncSessionLocal() as db:
        head = await db.scalar(text("SELECT version_num FROM alembic_version"))
        assert head == "j4e5f6g7h8i9"
    return {
        "synthetic_only": True,
        "schema": head,
        "same_answer": True,
        "same_v5_evidence": True,
        "cross_account_refused": True,
        "provider_calls": 0,
        "model_calls": 0,
        "authentication": "test_override",
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("process", "seed", "replay"))
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    args.directory.mkdir(mode=0o700, exist_ok=True)
    result = await {"process": process_death, "seed": seed, "replay": replay}[
        args.mode
    ](args.directory)
    print(json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
