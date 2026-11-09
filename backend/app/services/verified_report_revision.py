"""Resolve report pages from the registered original, independently of search data."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import logging
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pypdf import PdfReader, __version__ as pypdf_version
from sqlalchemy import select

from app.core.request_deadline import remaining_seconds
from app.models.report_document import ReportDocument
from app.services.report_pdf_storage import report_pdf_roots
from app.services.report_period import canonical_report_type

log = logging.getLogger(__name__)
EXTRACTION_VERSION = f"pypdf-{pypdf_version}-layout-cell-v2"
_MAX_PDF_BYTES = 80 * 1024 * 1024
_MAX_PAGES = 16
_COVER_TYPES = {
    "annual": r"年度报告",
    "semi": r"半年度报告|半年报",
    "q1": r"第一季度报告|一季报",
    "q3": r"第三季度报告|三季报",
}


@dataclass(frozen=True)
class VerifiedReportRevision:
    report_id: int
    ts_code: str
    sha256: str
    source_url: str
    pages: tuple[tuple[int, str], ...]


def _page_numbers(locators: list[dict[str, Any]]) -> list[int]:
    pages = list(range(1, 7))
    for locator in locators[:12]:
        for key in ("page_start", "page_end"):
            page = locator.get(key)
            if type(page) is int and 1 <= page <= 2000:
                for adjacent in range(max(1, page - 2), page + 2):
                    if adjacent not in pages:
                        pages.append(adjacent)
    return sorted(pages[:_MAX_PAGES])


def report_page_locators(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only these locator fields may be stored in the Copilot evidence cache."""
    locators = []
    for chunk in chunks[:24]:
        if not isinstance(chunk, dict):
            continue
        locator = {
            key: value for key in ("page_start", "page_end")
            if type(value := chunk.get(key)) is int and 1 <= value <= 2000
        }
        chunk_id = chunk.get("chunk_id")
        if isinstance(chunk_id, (str, int)) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(chunk_id)):
            locator["chunk_id"] = chunk_id
        if locator:
            locators.append(locator)
    return locators


def _read_pdf_revision(
    path: str, expected_hash: str, report_id: int, ts_code: str, year: int,
    report_type: str, source_url: str, page_numbers: list[int],
) -> VerifiedReportRevision | None:
    path_obj = Path(path).resolve(strict=True)
    if path_obj.suffix.lower() != ".pdf" or not any(path_obj.is_relative_to(root) for root in report_pdf_roots()):
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_PDF_BYTES:
            return None
        content = source.read(_MAX_PDF_BYTES + 1)
    if (
        len(content) > _MAX_PDF_BYTES or not content.startswith(b"%PDF-")
        or not hmac.compare_digest(hashlib.sha256(content).hexdigest(), expected_hash)
    ):
        return None

    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted or not reader.pages:
        return None
    cover = reader.pages[0].extract_text(extraction_mode="layout") or ""
    normalized_cover = unicodedata.normalize("NFKC", cover)
    title = re.sub(r"\s+", "", normalized_cover)
    symbol = ts_code.split(".")[0]
    if not (
        re.search(rf"(?:证券|股票|公司)\s*代码\s*:?\s*{re.escape(symbol)}(?!\d)", normalized_cover)
        and re.search(rf"{year}年(?:{_COVER_TYPES[report_type]})", title)
    ):
        return None
    pages = tuple(
        (number, cover if number == 1 else reader.pages[number - 1].extract_text(extraction_mode="layout") or "")
        for number in page_numbers if number <= len(reader.pages)
    )
    return VerifiedReportRevision(report_id, ts_code, expected_hash, source_url, pages)


async def load_verified_report(
    db: Any, context: dict[str, Any], locators: list[dict[str, Any]],
) -> VerifiedReportRevision | None:
    """Load a pinned local report. Neither a cached path nor RAG content is authoritative."""
    from app.services.report_fact_publication import official_report_url

    if db is None or not context.get("report_id"):
        return None
    try:
        async with asyncio.timeout(remaining_seconds(6.0)):
            statement = (
                select(ReportDocument)
                .where(ReportDocument.id == context["report_id"])
                .execution_options(populate_existing=True)
            )
            result = await db.execute(statement)
            doc = result.scalars().first()
            if doc is None:
                return None
            report_type = canonical_report_type(doc.report_type)
            source_url = official_report_url(doc.pdf_url)
            if (
                doc.id != context["report_id"] or doc.ts_code != context.get("ts_code")
                or doc.report_year != context.get("report_year") or doc.period_end != context.get("period_end")
                or doc.disclosure_date != context.get("disclosure_date")
                or report_type != canonical_report_type(context.get("report_type"))
                or report_type not in _COVER_TYPES
                or not source_url or source_url != context.get("pdf_url")
                or urlsplit(source_url).scheme != "https"
                or not urlsplit(source_url).path.lower().endswith(".pdf")
                or not doc.local_path or not re.fullmatch(r"[0-9a-f]{64}", doc.file_sha256 or "")
            ):
                return None
            return await asyncio.to_thread(
                _read_pdf_revision, doc.local_path, doc.file_sha256, doc.id, doc.ts_code,
                doc.report_year, report_type, source_url, _page_numbers(locators),
            )
    except Exception as exc:
        log.info("Verified report unavailable report_id=%s error_class=%s", context.get("report_id"), type(exc).__name__)
        return None
