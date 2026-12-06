"""CompanyV2 CNINFO PDF download service.

Strict wrapper around report PDF storage:
- accepts only HTTPS CNINFO PDF URLs
- blocks localhost/internal/file URLs
- stores local path internally but never returns it to API callers
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.report_document import ReportDocument
from app.services.report_pdf_storage import registered_pdf_page_count, store_report_pdf

log = logging.getLogger(__name__)
ALLOWED_PDF_HOSTS = {"static.cninfo.com.cn", "www.cninfo.com.cn"}
DEFAULT_MAX_BYTES = 80 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 30.0
DOWNLOAD_DIR = Path(os.environ.get("COMPANY_V2_REPORT_PDF_DIR", "/tmp/company_v2_report_pdfs"))


def validate_cninfo_pdf_url(url: str) -> tuple[bool, str]:
    from app.services.report_fact_publication import official_report_url

    if not url:
        return False, "empty URL"
    try:
        parsed = urlparse(url)
    except ValueError:
        return False, "malformed URL"
    if parsed.scheme != "https":
        return False, "only https is allowed"
    if parsed.username is not None or parsed.password is not None:
        return False, "URL credentials are not allowed"
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_PDF_HOSTS:
        return False, f"host {host!r} not allowed"
    if official_report_url(url) is None:
        return False, "unverified report URL"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            return False, "internal IP blocked"
    except ValueError:
        pass
    if host in {"localhost"} or host.endswith(".localhost"):
        return False, "localhost blocked"
    if not (parsed.path or "").upper().endswith(".PDF"):
        return False, "URL must point to a PDF"
    return True, "ok"


def _safe_download_response(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in {"local_path", "path"}}


class CompanyV2ReportPdfService:
    def __init__(self, download_dir: Path | None = None) -> None:
        self.download_dir = download_dir or DOWNLOAD_DIR
        self.download_dir.mkdir(parents=True, exist_ok=True)

    async def download_report(
        self,
        report_id: int,
        db: AsyncSession,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        statement = (
            select(ReportDocument).where(ReportDocument.id == report_id)
            .with_for_update(key_share=True).execution_options(populate_existing=True)
        )
        result = await db.execute(statement)
        doc: ReportDocument | None = result.scalars().first()
        if not doc:
            return {"ok": False, "status": "download_failed", "report_id": report_id, "error_code": "REPORT_NOT_FOUND"}

        valid, reason = validate_cninfo_pdf_url(doc.pdf_url or "")
        if not valid:
            doc.download_status = "download_failed"
            doc.download_error = reason
            await self._commit(db, report_id)
            return {"ok": False, "status": "download_failed", "report_id": report_id, "error_code": "INVALID_PDF_URL", "reason": reason}

        if doc.download_status in {"downloaded", "parsed", "verified"}:
            page_count = await asyncio.to_thread(
                registered_pdf_page_count, doc.local_path, doc.file_sha256, max_bytes, self.download_dir,
            )
        else:
            page_count = None
        if page_count:
            return _safe_download_response({
                "ok": True,
                "status": doc.download_status,
                "report_id": report_id,
                "file_hash": doc.file_sha256,
                "file_size": doc.file_size,
                "page_count": page_count,
            })

        if shutil.disk_usage(self.download_dir).free < max_bytes + 512 * 1024 * 1024:
            return {"ok": False, "status": "download_failed", "report_id": report_id,
                    "error_code": "PDF_STORAGE_LOW"}

        try:
            async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
                response = await client.get(doc.pdf_url, headers={"User-Agent": "TradingAgentsResearch/1.0"})
                response.raise_for_status()
            content = response.content
            if len(content) > max_bytes:
                raise ValueError(f"PDF exceeds {max_bytes} bytes")
            file_path, file_hash, page_count = await asyncio.to_thread(
                store_report_pdf, self.download_dir, f"company_v2_report_{report_id}", content, doc.file_sha256,
            )
        except Exception as exc:
            reason = str(exc)[:300] if isinstance(exc, ValueError) else f"PDF download or recovery failed ({type(exc).__name__})"
            log.warning("Company V2 PDF download failed report_id=%d: %s", report_id, reason)
            doc.download_status = "download_failed"
            doc.download_error = reason
            await self._commit(db, report_id)
            return {"ok": False, "status": "download_failed", "report_id": report_id, "error_code": "PDF_DOWNLOAD_FAILED", "reason": reason}

        doc.local_path = str(file_path)
        doc.file_sha256 = file_hash
        doc.file_size = len(content)
        doc.download_status = "downloaded"
        doc.parse_status = doc.parse_status or "parse_pending"
        doc.download_error = None
        if not await self._commit(db, report_id):
            return {"ok": False, "status": "download_failed", "report_id": report_id, "error_code": "PDF_REGISTRATION_FAILED"}
        return {
            "ok": True, "status": "downloaded", "report_id": report_id, "file_hash": file_hash,
            "file_size": len(content), "page_count": page_count,
        }

    @staticmethod
    async def _commit(db: AsyncSession, report_id: int) -> bool:
        try:
            await db.commit()
        except Exception:
            await db.rollback()
            log.warning("Company V2 PDF registration failed report_id=%d", report_id)
            return False
        return True


company_v2_report_pdf_service = CompanyV2ReportPdfService()
