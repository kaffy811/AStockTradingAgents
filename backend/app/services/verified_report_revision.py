"""Resolve report pages from the registered original, independently of search data."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from pypdf import PdfReader, __version__ as pypdf_version
from sqlalchemy import select

from app.core.request_deadline import remaining_seconds
from app.models.report_document import ReportDocument
from app.services.report_pdf_storage import archive_verified_pdf, read_verified_pdf
from app.services.report_period import canonical_report_type

log = logging.getLogger(__name__)
EXTRACTION_VERSION = f"pypdf-{pypdf_version}-layout-cell-v5"
_MAX_PAGES = 16
_COVER_TYPES = {
    "annual": r"年度报告",
    "semi": r"半年度报告|半年报",
    "q1": r"(?:第一|一)季度报告|一季报",
    "q3": r"(?:第三|三)季度报告|三季报",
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
    content = read_verified_pdf(path, expected_hash)
    if content is None:
        return None

    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted or not reader.pages:
        return None
    cover = reader.pages[0].extract_text(extraction_mode="layout") or ""
    normalized_cover = unicodedata.normalize("NFKC", cover)
    title = re.sub(r"\s+", "", normalized_cover)
    # Some issuers print the year in Chinese on an otherwise searchable cover.
    digits = str.maketrans("〇○零一二三四五六七八九", "000123456789")
    title = re.sub(r"[二〇○零一三四五六七八九]{4}(?=年)", lambda m: m[0].translate(digits), title)
    symbol = ts_code.split(".")[0]
    security_label = r"(?:证券|股票|公司|A\s*股)\s*代码\s*:?\s*"
    identity_page = normalized_cover
    # A title-only cover may precede the signed issuer front matter. Only
    # consult page 2 when the cover has no security label, and require that
    # page to repeat the exact report year/type. Later holdings cannot prove
    # issuer identity, and a conflicting cover must not be rescued.
    if not re.search(security_label + r"\d{6}(?!\d)", identity_page, re.I) and len(reader.pages) > 1:
        next_page = unicodedata.normalize("NFKC", reader.pages[1].extract_text(extraction_mode="layout") or "")
        if re.search(rf"{year}年(?:{_COVER_TYPES[report_type]})", re.sub(r"\s+", "", next_page)):
            identity_page = next_page
    if not (
        re.search(security_label + rf"{re.escape(symbol)}(?!\d)", identity_page, re.I)
        and re.search(rf"{year}年(?:{_COVER_TYPES[report_type]})", title)
    ):
        return None
    pages = tuple(
        (number, cover if number == 1 else reader.pages[number - 1].extract_text(extraction_mode="layout") or "")
        for number in page_numbers if number <= len(reader.pages)
    )
    archive_verified_pdf(path, report_id, expected_hash, content)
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
