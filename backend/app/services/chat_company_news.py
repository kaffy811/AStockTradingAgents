"""Publication gate for persisted, issuer-specific official disclosures."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
import logging
import re
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.official_company_event_service import _CNINFO_HOSTS, official_company_event_service
from app.services.research_availability import availability_timestamp

log = logging.getLogger(__name__)
WINDOW_DAYS = 7
MAX_RECORDS = 8


def markdown_label(value: str) -> str:
    """Display external text literally inside a Markdown list item."""
    return re.sub(r"([\\`*_[\]{}()|~:])", r"\\\1", escape(value, quote=False))


@dataclass(frozen=True)
class CompanyDisclosure:
    evidence_id: str
    source_id: str
    source_type: str
    source: str
    market: str
    ts_code: str
    matched_by: str
    title: str
    source_url: str
    published_at: str
    available_at: str
    time_precision: str
    announcement_id: str | None = None


def official_link(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 500 or re.search(r"[\s<>()[\]\\\x00-\x1f\x7f]", value):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.hostname in _CNINFO_HOSTS and url.port in {None, 443}
                and url.path not in {"", "/"} and url.username is None and url.password is None):
            return value
    except ValueError:
        pass
    return None


def _admit(row: object, ts_code: str, start: datetime, cutoff: datetime) -> tuple[CompanyDisclosure | None, str]:
    if not isinstance(row, dict):
        return None, "invalid_record"
    if (row.get("market") != "CN" or row.get("ts_code") != ts_code
            or row.get("symbol") != ts_code.partition(".")[0]):
        return None, "security_mismatch"
    if row.get("source") != "CNINFO" or not (link := official_link(row.get("source_url"))):
        return None, "source_not_approved"
    raw_published = row.get("published_at")
    recorded = row.get("recorded_at")
    if not isinstance(raw_published, str) or not isinstance(recorded, str):
        return None, "missing_time"
    # ReportDocument records a date, not an intraday release timestamp. A dated
    # disclosure becomes eligible only after that Beijing calendar day ends.
    is_date = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_published))
    recorded_at = _aware_time(recorded)
    published = availability_timestamp(raw_published, "CN") if is_date else _aware_time(raw_published)
    if published is None or recorded_at is None:
        return None, "invalid_time"
    available = max(published, recorded_at)
    if "revision_available_at" in row:
        revision = row["revision_available_at"]
        if not isinstance(revision, str) or (revision_at := _aware_time(revision)) is None:
            return None, "invalid_time"
        available = max(available, revision_at)
    if not start <= published <= available <= cutoff:
        return None, "outside_window"
    title = row.get("title")
    source_id = row.get("source_id")
    if not isinstance(title, str) or not title.strip() or len(title) > 200 or not isinstance(source_id, str) or not re.fullmatch(r"[1-9]\d{0,15}", source_id):
        return None, "invalid_record"
    title = " ".join(title.split())
    announcement_id = row.get("announcement_id")
    if announcement_id is not None and announcement_id != source_id:
        return None, "invalid_record"
    evidence_id = sha256(f"cninfo:{ts_code}:{source_id}:{link}".encode()).hexdigest()[:20]
    return CompanyDisclosure(
        evidence_id, source_id, "official_disclosure", "CNINFO", "CN", ts_code, "persisted_exact_ts_code",
        title, link, raw_published, available.isoformat(), "date" if is_date else "timestamp", announcement_id,
    ), ""


def _aware_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


async def company_news_publication(
    db: AsyncSession, *, ts_code: str, company_name: str, cutoff: datetime,
    window: timedelta = timedelta(days=WINDOW_DAYS),
) -> tuple[list[dict], str, str | None]:
    start = cutoff - window
    try:
        result = await official_company_event_service.list_persisted_events(
            db, market="CN", symbol=ts_code.partition(".")[0], company_name=company_name,
            verified_ts_code=ts_code, limit=20,
        )
    except Exception as exc:
        log.warning("company_news_lookup_failed error_class=%s", type(exc).__name__)
        return [], "unavailable", "COMPANY_NEWS_QUERY_FAILED"
    rows = result.get("events") or []
    rejected: dict[str, int] = {}
    accepted: dict[str, CompanyDisclosure] = {}
    for row in rows:
        record, reason = _admit(row, ts_code, start, cutoff)
        if record:
            accepted.setdefault(record.source_url, record)
        else:
            rejected[reason] = rejected.get(reason, 0) + 1
    published = sorted(
        accepted.values(), key=lambda item: availability_timestamp(item.published_at, "CN"), reverse=True,
    )[:MAX_RECORDS]
    log.info("company_news_publication candidates=%d published=%d excluded=%s", len(rows), len(published), rejected)
    if not published:
        return [], "unavailable", "NO_VERIFIED_COMPANY_NEWS"
    if rejected or result.get("fulfillment") != "fulfilled":
        return [asdict(item) for item in published], "partial", "COMPANY_NEWS_COVERAGE_PARTIAL"
    return [asdict(item) for item in published], "fulfilled", None
