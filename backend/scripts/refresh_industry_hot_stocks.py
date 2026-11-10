"""
行业热门股快照刷新脚本
======================
拉取全市场行情 → 按行业成分股过滤 → 计算 Hot Score → 写入 DB。

运行方式：
    uv run python scripts/refresh_industry_hot_stocks.py --market CN
    uv run python scripts/refresh_industry_hot_stocks.py --market CN --industry-code 801120
    uv run python scripts/refresh_industry_hot_stocks.py --market CN --dry-run
    uv run python scripts/refresh_industry_hot_stocks.py --market CN --top-n 5
    uv run python scripts/refresh_industry_hot_stocks.py --semiconductor-sina --top-n 10 --dry-run
    uv run python scripts/refresh_industry_hot_stocks.py --semiconductor-close --top-n 10 --dry-run

可重复运行（幂等）：同 market+industry_code+trade_date+score_version 先删再插。
单个行业失败不影响其他行业。
半导体使用单独的成分与行情来源。预览通过后去掉 --dry-run，写入已迁移的目标库。
"""

from __future__ import annotations

import argparse
import asyncio
import math
import re
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import akshare as ak
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import Base
from app.datasource.tushare_http import fetch_tushare_rows as _tushare_rows
from app.data.providers.sina_provider import SinaQuoteProvider
from app.models.industry import IndustryMaster, StockIndustryMap
from app.models.industry_hot_stock import IndustryHotStockSnapshot  # noqa: F401
from app.services.hot_score_calculator import DATA_SOURCE, SCORE_VERSION, SINA_BATCH_SOURCE, calculate_hot_scores
from app.services.security_entity_resolver import ts_code_for
from app.services.chat_industry_ranking import (
    CLASSIFICATION_SOURCE, EOD_MIN_COVERAGE, EOD_READY_TIME, EOD_SCORE_VERSION, EOD_SOURCE,
    MARKET_ZONE, MAX_AGE_DAYS, SEMICONDUCTOR_CODE, SEMICONDUCTOR_NAME,
    SINA_MAX_SPREAD, SINA_MIN_COVERAGE, constituent_version,
)

# ── 引擎 ──────────────────────────────────────────────────────────────────────

engine = create_async_engine(
    settings.database_url,
    poolclass=NullPool,
    connect_args={"statement_cache_size": 0},
    echo=False,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# ── 工具 ──────────────────────────────────────────────────────────────────────

def _norm_code(raw: str) -> str:
    """
    将 AkShare 返回的股票代码归一化为 6 位纯数字。

    sh600519 → 600519
    sz000001 → 000001
    bj920000 → 920000
    600519   → 600519（已是纯数字）
    """
    raw = str(raw).strip()
    for prefix in ("sh", "sz", "bj", "SH", "SZ", "BJ"):
        if raw.lower().startswith(prefix.lower()):
            return raw[2:]
    return raw


def _parse_observed_at(raw: object) -> datetime | None:
    """Require a provider date and time. The job clock cannot supply either."""
    value = str(raw or "").strip()
    if len(value) < 19 or value[10] not in "T ":
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=MARKET_ZONE)
    except ValueError:
        return None



