"""Read-only readiness of the report index used by the individual-stock chat."""
import re
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.report_context import resolve_report_selection
from app.models.company_v2_report_rag import ReportRagChunk, ReportRagDocument
from app.models.report_chunk import ReportChunk
from app.models.report_document import ReportDocument
from app.services.report_fact_publication import official_report_url
from app.services.research_availability import document_available_at


async def get_report_chat_status(db: AsyncSession, symbol: str, now: datetime) -> dict:
    report = await resolve_report_selection(db=db, market="CN", symbol=symbol, question="")
    if not report.ok:
        return {"status": "empty"}
    available_at = document_available_at(report.metadata(), report.disclosure_date, "CN")
    if available_at is None or available_at > now:
        return {"status": "empty"}

    scope = {"report_id": report.report_id, "period_end": report.period_end}
    fingerprint = await db.scalar(select(ReportDocument.file_sha256).where(
        ReportDocument.id == report.report_id, ReportDocument.local_path.is_not(None),
    ))
    pdf_url = official_report_url(report.pdf_url)
    if (
        not pdf_url or urlsplit(pdf_url).scheme != "https"
        or not urlsplit(pdf_url).path.lower().endswith(".pdf")
        or not re.fullmatch(r"[0-9a-f]{64}", fingerprint or "")
    ):
        return {"status": "missing_original", **scope}

    indexed = await db.scalar(select(ReportRagChunk.id).join(
        ReportRagDocument, ReportRagDocument.id == ReportRagChunk.rag_document_id,
    ).where(
        ReportRagDocument.report_id == report.report_id,
        ReportRagDocument.market == report.market,
        ReportRagDocument.symbol == report.symbol,
        ReportRagDocument.pdf_hash == fingerprint,
        ReportRagDocument.active_index == 1,
        ReportRagDocument.deleted_at.is_(None),
        ReportRagDocument.status.in_(("indexed", "partial")),
        ReportRagChunk.report_id == report.report_id,
        ReportRagChunk.page_start > 0,
    ).limit(1))
    if indexed is None:
        indexed = await db.scalar(select(ReportChunk.id).where(
            ReportChunk.report_id == report.report_id, ReportChunk.ts_code == report.ts_code,
            ReportChunk.page_start > 0,
        ).limit(1))
    return {"status": "ready" if indexed is not None else "not_indexed", **scope}
