"""Available-data questions, supplemented by reviewed financial education."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company_announcement import CompanyAnnouncement
from app.models.company_v2_report_rag import ReportRagDocument
from app.models.report_document import ReportDocument
from app.models.stock_master import StockMaster
from app.models.watchlist_item import WatchlistItem
from app.services.chat_company_news import _admit
from app.services.report_chat_status import get_report_chat_status


def education_questions(*, english: bool = False) -> list[dict]:
    """These prompts use the existing reviewed, zero-model concept answers.

    They do not imply that market data, filings or an industry batch is ready.
    """
    catalog = (
        ('pe', 'PE是什么？', 'What is PE?'),
        ('pb', 'PB是什么？', 'What is PB?'),
        ('roe', 'ROE是什么？', 'What is ROE?'),
        ('eps', '每股收益是什么？', 'What is EPS?'),
        ('pe_limits', 'PE低就值得买吗？', 'Explain PE.'),
        ('pb_limits', 'PB低就一定低估吗？', 'Explain PB.'),
        ('roe_limits', 'ROE越高越好吗？', 'Explain ROE.'),
        ('pe_pb', 'PE和PB有什么区别？', 'Explain EPS.'),
    )
    return [
        {'id': f'education:{key}', 'kind': 'education', 'symbol': None,
         'prompt': en if english else zh,
         'basis': 'Financial basics · no live data needed' if english else '基础知识 · 无需实时数据',
         'as_of': None}
        for key, zh, en in catalog
    ]


async def recent_disclosure_questions(db: AsyncSession, *, now: datetime, english: bool = False) -> list[dict]:
    start = now - timedelta(days=7)
    rows = (await db.execute(select(CompanyAnnouncement, StockMaster.name).join(
        StockMaster, (StockMaster.market == "CN") &
        (StockMaster.symbol == func.substr(CompanyAnnouncement.ts_code, 1, 6)),
    ).where(
        CompanyAnnouncement.disclosure_date >= start.date(),
        CompanyAnnouncement.disclosure_date <= now.date(),
    ).order_by(CompanyAnnouncement.disclosure_date.desc(), CompanyAnnouncement.created_at.desc()).limit(32))).all()
    items = []
    for row, name in rows:
        record, _ = _admit({
            "market": "CN", "ts_code": row.ts_code, "symbol": row.ts_code[:6], "source": "CNINFO",
            "source_id": row.announcement_id, "announcement_id": row.announcement_id,
            "title": row.title, "source_url": row.source_url,
            "published_at": row.disclosure_date.isoformat(),
            "recorded_at": row.created_at.replace(tzinfo=timezone.utc).isoformat()
            if row.created_at.tzinfo is None else row.created_at.isoformat(),
        }, row.ts_code, start, now)
        if not record:
            continue
        symbol = row.ts_code[:6]
        items.append({
            "id": f"announcement:{symbol}:{row.announcement_id}", "kind": "announcement", "symbol": symbol,
            "prompt": f"What has {symbol} disclosed recently? Include {row.title}." if english
            else f"{name}（{symbol}）最近有哪些公告？重点看《{row.title}》。",
            "basis": row.title, "as_of": row.disclosure_date.isoformat(), "source_url": record.source_url,
        })
    return items


async def get_chat_suggestions(db: AsyncSession, user_id: UUID, *, english: bool = False, offset: int = 0) -> dict:
    now = datetime.now(timezone.utc)
    items = await recent_disclosure_questions(db, now=now, english=english)
    from app.core.report_qa_access import report_qa_enabled
    if report_qa_enabled():
        indexed = select(ReportRagDocument.report_id).where(
            ReportRagDocument.active_index == 1, ReportRagDocument.deleted_at.is_(None),
            ReportRagDocument.status.in_(("indexed", "partial")),
        )
        reports = (await db.scalars(select(ReportDocument).where(
            or_(ReportDocument.id.in_(indexed), ReportDocument.chunk_count > 0),
        ).order_by(ReportDocument.period_end.desc(), ReportDocument.id.desc()).limit(6))).all()
        for report in reports:
            symbol = (report.ts_code or "").partition(".")[0]
            if not re.fullmatch(r"[0-9]{6}", symbol):
                continue
            status = await get_report_chat_status(db, symbol, now, report_id=report.id)
            if status["status"] != "ready":
                continue
            items.append({
                "id": f"report:{report.id}", "kind": "report", "symbol": symbol,
                "prompt": f"What revenue is reported in {symbol}'s {report.title}?" if english
                else f"{symbol} 的《{report.title}》营业收入是多少？",
                "basis": report.title, "as_of": report.disclosure_date,
            })
    watchlist = (await db.scalars(select(WatchlistItem).where(
        WatchlistItem.user_id == user_id, WatchlistItem.market == "CN",
    ).order_by(WatchlistItem.sort_order, WatchlistItem.created_at.desc()).limit(8))).all()
    for stock in watchlist:
        if not re.fullmatch(r"[0-9]{6}", stock.symbol):
            continue
        items.append({
            "id": f"watchlist:{stock.symbol}", "kind": "watchlist", "symbol": stock.symbol,
            "prompt": f"Show the latest quote for {stock.symbol}." if english
            else f"查看{stock.name or stock.symbol}（{stock.symbol}）的最新行情。",
            "basis": "Your watchlist" if english else "来自你的自选股", "as_of": None,
        })
    # Keep each batch varied while retaining source order within each type.
    groups = [[item for item in items if item["kind"] == kind] for kind in ("announcement", "report", "watchlist")]
    ordered = []
    for index in range(max(map(len, groups), default=0)):
        for group in groups:
            if index < len(group):
                ordered.append(group[index])
    # A sparse watchlist or a closed report service must not collapse the
    # welcome screen to one chip. Educational prompts have their own basis;
    # never fill it with an unavailable industry ranking or report generator.
    ordered.extend(education_questions(english=english))
    size = min(4, len(ordered))
    selected = [ordered[(offset + index) % len(ordered)] for index in range(size)] if ordered else []
    return {"items": selected, "next_offset": (offset + size) % len(ordered) if ordered else 0,
            "generated_at": now.isoformat()}