def _load_spot(retries: int = 3) -> tuple[dict[str, dict], date]:
    """
    调用 ak.stock_zh_a_spot() 并返回：
        (symbol_map: {symbol_6: row_dict}, trade_date)

    返回列：代码 名称 最新价 涨跌额 涨跌幅 买入 卖出 昨收 今开 最高 最低 成交量 成交额 时间戳
    """
    import time as _time
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            print(f"  [行情] 拉取 ak.stock_zh_a_spot()... (attempt {attempt}/{retries})")
            df = ak.stock_zh_a_spot()
            break
        except Exception as e:
            last_exc = e
            if attempt < retries:
                print(f"  [行情] 失败: {e}，等待 3s 重试...")
                _time.sleep(3)
    else:
        raise RuntimeError(f"stock_zh_a_spot 失败（{retries} 次）: {last_exc}") from last_exc
    print(f"  [行情] 返回 {len(df)} 条，列: {list(df.columns)}")

    # 自动识别关键列（对应申万 spot 字段）
    cols = list(df.columns)
    code_col   = next((c for c in cols if "代码" in c), None)
    name_col   = next((c for c in cols if "名称" in c), None)
    amount_col = next((c for c in cols if "成交额" in c), None)
    pct_col    = next((c for c in cols if "涨跌幅" in c), None)
    ts_col     = next((c for c in cols if "时间" in c or "时间戳" in c), None)

    if not all([code_col, amount_col, pct_col]):
        raise RuntimeError(
            f"stock_zh_a_spot 缺少必要列: code={code_col} amount={amount_col} pct={pct_col}"
        )

    if ts_col is None:
        raise RuntimeError("行情数据缺少供应商观察时间")
    cutoff = datetime.now(timezone.utc)
    symbol_map: dict[str, dict] = {}
    for _, row in df.iterrows():
        observed_at = _parse_observed_at(row[ts_col])
        if observed_at is None or observed_at > cutoff:
            continue
        sym6 = _norm_code(str(row[code_col]))
        try:
            amount_v = float(row[amount_col]) if row[amount_col] is not None else None
            pct_v    = float(row[pct_col])    if row[pct_col]    is not None else None
        except (TypeError, ValueError):
            amount_v = None
            pct_v    = None

        symbol_map[sym6] = {
            "symbol":     sym6,
            "stock_name": str(row[name_col]) if name_col else None,
            "amount":     amount_v,
            "change_pct": pct_v,
            "observed_at": observed_at,
        }

    trade_dates = {row["observed_at"].astimezone(MARKET_ZONE).date() for row in symbol_map.values()}
    if len(trade_dates) != 1:
        raise RuntimeError("供应商行情日期缺失或混合，未写入快照")
    return symbol_map, trade_dates.pop()


async def _load_industry_map(
    db: AsyncSession,
    market: str,
    industry_code: str | None,
) -> dict[str, dict]:
    """
    从 stock_industry_map 读取行业→成分股映射。
    返回: {industry_code: {"industry_name": ..., "symbols": [...]}}
    """
    stmt = select(StockIndustryMap).where(
        StockIndustryMap.market == market, StockIndustryMap.source == CLASSIFICATION_SOURCE,
        StockIndustryMap.industry_code != SEMICONDUCTOR_CODE,
    )
    if industry_code:
        stmt = stmt.where(StockIndustryMap.industry_code == industry_code)

    rows = (await db.execute(stmt)).scalars().all()

    result: dict[str, dict] = {}
    for r in rows:
        if r.industry_code not in result:
            result[r.industry_code] = {"industry_name": r.industry_name, "industry_level": r.industry_level, "symbols": []}
        result[r.industry_code]["symbols"].append(r.symbol)

    return result


async def _upsert_snapshots(
    db: AsyncSession,
    market: str,
    industry_code: str,
    industry_name: str,
    trade_date: date,
    scored: list[dict],
    dry_run: bool,
    *, score_version: str = SCORE_VERSION,
) -> int:
    """
    先删除同 (market, industry_code, trade_date, score_version) 的旧记录，
    再批量插入新记录。返回插入数量。
    """
    if dry_run:
        return len(scored)

    # 删除旧快照
    del_stmt = delete(IndustryHotStockSnapshot).where(
        IndustryHotStockSnapshot.market        == market,
        IndustryHotStockSnapshot.industry_code == industry_code,
        IndustryHotStockSnapshot.trade_date    == trade_date,
        IndustryHotStockSnapshot.score_version == score_version,
    )
    await db.execute(del_stmt)

    # 批量插入
    for item in scored:
        db.add(IndustryHotStockSnapshot(
            id              = uuid.uuid4(),
            market          = market,
            industry_code   = industry_code,
            industry_name   = industry_name,
            trade_date      = trade_date,
            rank            = item["rank"],
            symbol          = item["symbol"],
            stock_name      = item.get("stock_name"),
            hot_score       = item["hot_score"],
            amount          = item.get("amount"),
            change_pct      = item.get("change_pct"),
            amount_norm     = item.get("amount_norm"),
            change_abs_norm = item.get("change_abs_norm"),
            score_version   = score_version,
            data_source     = item.get("data_source", DATA_SOURCE),
            score_factors   = item.get("score_factors"),
        ))

    return len(scored)


