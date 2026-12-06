"""CompanyV2 PDF text parser.

Extracts page-level text for internal verification. API callers should receive
only summaries/excerpts, not full PDF text.
"""
from __future__ import annotations

from pathlib import Path
import asyncio
import json
from uuid import uuid4
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.report_document import ReportDocument

LOW_COVERAGE_CODE = "TEXT_EXTRACTION_LOW_COVERAGE"


def parse_pdf_text(path: str | Path, *, report_id: str | int = "") -> dict[str, Any]:
    pdf_path = Path(path)
    warnings: list[str] = []
    pages: list[dict[str, Any]] = []
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
        for index, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            pages.append({"page": index, "text": text})
    except Exception:
        try:
            from pdfminer.high_level import extract_pages
            from pdfminer.layout import LTTextContainer
            pages = [{"page": number, "text": "\n".join(item.get_text() for item in layout if isinstance(item, LTTextContainer))}
                     for number, layout in enumerate(extract_pages(str(pdf_path)), 1)]
        except Exception as exc:
            return {
                "report_id": str(report_id),
                "page_count": 0,
                "text_pages": [],
                "parse_status": "failed",
                "warnings": [str(exc)[:200]],
            }

    chars = sum(len(page.get("text") or "") for page in pages)
    page_count = len(pages)
    status = "parsed"
    if page_count and chars / max(page_count, 1) < 80:
        status = "partial"
        warnings.append(LOW_COVERAGE_CODE)
    if not chars:
        status = "ocr_required"
        warnings.append("PDF_OCR_REQUIRED")
    return {
        "report_id": str(report_id),
        "page_count": page_count,
        "text_pages": pages,
        "parse_status": status,
        "warnings": warnings,
    }


def safe_parse_summary(parsed: dict[str, Any], *, excerpt_chars: int = 500) -> dict[str, Any]:
    excerpts = []
    for page in parsed.get("text_pages") or []:
        text = (page.get("text") or "").strip()
        if text:
            excerpts.append({"page": page.get("page"), "excerpt": text[:excerpt_chars]})
        if len(excerpts) >= 3:
            break
    return {
        "report_id": parsed.get("report_id"),
        "page_count": parsed.get("page_count", 0),
        "parse_status": parsed.get("parse_status"),
        "warnings": parsed.get("warnings") or [],
        "chars": sum(len(page.get("text") or "") for page in parsed.get("text_pages") or []),
        "excerpts": excerpts,
    }


class CompanyV2PdfTextParser:
    async def parse_report(self, report_id: int, db: AsyncSession) -> dict[str, Any]:
        result = await db.execute(select(ReportDocument).where(ReportDocument.id == report_id))
        doc: ReportDocument | None = result.scalars().first()
        if not doc:
            return {"ok": False, "status": "parse_failed", "report_id": report_id, "error_code": "REPORT_NOT_FOUND"}
        if not doc.local_path or not Path(doc.local_path).exists():
            doc.parse_status = "parse_failed"
            doc.parse_error = "PDF file not downloaded"
            await db.commit()
            return {"ok": False, "status": "parse_failed", "report_id": report_id, "error_code": "PDF_NOT_DOWNLOADED"}

        parsed = await asyncio.to_thread(parse_pdf_text, doc.local_path, report_id=report_id)
        summary = safe_parse_summary(parsed)
        doc.parse_status = "parsed" if parsed["parse_status"] == "parsed" else parsed["parse_status"]
        doc.parsed = parsed["parse_status"] in {"parsed", "partial"}
        joined_text = "\n".join(page.get("text") or "" for page in parsed.get("text_pages") or [])
        sidecar = Path(doc.local_path).with_suffix(".pages.json")
        pending = sidecar.with_name(f"{sidecar.name}.{uuid4().hex}.tmp")
        try:
            pending.write_text(
                json.dumps(
                    {
                        "report_id": str(report_id),
                        "page_count": parsed.get("page_count", 0),
                        "text_pages": parsed.get("text_pages") or [],
                        "parse_status": parsed.get("parse_status"),
                        "warnings": parsed.get("warnings") or [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            pending.replace(sidecar)
        except OSError:
            doc.parsed = False
            doc.parse_status = "failed"
            doc.parse_error = "PDF_SIDECAR_WRITE_FAILED"
            await db.commit()
            return {"ok": False, "status": "failed", "error_code": "PDF_SIDECAR_WRITE_FAILED"}
        finally:
            pending.unlink(missing_ok=True)
        doc.text_excerpt = joined_text[:8000]
        doc.parse_error = None if doc.parsed else ";".join(parsed.get("warnings") or [])
        await db.commit()
        return {"ok": doc.parsed, "status": doc.parse_status, **summary}


company_v2_pdf_text_parser = CompanyV2PdfTextParser()
