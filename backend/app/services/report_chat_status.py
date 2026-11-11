"""Read-only readiness of the report index used by the individual-stock chat."""
import asyncio
import re
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.report_context import list_report_selections, resolve_report_selection
from app.models.company_v2_report_rag import ReportRagChunk, ReportRagDocument
from app.models.report_chunk import ReportChunk
from app.models.report_document import ReportDocument
from app.services.report_fact_publication import official_report_url
from app.services.report_pdf_storage import registered_report_pdf_readable
from app.services.research_availability import document_available_at


async def get_report_chat_status(
    db: AsyncSession, symbol: str, now: datetime, *, report_id: int | None = None, include_reports: bool = False,
) -> dict:
    options = {}
    if include_reports:
        reports = await list_report_selections(db, market="CN", symbol=symbol)
        options["reports"] = [
            {"report_id": item.report_id, "period_end": item.period_end, "title": item.title,
             "disclosure_date": item.disclosure_date, "report_type": item.report_type}
            for item in reports
            if (available := document_available_at(item.metadata(), item.disclosure_date, "CN")) is not None
            and available <= now
        ]
        if report_id is None:
            if not options["reports"]:
                return {"status": "empty", **options}
            report_id = options["reports"][0]["report_id"]

    report = await resolve_report_selection(db=db, market="CN", symbol=symbol, question="", report_id=report_id)
    if not report.ok:
        return {"status": "empty", **options}
    available_at = document_available_at(report.metadata(), report.disclosure_date, "CN")
    if available_at is None or available_at > now:
        return {"status": "empty", **options}

    scope = {"report_id": report.report_id, "period_end": report.period_end, **options}
    original = (await db.execute(select(ReportDocument.file_sha256, ReportDocument.local_path).where(
        ReportDocument.id == report.report_id, ReportDocument.local_path.is_not(None),
    ))).one_or_none()
    pdf_url = official_report_url(report.pdf_url)
    if (
        not pdf_url or urlsplit(pdf_url).scheme != "https"
        or not urlsplit(pdf_url).path.lower().endswith(".pdf")
        or not original or not re.fullmatch(r"[0-9a-f]{64}", original.file_sha256 or "")
        or not await asyncio.to_thread(registered_report_pdf_readable, original.local_path)
    ):
        return {"status": "missing_original", **scope}

    indexed = await db.scalar(select(ReportRagChunk.id).join(
        ReportRagDocument, ReportRagDocument.id == ReportRagChunk.rag_document_id,
    ).where(
        ReportRagDocument.report_id == report.report_id,
        ReportRagDocument.market == report.market,
        ReportRagDocument.symbol == report.symbol,
        ReportRagDocument.pdf_hash == original.file_sha256,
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