def _semiconductor_members(*, names: dict[str, str] | None = None) -> dict[str, str]:
    index_code = f"{SEMICONDUCTOR_CODE}.SI"
    rows = _tushare_rows("index_member_all", {"l2_code": index_code, "is_new": "Y"},
                         "l2_code,l2_name,ts_code,is_new,name")
    members = {}
    for row in rows:
        code = row.get("ts_code")
        if (
            row.get("l2_code") != index_code or row.get("l2_name") != SEMICONDUCTOR_NAME
            or row.get("is_new") != "Y" or not isinstance(code, str)
            or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|BJ)", code) or ts_code_for("CN", code[:6]) != code
            or code[:6] in members
        ):
            raise RuntimeError("Tushare 返回无法核对的申万半导体成分")
        members[code[:6]] = code
        if names is not None and isinstance(row.get("name"), str) and row["name"].strip():
            names[code] = row["name"].strip()[:128]
    if not 10 <= len(members) < 2000:
        raise RuntimeError("Tushare 成分列表为空、过少或达到单页上限")
    return members


def _semiconductor_scores(members: dict[str, str], top_n: int) -> tuple[date, list[dict]]:
    codes = sorted(
        code for code in members.values() if re.fullmatch(r"(?:6[0-9]{5}\.SH|[03][0-9]{5}\.SZ)", code)
    )
    provider = SinaQuoteProvider()
    quotes = {}
    for start in range(0, len(codes), 50):
        quotes.update(provider.get_mainland_quotes(codes[start:start + 50]))
    cutoff = datetime.now(timezone.utc)
    times = {
        code[:6]: observed_at for code, row in quotes.items()
        if (observed_at := _parse_observed_at(row["trade_time"])) is not None
        and cutoff - timedelta(days=MAX_AGE_DAYS) <= observed_at <= cutoff
        and all(isinstance(row[key], (int, float)) and math.isfinite(row[key]) and row[key] > 0
                for key in ("price", "prev_close", "amount"))
    }
    if not times:
        raise RuntimeError("新浪未返回可发布的行情观察时间")
    latest = max(times.values())
    trade_date = latest.astimezone(MARKET_ZONE).date()
    eligible = calculate_hot_scores([
        {**row, "stock_name": row["name"]} for code, row in quotes.items()
        if code[:6] in times and latest - SINA_MAX_SPREAD <= times[code[:6]]
        and times[code[:6]].astimezone(MARKET_ZONE).date() == trade_date
    ], data_source=SINA_BATCH_SOURCE)
    if len(eligible) < len(members) * SINA_MIN_COVERAGE:
        raise RuntimeError(f"新浪同日同窗口计分覆盖不足（{len(eligible)}/{len(members)}）")
    provenance = {
        "classification_source": CLASSIFICATION_SOURCE, "classification_level": 2,
        "classification_feed": "tushare_index_member_all",
        "constituent_version": constituent_version(set(members)),
        "constituent_count": len(members), "eligible_count": len(eligible),
        "observed_at": max(times[row["symbol"]] for row in eligible).isoformat(),
    }
    scored = eligible[:top_n]
    for item in scored:
        item["score_factors"].update(publication=provenance, quote_observed_at=times[item["symbol"]].isoformat())
    return trade_date, scored


