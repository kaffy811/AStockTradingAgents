"""Fail-closed projection of dated A-share industry ranking snapshots."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from hashlib import sha256
import math
import re
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.industry import IndustryMaster, StockIndustryMap
from app.models.industry_hot_stock import IndustryHotStockSnapshot
from app.services.hot_score_calculator import DATA_SOURCE, SCORE_VERSION, SINA_BATCH_SOURCE
from app.services.security_entity_resolver import ts_code_for

CLASSIFICATION_SOURCE = "sw_2021_swsresearch"
SEMICONDUCTOR_CODE = "801081"
SEMICONDUCTOR_NAME = "半导体"
SINA_MIN_COVERAGE = 0.90
SINA_MAX_SPREAD = timedelta(minutes=15)
EOD_MIN_COVERAGE = 0.90
EOD_SOURCE = "tushare_daily"
EOD_SCORE_VERSION = "v1-eod"  # Separate storage key, same scoring formula.
EOD_READY_TIME = time(16)
MARKET_ZONE = ZoneInfo("Asia/Shanghai")
MAX_AGE_DAYS = 4
RANK_LIMIT = 10


def constituent_version(symbols: set[str]) -> str:
    return sha256("\n".join(sorted(symbols)).encode()).hexdigest()


def _validated_snapshot(rows: list[IndustryHotStockSnapshot], industry: IndustryMaster, members: set[str],
                        cutoff: datetime) -> tuple[dict, list[dict]] | None:
    latest = rows[0]
    provenance = (latest.score_factors or {}).get("publication")
    if not isinstance(provenance, dict):
        return None
    try:
        observed_at = datetime.fromisoformat(provenance["observed_at"])
    except (KeyError, TypeError, ValueError):
        return None
    eligible = provenance.get("eligible_count")
    data_source = latest.data_source
    is_close = latest.score_version == EOD_SCORE_VERSION
    membership = {ts_code_for("CN", symbol) for symbol in members} if is_close else members
    if (
        not observed_at.tzinfo or not cutoff - timedelta(days=MAX_AGE_DAYS) <= observed_at <= cutoff
        or (not is_close and observed_at.astimezone(MARKET_ZONE).date() != latest.trade_date)
        or provenance.get("classification_source") != CLASSIFICATION_SOURCE
        or provenance.get("classification_level") != industry.industry_level
        or provenance.get("constituent_version") != constituent_version(membership)
        or provenance.get("constituent_count") != len(members)
        or type(eligible) is not int or not len(rows) <= eligible <= len(members)
        or len({row.symbol for row in rows}) != len(rows)
        or data_source not in ({EOD_SOURCE} if is_close else {DATA_SOURCE, SINA_BATCH_SOURCE})
    ):
        return None
    if (is_close or data_source == SINA_BATCH_SOURCE) and (
        industry.industry_code != SEMICONDUCTOR_CODE
        or industry.industry_name != SEMICONDUCTOR_NAME
        or industry.industry_level != 2
        or provenance.get("classification_feed") != "tushare_index_member_all"
        or eligible < len(members) * (EOD_MIN_COVERAGE if is_close else SINA_MIN_COVERAGE)
    ):
        return None
    if is_close and (
        provenance.get("ranking_kind") != "close"
        or provenance.get("trade_date") != latest.trade_date.isoformat()
        or observed_at < datetime.combine(latest.trade_date, EOD_READY_TIME, MARKET_ZONE)
    ):
        return None

    records: list[dict] = []
    for position, row in enumerate(rows, 1):
        amount_norm, change_norm, score = row.amount_norm, row.change_abs_norm, row.hot_score
        if (
            row.rank != position or row.symbol not in members or not re.fullmatch(r"[0-9]{6}", row.symbol)
            or row.industry_name != industry.industry_name or row.data_source != data_source
            or (row.score_factors or {}).get("publication") != provenance
            or not row.created_at or not row.created_at.tzinfo or not observed_at <= row.created_at <= cutoff
            or not row.updated_at or not row.updated_at.tzinfo or not row.created_at <= row.updated_at <= cutoff
            or any(type(value) not in {int, float} or not 0 <= value <= 1 for value in (amount_norm, change_norm, score))
            or not math.isclose(score, 0.7 * amount_norm + 0.3 * change_norm, abs_tol=0.000002)
            or (records and score > records[-1]["score"])
        ):
            return None
        record = {
            "evidence_id": str(row.id), "rank": position, "symbol": row.symbol,
            "name": " ".join(str(row.stock_name or row.symbol).split())[:128],
            "score": score, "source": data_source, "trade_date": row.trade_date.isoformat(),
            "observed_at": observed_at.isoformat(),
        }
        if data_source == SINA_BATCH_SOURCE:
            try:
                quote_time = datetime.fromisoformat(row.score_factors["quote_observed_at"])
            except (KeyError, TypeError, ValueError):
                return None
            if (
                not quote_time.tzinfo or not observed_at - SINA_MAX_SPREAD <= quote_time <= observed_at
                or quote_time.astimezone(MARKET_ZONE).date() != row.trade_date
            ):
                return None
            record["observed_at"] = quote_time.isoformat()
        if is_close:
            code = row.score_factors.get("ts_code")
            if (code != ts_code_for("CN", row.symbol) or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code)
                    or row.amount is None or not math.isfinite(row.amount) or row.amount <= 0
                    or row.change_pct is None or not math.isfinite(row.change_pct)):
                return None
            record.update(ts_code=code, amount_cny=row.amount, change_pct=row.change_pct,
                          amount_norm=amount_norm, change_abs_norm=change_norm)
        records.append(record)
    return {
        "market": "CN", "industry_code": industry.industry_code, "industry_name": industry.industry_name,
        "industry_level": industry.industry_level, "classification_source": CLASSIFICATION_SOURCE,
        "constituent_version": provenance["constituent_version"], "constituent_count": len(members),
        "eligible_count": eligible, "trade_date": latest.trade_date.isoformat(), "observed_at": observed_at.isoformat(),
        "analysis_as_of": cutoff.isoformat(), "score_version": SCORE_VERSION, "source": data_source,
        "ranking_kind": "close" if is_close else "intraday",
        "coverage_pct": round(100 * eligible / len(members), 1),
        **({"fetched_at": observed_at.isoformat()} if is_close else {}),
        **({"classification_feed": provenance["classification_feed"]}
           if is_close or data_source == SINA_BATCH_SOURCE else {}),
    }, records


async def industry_ranking_publication(
    db: AsyncSession, label: str, cutoff: datetime, *, ranking_kind: str = "intraday",
) -> tuple[dict | None, list[dict], str | None]:
    if ranking_kind == "close" and settings.tushare_shared_daily_enabled:
        from app.services.shared_daily import read_shared_ranking

        shared = await read_shared_ranking(db, label, cutoff)
        if shared is not None:
            return shared
    classification = select(IndustryMaster).where(
        IndustryMaster.market == "CN", IndustryMaster.source == CLASSIFICATION_SOURCE,
        (IndustryMaster.industry_name == label) | (IndustryMaster.industry_code == label),
    ).limit(2)
    matches = (await db.scalars(classification)).all()
    if not matches:
        return None, [], "INDUSTRY_RANKING_NOT_COVERED"
    if len(matches) != 1:
        return None, [], "INDUSTRY_RANKING_CLASSIFICATION_AMBIGUOUS"
    industry = matches[0]

    snapshot = IndustryHotStockSnapshot
    conditions = (
        snapshot.market == "CN", snapshot.industry_code == industry.industry_code,
        snapshot.score_version == (EOD_SCORE_VERSION if ranking_kind == "close" else SCORE_VERSION),
    )
    latest = select(func.max(snapshot.trade_date)).where(*conditions).scalar_subquery()
    rows = (await db.scalars(select(snapshot).where(
        *conditions, snapshot.trade_date == latest, snapshot.rank <= RANK_LIMIT,
    ).order_by(snapshot.rank).limit(RANK_LIMIT + 1))).all()
    if not rows:
        return None, [], "INDUSTRY_RANKING_SNAPSHOT_MISSING"
    trade_date = rows[0].trade_date
    as_of_date = cutoff.astimezone(MARKET_ZONE).date()
    if trade_date > as_of_date:
        return None, [], "INDUSTRY_RANKING_SNAPSHOT_FUTURE"
    if trade_date < as_of_date - timedelta(days=MAX_AGE_DAYS):
        return None, [], "INDUSTRY_RANKING_SNAPSHOT_STALE"

    members = set((await db.scalars(select(StockIndustryMap.symbol).where(
        StockIndustryMap.market == "CN", StockIndustryMap.source == CLASSIFICATION_SOURCE,
        StockIndustryMap.industry_code == industry.industry_code,
        StockIndustryMap.industry_level == industry.industry_level,
        StockIndustryMap.industry_name == industry.industry_name,
    ))).all())
    checked = _validated_snapshot(list(rows), industry, members, cutoff) if len(rows) <= RANK_LIMIT else None
    if checked is None:
        return None, [], "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"
    scope, records = checked
    return scope, records, None
