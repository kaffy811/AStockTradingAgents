"""Build and read a single observed A-share daily batch for the pilot."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
from app.services.chat_industry_ranking import (
    CLASSIFICATION_SOURCE, EOD_MIN_COVERAGE, EOD_SOURCE, MARKET_ZONE, MAX_AGE_DAYS,
    RANK_LIMIT, SEMICONDUCTOR_CODE, SEMICONDUCTOR_NAME, constituent_version,
)
from app.services.hot_score_calculator import SCORE_VERSION, calculate_hot_scores
from app.services.security_entity_resolver import ts_code_for

PILOT_INDUSTRIES = {
    SEMICONDUCTOR_CODE: (2, SEMICONDUCTOR_NAME),
    "801010": (1, "农林牧渔"),
    "801030": (1, "基础化工"),
    "801040": (1, "钢铁"),
    "801050": (1, "有色金属"),
    "801080": (1, "电子"),
    "801120": (1, "食品饮料"),
    "801150": (1, "医药生物"),
    "801160": (1, "公用事业"),
    "801780": (1, "银行"),
}
DAILY_UNITS = {
    "open": "CNY", "high": "CNY", "low": "CNY", "close": "CNY", "pre_close": "CNY",
    "change": "CNY", "pct_chg": "%", "vol": "lot", "amount": "CNY_thousand",
}


def normalize_daily(rows: list[dict], trade_date: date) -> tuple[dict[str, dict], set[str]]:
    if not 0 < len(rows) < 6000:
        raise ValueError("DAILY_EMPTY_OR_TRUNCATED")
    quotes: dict[str, dict] = {}
    invalid: set[str] = set()
    date_key = trade_date.strftime("%Y%m%d")
    for row in rows:
        code = row.get("ts_code")
        if (not isinstance(code, str) or len(code) != 9 or not code[:6].isdigit()
                or ts_code_for("CN", code[:6]) != code
                or row.get("trade_date") != date_key or code in quotes or code in invalid):
            raise ValueError("DAILY_IDENTITY_DATE_OR_DUPLICATE")
        values = {field: row.get(field) for field in DAILY_UNITS}
        if (
            any(type(value) not in (float, int) or not math.isfinite(value) for value in values.values())
            or min(values[key] for key in ("open", "high", "low", "close", "pre_close", "amount", "vol")) <= 0
            or values["low"] > min(values["open"], values["close"])
            or values["high"] < max(values["open"], values["close"])
            or not math.isfinite(values["amount"] * 1000)
        ):
            invalid.add(code)
            continue
        quotes[code] = values
    if not quotes:
        raise ValueError("DAILY_NO_VALID_QUOTES")
    return quotes, invalid


def industry_manifest(memberships: dict[str, dict[str, str]], quotes: dict[str, dict],
                      invalid: set[str], failures: dict[str, str]) -> dict:
    coverage = {}
    for code, (level, name) in PILOT_INDUSTRIES.items():
        if code in failures:
            coverage[code] = {"status": failures[code]}
            continue
        members = memberships[code]
        reasons: Counter[str] = Counter()
        candidates = []
        for ts_code, stock_name in sorted(members.items()):
            if ts_code in invalid:
                reasons["invalid_daily"] += 1
            elif ts_code not in quotes:
                reasons["daily_row_missing"] += 1
            elif not stock_name:
                reasons["member_name_missing"] += 1
            else:
                quote = quotes[ts_code]
                candidates.append({
                    "symbol": ts_code, "stock_name": stock_name, "amount": quote["amount"] * 1000,
                    "change_pct": quote["pct_chg"],
                })
        eligible = calculate_hot_scores(candidates, data_source=EOD_SOURCE)
        if excluded := len(candidates) - len(eligible):
            reasons["scoring_excluded"] = excluded
        published = bool(members and eligible and len(eligible) >= len(members) * EOD_MIN_COVERAGE)
        coverage[code] = {
            "status": "published" if published else "INSUFFICIENT_COVERAGE",
            "industry_level": level, "industry_name": name,
            "constituent_version": constituent_version(set(members)),
            "constituents": sorted(members), "constituent_count": len(members),
            "eligible_count": len(eligible), "missing": dict(reasons),
            "coverage_pct": round(100 * len(eligible) / len(members), 1),
            "rankings": [{
                "rank": row["rank"], "ts_code": row["symbol"], "name": row["stock_name"],
                "score": row["hot_score"], "amount_cny": row["amount"], "change_pct": row["change_pct"],
                "amount_norm": row["amount_norm"], "change_abs_norm": row["change_abs_norm"],
            } for row in eligible[:RANK_LIMIT]] if published else [],
        }
    return coverage


def batch_hash(trade_date: date, quotes: dict, coverage: dict) -> str:
    payload = json.dumps([trade_date.isoformat(), quotes, coverage], sort_keys=True,
                         ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _visible(cutoff: datetime):
    return (
        SharedDailyBatch.state == "published",
        SharedDailyBatch.published_at <= cutoff,
        SharedDailyBatch.trade_date <= cutoff.astimezone(MARKET_ZONE).date(),
    )


async def read_shared_industry_coverage(db: AsyncSession, codes: set[str], cutoff: datetime) -> dict[str, dict]:
    """Return published batch coverage without treating its top-N as whole-industry totals."""
    codes = codes.intersection(PILOT_INDUSTRIES)
    if not codes:
        return {}
    batch = await db.scalar(select(SharedDailyBatch).where(*_visible(cutoff))
                            .order_by(SharedDailyBatch.trade_date.desc()).limit(1))
    if batch is None or not batch.input_hash or not batch.fetched_at or batch.fetched_at > cutoff:
        return {}
    stale = batch.trade_date < cutoff.astimezone(MARKET_ZONE).date() - timedelta(days=MAX_AGE_DAYS)
    summaries = {}
    for code in codes:
        entry = batch.coverage.get(code, {})
        if entry.get("status") != "published":
            continue
        eligible, total = entry.get("eligible_count"), entry.get("constituent_count")
        if type(eligible) is not int or type(total) is not int or total <= 0 or not total * EOD_MIN_COVERAGE <= eligible <= total:
            continue
        members = entry.get("constituents")
        if (not isinstance(members, list) or not all(isinstance(member, str) for member in members)
                or len(members) != total or len(set(members)) != total
                or entry.get("constituent_version") != constituent_version(set(members))
                or (entry.get("industry_level"), entry.get("industry_name")) != PILOT_INDUSTRIES[code]):
            continue
        summaries[code] = {
            "trade_date": batch.trade_date.isoformat(), "score_version": SCORE_VERSION,
            "data_quality": {"status": "stale" if stale else "success", "ranking_kind": "close",
                             "source": EOD_SOURCE, "batch_id": str(batch.id),
                             "constituent_version": entry["constituent_version"],
                             "coverage_pct": round(100 * eligible / total, 1),
                             "eligible_count": eligible, "constituent_count": total},
        }
    return summaries


async def read_shared_quote(db: AsyncSession, ts_code: str, cutoff: datetime) -> dict | None:
    result = await db.execute(select(
        SharedDailyBatch.id, SharedDailyBatch.trade_date, SharedDailyBatch.fetched_at,
        SharedDailyBatch.published_at, SharedDailyBatch.input_hash, SharedDailyQuote.values,
    ).outerjoin(SharedDailyQuote, and_(
        SharedDailyQuote.batch_id == SharedDailyBatch.id, SharedDailyQuote.ts_code == ts_code,
    )).where(*_visible(cutoff)).order_by(SharedDailyBatch.trade_date.desc()).limit(1))
    row = result.one_or_none()
    if row is None:
        return None
    batch_id, trade_date, fetched_at, published_at, digest, values = row
    return {
        "batch_id": str(batch_id), "trade_date": trade_date.isoformat(), "ts_code": ts_code,
        "fetched_at": fetched_at.isoformat(), "available_at": published_at.isoformat(),
        "input_hash": digest, "price_basis": "unadjusted",
        "values": values if trade_date >= cutoff.astimezone(MARKET_ZONE).date() - timedelta(days=MAX_AGE_DAYS) else None,
    }


async def read_shared_ranking(db: AsyncSession, label: str, cutoff: datetime):
    code = next((code for code, (_, name) in PILOT_INDUSTRIES.items() if label in {code, name}), None)
    if code is None:
        return None
    batch = await db.scalar(select(SharedDailyBatch).where(*_visible(cutoff))
                            .order_by(SharedDailyBatch.trade_date.desc()).limit(1))
    if batch is None:
        return None, [], "INDUSTRY_RANKING_SNAPSHOT_MISSING"
    if batch.trade_date < cutoff.astimezone(MARKET_ZONE).date() - timedelta(days=MAX_AGE_DAYS):
        return None, [], "INDUSTRY_RANKING_SNAPSHOT_STALE"
    industry = batch.coverage.get(code, {})
    if industry.get("status") != "published":
        return None, [], "INDUSTRY_RANKING_SHARED_COVERAGE_INSUFFICIENT"
    members = set(industry["constituents"])
    ranked = industry["rankings"]
    if (
        not 1 <= len(ranked) <= RANK_LIMIT or len(members) != industry["constituent_count"]
        or industry["constituent_version"] != constituent_version(members)
        or not len(members) * EOD_MIN_COVERAGE <= industry["eligible_count"] <= len(members)
        or industry["eligible_count"] < len(ranked)
        or (industry["industry_level"], industry["industry_name"]) != PILOT_INDUSTRIES[code]
    ):
        return None, [], "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"
    codes = [row["ts_code"] for row in ranked]
    if not set(codes) <= members or len(set(codes)) != len(codes):
        return None, [], "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"
    quotes = dict((await db.execute(select(SharedDailyQuote.ts_code, SharedDailyQuote.values).where(
        SharedDailyQuote.batch_id == batch.id, SharedDailyQuote.ts_code.in_(codes),
    ))).all())
    for position, row in enumerate(ranked, 1):
        quote = quotes.get(row["ts_code"])
        if (
            not quote or row["rank"] != position or row["amount_cny"] != quote["amount"] * 1000
            or row["change_pct"] != quote["pct_chg"]
            or not all(type(row[key]) in (int, float) and 0 <= row[key] <= 1
                       for key in ("score", "amount_norm", "change_abs_norm"))
            or not math.isclose(row["score"], 0.7 * row["amount_norm"] + 0.3 * row["change_abs_norm"], abs_tol=2e-6)
        ):
            return None, [], "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"
    if ranked != sorted(ranked, key=lambda row: (-row["score"], row["ts_code"])):
        return None, [], "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"
    fetched_at = batch.fetched_at.isoformat()
    trade_date = batch.trade_date.isoformat()
    batch_id = str(batch.id)
    records = [{
        **row, "evidence_id": f"{batch_id}:{code}:{row['ts_code']}", "symbol": row["ts_code"][:6],
        "source": EOD_SOURCE, "trade_date": trade_date, "observed_at": fetched_at,
    } for row in ranked]
    scope = {
        **{key: industry[key] for key in ("industry_level", "industry_name", "constituent_version",
                                         "constituent_count", "eligible_count")},
        "market": "CN", "industry_code": code, "source": EOD_SOURCE, "score_version": SCORE_VERSION,
        "classification_source": CLASSIFICATION_SOURCE, "classification_feed": "tushare_index_member_all",
        "observed_at": fetched_at, "fetched_at": fetched_at, "available_at": batch.published_at.isoformat(),
        "trade_date": trade_date, "analysis_as_of": cutoff.isoformat(), "ranking_kind": "close",
        "batch_id": batch_id, "input_hash": batch.input_hash, "price_basis": "unadjusted",
        "coverage_pct": round(100 * industry["eligible_count"] / industry["constituent_count"], 1),
    }
    return scope, records, None