def _semiconductor_close_scores(
    members: dict[str, str], names: dict[str, str], top_n: int, trade_date: date,
) -> list[dict]:
    date_key = trade_date.strftime("%Y%m%d")
    rows = _tushare_rows("daily", {"trade_date": date_key}, "ts_code,trade_date,close,pre_close,pct_chg,amount")
    fetched_at = datetime.now(timezone.utc)
    if not rows or len(rows) >= 6000:
        raise RuntimeError("Tushare 日线为空或达到接口单次上限")
    candidates = []
    seen = set()
    for row in rows:
        code = row.get("ts_code")
        if not isinstance(code, str) or members.get(code[:6]) != code:
            continue
        if row.get("trade_date") != date_key or code in seen:
            raise RuntimeError("Tushare 返回重复或跨交易日的成分行情")
        seen.add(code)
        close, previous, pct, amount = (row.get(field) for field in ("close", "pre_close", "pct_chg", "amount"))
        if (code not in names or any(type(value) not in {int, float} or not math.isfinite(value)
                                    for value in (close, previous, pct, amount))
                or min(close, previous, amount) <= 0 or not math.isfinite(amount * 1000)):
            continue
        candidates.append({"symbol": code[:6], "stock_name": names[code], "amount": amount * 1000, "change_pct": pct})
    eligible = calculate_hot_scores(sorted(candidates, key=lambda row: row["symbol"]), data_source=EOD_SOURCE)
    if not eligible or len(eligible) < len(members) * EOD_MIN_COVERAGE:
        raise RuntimeError(f"Tushare 同交易日日线计分覆盖不足（{len(eligible)}/{len(members)}）")
    provenance = {
        "ranking_kind": "close", "trade_date": trade_date.isoformat(), "observed_at": fetched_at.isoformat(),
        "classification_source": CLASSIFICATION_SOURCE, "classification_level": 2,
        "classification_feed": "tushare_index_member_all", "constituent_version": constituent_version(set(members.values())),
        "constituent_count": len(members), "eligible_count": len(eligible),
    }
    for row in eligible[:top_n]:
        row["score_factors"]["publication"] = provenance
        row["score_factors"]["ts_code"] = members[row["symbol"]]
    return eligible[:top_n]


async def _refresh_semiconductor(top_n: int, dry_run: bool, *, close: bool = False, trade_date: date | None = None) -> None:
    score_version, data_source = SCORE_VERSION, SINA_BATCH_SOURCE
    if close:
        market_now = datetime.now(MARKET_ZONE)
        trade_date = trade_date or market_now.date()
        if trade_date != market_now.date() or market_now.time() < EOD_READY_TIME:
            raise RuntimeError("仅在北京时间 16:00 后使用当日成分和当日日线生成收盘榜")
        names: dict[str, str] = {}
        members = await asyncio.to_thread(_semiconductor_members, names=names)
        scored = await asyncio.to_thread(_semiconductor_close_scores, members, names, top_n, trade_date)
        score_version, data_source = EOD_SCORE_VERSION, EOD_SOURCE
    else:
        members = await asyncio.to_thread(_semiconductor_members)
        trade_date, scored = await asyncio.to_thread(_semiconductor_scores, members, top_n)
    if not dry_run:
        async with SessionLocal.begin() as db:
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"CN:{SEMICONDUCTOR_CODE}:industry_snapshot"},
            )
            existing = await db.scalar(select(IndustryHotStockSnapshot).where(
                IndustryHotStockSnapshot.market == "CN",
                IndustryHotStockSnapshot.industry_code == SEMICONDUCTOR_CODE,
                IndustryHotStockSnapshot.score_version == score_version,
                IndustryHotStockSnapshot.rank == 1,
            ).order_by(IndustryHotStockSnapshot.trade_date.desc()).limit(1))
            if existing is not None:
                existing_provenance = (existing.score_factors or {}).get("publication")
                existing_time = _parse_observed_at(
                    existing_provenance.get("observed_at") if isinstance(existing_provenance, dict) else None
                )
                new_time = datetime.fromisoformat(scored[0]["score_factors"]["publication"]["observed_at"])
                if existing.trade_date > trade_date or (
                    existing.data_source == data_source and existing_time and existing_time >= new_time
                ):
                    print("已存在同一时点或更新的半导体快照，跳过本次写入")
                    return
            common = {
                "market": "CN", "industry_code": SEMICONDUCTOR_CODE, "industry_name": SEMICONDUCTOR_NAME,
                "industry_level": 2, "source": CLASSIFICATION_SOURCE,
            }
            master = insert(IndustryMaster).values(**common)
            await db.execute(master.on_conflict_do_update(
                constraint="uq_industry_master_mcs",
                set_={"industry_name": master.excluded.industry_name, "industry_level": master.excluded.industry_level},
            ))
            await db.execute(delete(StockIndustryMap).where(
                StockIndustryMap.market == "CN", StockIndustryMap.industry_code == SEMICONDUCTOR_CODE,
                StockIndustryMap.source == CLASSIFICATION_SOURCE,
            ))
            await db.execute(insert(StockIndustryMap), [
                {**common, "symbol": symbol, "is_primary": False} for symbol in members
            ])
            await _upsert_snapshots(db, "CN", SEMICONDUCTOR_CODE, SEMICONDUCTOR_NAME, trade_date, scored, False,
                                    score_version=score_version)
    coverage = scored[0]["score_factors"]["publication"]["eligible_count"]
    print(f"{'预览' if dry_run else '已提交'} 申万半导体{'收盘榜' if close else '盘中榜'} {trade_date}，"
          f"计分覆盖 {coverage}/{len(members)}，榜单 {len(scored)} 条")


