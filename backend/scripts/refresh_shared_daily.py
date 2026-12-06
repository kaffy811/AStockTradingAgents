"""Collect one immutable Tushare daily batch after 16:00 Asia/Shanghai."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import insert, select, text
import httpx

from app.core.config import settings
from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
from app.services.chat_industry_ranking import EOD_READY_TIME, MARKET_ZONE
from app.services.security_entity_resolver import ts_code_for
from app.services.shared_daily import DAILY_UNITS, PILOT_INDUSTRIES, batch_hash, industry_manifest, normalize_daily
from scripts.refresh_industry_hot_stocks import SessionLocal, _tushare_rows, engine

MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(minutes=10)


def _members(rows: list[dict], code: str, level: int, name: str, date_key: str) -> dict[str, str]:
    if not 0 < len(rows) < 2000:
        raise ValueError("MEMBERSHIP_EMPTY_OR_TRUNCATED")
    members = {}
    for row in rows:
        ts_code = row.get("ts_code")
        entered, departed = row.get("in_date"), row.get("out_date")
        if (
            row.get(f"l{level}_code") != f"{code}.SI" or row.get(f"l{level}_name") != name
            or row.get("is_new") != "Y" or not isinstance(entered, str)
            or len(entered) != 8 or not entered.isdigit() or entered > date_key
            or (departed and (not isinstance(departed, str) or len(departed) != 8
                             or not departed.isdigit() or departed <= date_key))
            or not isinstance(ts_code, str) or len(ts_code) != 9 or not ts_code[:6].isdigit()
            or ts_code_for("CN", ts_code[:6]) != ts_code or ts_code in members
        ):
            raise ValueError("MEMBERSHIP_IDENTITY_OR_EFFECTIVE_DATE")
        stock_name = row.get("name")
        members[ts_code] = " ".join(stock_name.split())[:128] if isinstance(stock_name, str) else ""
    return members


def _summary(row: SharedDailyBatch) -> dict:
    industries = {
        code: {key: value for key, value in entry.items() if key not in {"constituents", "rankings"}}
        for code, entry in row.coverage.items()
    }
    for entry in industries.values():
        if count := entry.get("constituent_count"):
            entry["coverage_pct"] = round(100 * entry["eligible_count"] / count, 1)
    return {
        "date": row.trade_date.isoformat(), "state": row.state, "batch_id": str(row.id),
        "attempts": row.attempts, "requests": row.requests, "failure": row.failure,
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
        "input_hash": row.input_hash,
        "industries": industries,
    }


async def _collect(batch_id, trade_date: date) -> None:
    async def request(endpoint, params, fields):
        async with SessionLocal.begin() as db:
            batch = await db.get(SharedDailyBatch, batch_id)
            requests = dict(batch.requests)
            requests[endpoint] = requests.get(endpoint, 0) + 1
            batch.requests = requests
        return await asyncio.to_thread(_tushare_rows, endpoint, params, fields)

    date_key = trade_date.strftime("%Y%m%d")
    date_params = {"exchange": "SSE", "start_date": date_key, "end_date": date_key}
    calendar = await request("trade_cal", date_params, "exchange,cal_date,is_open")
    if (len(calendar) != 1 or calendar[0].get("exchange") != "SSE" or calendar[0].get("cal_date") != date_key
            or str(calendar[0].get("is_open")) not in {"0", "1"}):
        raise ValueError("CALENDAR_UNVERIFIED")
    if str(calendar[0]["is_open"]) == "0":
        async with SessionLocal.begin() as db:
            batch = await db.get(SharedDailyBatch, batch_id)
            batch.state = "market_closed"
        return

    memberships, failures = {}, {}
    for code, (level, name) in PILOT_INDUSTRIES.items():
        prefix = f"l{level}"
        try:
            rows = await request(
                "index_member_all", {f"{prefix}_code": f"{code}.SI", "is_new": "Y"},
                f"{prefix}_code,{prefix}_name,ts_code,name,in_date,out_date,is_new",
            )
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError, KeyError):
            failures[code] = "MEMBERSHIP_SOURCE_UNAVAILABLE"
            continue
        try:
            memberships[code] = _members(rows, code, level, name, date_key)
        except ValueError as exc:
            failures[code] = str(exc)
    rows = await request("daily", {"trade_date": date_key}, ",".join(("ts_code", "trade_date", *DAILY_UNITS)))
    fetched_at = datetime.now(timezone.utc)
    if fetched_at.astimezone(MARKET_ZONE).date() != trade_date:
        raise ValueError("COLLECTION_CROSSED_MARKET_DATE")
    quotes, invalid = normalize_daily(rows, trade_date)
    coverage = industry_manifest(memberships, quotes, invalid, failures)
    digest = batch_hash(trade_date, quotes, coverage)
    async with SessionLocal.begin() as db:
        await db.execute(insert(SharedDailyQuote), [
            {"batch_id": batch_id, "ts_code": code, "values": values} for code, values in quotes.items()
        ])
        batch = await db.get(SharedDailyBatch, batch_id)
        batch.state = "published"
        batch.fetched_at = fetched_at
        batch.published_at = datetime.now(timezone.utc)
        batch.input_hash = digest
        batch.coverage = coverage


async def run() -> dict:
    if not settings.tushare_token:
        raise RuntimeError("Tushare 凭据未配置")
    market_now = datetime.now(MARKET_ZONE)
    if market_now.time() < EOD_READY_TIME:
        raise RuntimeError("请在北京时间 16:00 后采集当日日线")
    trade_date = market_now.date()
    async with engine.connect() as lock:
        key = f"tushare:shared_daily:{trade_date.isoformat()}"
        locked = await lock.scalar(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), {"key": key})
        await lock.commit()
        if not locked:
            return {"date": trade_date.isoformat(), "state": "already_running"}
        # This script uses NullPool, so disconnect also releases the session lock.
        async with SessionLocal.begin() as db:
            batch = await db.scalar(select(SharedDailyBatch).where(SharedDailyBatch.trade_date == trade_date))
            if batch is None:
                batch = SharedDailyBatch(id=uuid4(), trade_date=trade_date, state="collecting", attempts=0)
                db.add(batch)
            if (batch.state in {"published", "market_closed"} or batch.attempts >= MAX_ATTEMPTS
                    or (batch.started_at and market_now - batch.started_at < RETRY_DELAY)):
                return _summary(batch)
            batch_id = batch.id
            batch.state, batch.failure = "collecting", None
            batch.started_at = market_now
            batch.attempts += 1
        try:
            await _collect(batch_id, trade_date)
        except Exception as exc:
            failure = str(exc)
            if not (isinstance(exc, ValueError) and failure.isascii() and failure.replace("_", "").isupper()
                    and len(failure) <= 64):
                failure = type(exc).__name__
            async with SessionLocal.begin() as db:
                batch = await db.get(SharedDailyBatch, batch_id)
                if batch.state == "collecting":
                    batch.state, batch.failure = "failed", failure
        async with SessionLocal() as db:
            return _summary(await db.get(SharedDailyBatch, batch_id))


async def status(days: int) -> list[dict]:
    async with SessionLocal() as db:
        rows = (await db.scalars(select(SharedDailyBatch).order_by(SharedDailyBatch.trade_date.desc()).limit(days))).all()
        return [_summary(row) for row in reversed(rows)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", type=int, metavar="DAYS", help="只读查看最近若干次按日采集记录")
    args = parser.parse_args()
    if args.status is not None and not 1 <= args.status <= 60:
        parser.error("--status 需要 1–60")
    result = asyncio.run(status(args.status) if args.status is not None else run())
    print(json.dumps(result, ensure_ascii=False))
    if isinstance(result, dict) and result["state"] in {"failed", "collecting"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