# ── 主逻辑 ────────────────────────────────────────────────────────────────────

async def run(
    market:        str,
    industry_code: str | None,
    top_n:         int,
    dry_run:       bool,
) -> None:
    market = market.upper()
    print(f"\n行业热门股快照刷新")
    print(f"  market={market}  industry_code={industry_code or '全部'}  top_n={top_n}  dry_run={dry_run}")
    print("-" * 60)

    if not dry_run:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    # ── 拉取全市场行情 ────────────────────────────────────────────────────────
    spot_map, trade_date = await asyncio.to_thread(_load_spot)

    # ── 读取行业成分股映射 ────────────────────────────────────────────────────
    async with SessionLocal() as db:
        industry_map = await _load_industry_map(db, market, industry_code)

    if not industry_map:
        msg = f"DB 中无 market={market}"
        if industry_code:
            msg += f" industry_code={industry_code}"
        msg += " 的成分股数据，请先运行 import_industry_map.py"
        raise RuntimeError(msg)

    print(f"  [DB]  读取 {len(industry_map)} 个行业的成分股")

    # ── 逐行业计算 Hot Score ─────────────────────────────────────────────────
    stats = {
        "industry_count":    len(industry_map),
        "stocks_loaded":     len(spot_map),
        "snapshot_inserted": 0,
        "skipped_industries": [],
        "failed_industries":  [],
    }

    for ind_code, ind_info in industry_map.items():
            ind_name = ind_info["industry_name"]
            symbols  = ind_info["symbols"]

            # 将行业成分股与行情快照 join（对同一 symbol 去重，避免 UniqueViolation）
            seen_syms: set[str] = set()
            candidates = []
            for sym in symbols:
                if sym in spot_map and sym not in seen_syms:
                    seen_syms.add(sym)
                    candidates.append(spot_map[sym])

            if not candidates:
                stats["skipped_industries"].append(
                    f"{ind_name}({ind_code}): 0 只有行情数据"
                )
                continue

            # 计算
            try:
                eligible = calculate_hot_scores(candidates)
                scored = eligible[:top_n]
                if scored:
                    times = {row["symbol"]: row["observed_at"] for row in candidates}
                    members = set(symbols)
                    provenance = {
                        "classification_source": CLASSIFICATION_SOURCE,
                        "classification_level": ind_info["industry_level"],
                        "constituent_version": constituent_version(members),
                        "constituent_count": len(members),
                        "eligible_count": len(eligible),
                        "observed_at": max(times[item["symbol"]] for item in eligible).isoformat(),
                    }
                    for item in scored:
                        item["score_factors"]["publication"] = provenance
            except Exception as e:
                stats["failed_industries"].append(f"{ind_name}({ind_code}): {e}")
                continue

            if not scored:
                stats["skipped_industries"].append(
                    f"{ind_name}({ind_code}): 过滤后无有效股票"
                )
                continue

            if len(scored) < top_n:
                print(f"  [WARN] {ind_name}: 有效候选 {len(scored)} < top_n={top_n}")

            # dry-run 输出
            if dry_run:
                print(f"\n  [DRY-RUN] {ind_name}({ind_code}) Top{len(scored)}:")
                for item in scored:
                    print(
                        f"    rank={item['rank']}  {item['symbol']} {item.get('stock_name','')}  "
                        f"amount={item['amount']:.0f}  chg%={item['change_pct']:+.2f}  "
                        f"score={item['hot_score']:.4f}"
                    )
            else:
                # 每行业使用独立 session，防止跨行业 session 状态污染导致 UniqueViolation
                try:
                    async with SessionLocal.begin() as db:
                        n = await _upsert_snapshots(
                            db, market, ind_code, ind_name, trade_date, scored, dry_run
                        )
                    stats["snapshot_inserted"] += n
                except Exception as e:
                    stats["failed_industries"].append(f"{ind_name}({ind_code}): {e}")

    # ── 统计输出 ──────────────────────────────────────────────────────────────
    print(f"\n{'[DRY-RUN] ' if dry_run else ''}刷新完成：")
    print(f"  market           = {market}")
    print(f"  trade_date       = {trade_date}")
    print(f"  industry_count   = {stats['industry_count']}")
    print(f"  stocks_loaded    = {stats['stocks_loaded']}")
    print(f"  snapshot_inserted= {stats['snapshot_inserted']}")
    if stats["skipped_industries"]:
        print(f"  skipped ({len(stats['skipped_industries'])}):")
        for s in stats["skipped_industries"]:
            print(f"    - {s}")
    if stats["failed_industries"]:
        print(f"  failed ({len(stats['failed_industries'])}):")
        for f in stats["failed_industries"]:
            print(f"    - {f}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="行业热门股快照刷新脚本")
    parser.add_argument("--market",        default="CN",  help="市场代码，如 CN")
    parser.add_argument("--industry-code", default=None,  help="只刷新指定行业，如 801120")
    parser.add_argument("--top-n",         type=int, default=5, help="Top N，默认 5")
    parser.add_argument("--dry-run",       action="store_true",  help="只打印结果，不写 DB")
    semiconductor = parser.add_mutually_exclusive_group()
    semiconductor.add_argument("--semiconductor-sina", action="store_true", help="用新浪报价刷新半导体盘中榜")
    semiconductor.add_argument("--semiconductor-close", action="store_true", help="用 Tushare 日线刷新半导体收盘榜")
    parser.add_argument("--trade-date", type=date.fromisoformat, help="收盘榜交易日（北京时间当天）")
    args = parser.parse_args()

    if args.trade_date and not args.semiconductor_close:
        parser.error("--trade-date 仅适用于 --semiconductor-close")
    if args.semiconductor_sina or args.semiconductor_close:
        if args.market.upper() != "CN" or args.industry_code not in (None, SEMICONDUCTOR_CODE) or not 1 <= args.top_n <= 10:
            parser.error("半导体榜单仅支持 CN/801081 和 1–10 条榜单")
        asyncio.run(_refresh_semiconductor(args.top_n, args.dry_run, close=args.semiconductor_close,
                                          trade_date=args.trade_date))
        return
    if args.market.upper() == "CN" and args.industry_code == SEMICONDUCTOR_CODE:
        parser.error("刷新 CN/801081 请指定 --semiconductor-sina")

    asyncio.run(run(
        market        = args.market,
        industry_code = args.industry_code,
        top_n         = args.top_n,
        dry_run       = args.dry_run,
    ))


if __name__ == "__main__":
    main()
