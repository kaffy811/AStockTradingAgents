"""Sync general company notices through authenticated HTTPS endpoints."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import json
import logging
import re
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.datasource.cninfo_provider import _clean_cninfo_title, _exchange_column, resolve_pdf_url
from app.models.company_announcement import CompanyAnnouncement
from app.services.security_entity_resolver import ts_code_for

log = logging.getLogger(__name__)
CNINFO_ORIGIN = "https://www.cninfo.com.cn"
CNINFO_ZONE = ZoneInfo("Asia/Shanghai")
MAX_PAGES = 8
PAGE_SIZE = 30
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Announcement:
    ts_code: str
    announcement_id: str
    title: str
    disclosure_date: date
    source_url: str


def validate_security(ts_code: str) -> None:
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", ts_code) or ts_code_for("CN", ts_code[:6]) != ts_code:
        raise ValueError("需提供与交易所一致的完整 A 股代码")


def _verified_announcement(row: object, ts_code: str, org_id: str, start: date, end: date) -> Announcement | None:
    if not isinstance(row, dict) or row.get("secCode") != ts_code[:6] or row.get("orgId") != org_id:
        return None
    announcement_id = row.get("announcementId")
    title = row.get("announcementTitle")
    epoch_ms = row.get("announcementTime")
    if (not isinstance(announcement_id, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", announcement_id)
            or not isinstance(title, str) or type(epoch_ms) is not int or epoch_ms <= 0
            or not isinstance(row.get("adjunctUrl"), str) or not isinstance(row.get("adjunctType"), str)):
        return None
    title = _clean_cninfo_title(title)
    try:
        disclosed = datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).astimezone(CNINFO_ZONE).date()
        url = resolve_pdf_url(row)
    except (OverflowError, OSError, ValueError):
        return None
    # Bind the attachment's filename to the notice ID and disallow redirects via arbitrary URLs.
    path = rf"https://static\.cninfo\.com\.cn/finalpage/[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}/{announcement_id}\.pdf"
    if not 0 < len(title) <= 200 or not start <= disclosed <= end or not url or not re.fullmatch(path, url, re.I):
        return None
    return Announcement(ts_code, announcement_id, title, disclosed, url)


async def fetch_announcements(ts_code: str, start: date, end: date) -> list[Announcement]:
    validate_security(ts_code)
    if not start <= end <= datetime.now(CNINFO_ZONE).date() or (end - start).days > 31:
        raise ValueError("公告同步须指定不超过 32 个自然日且不晚于今天的窗口")
    symbol = ts_code[:6]
    directory = "bj_stock.json" if ts_code.endswith(".BJ") else "szse_stock.json"
    headers = {"Referer": f"{CNINFO_ORIGIN}/", "X-Requested-With": "XMLHttpRequest"}
    accepted: dict[str, Announcement] = {}
    rejected = 0
    async with httpx.AsyncClient(base_url=CNINFO_ORIGIN, headers=headers, timeout=15.0, follow_redirects=False) as client:
        directory_data = await _request_json(client, "GET", f"/new/data/{directory}")
        org_ids = {row["orgId"] for row in directory_data["stockList"] if isinstance(row, dict)
                   and row.get("code") == symbol and isinstance(row.get("orgId"), str)
                   and re.fullmatch(r"[A-Za-z0-9]{1,32}", row["orgId"])}
        if len(org_ids) != 1:
            raise RuntimeError("巨潮证券目录无法唯一确认机构标识")
        org_id = org_ids.pop()
        for page in range(1, MAX_PAGES + 1):
            payload = await _request_json(client, "POST", "/new/hisAnnouncement/query", data={
                "stock": f"{symbol},{org_id}", "tabName": "fulltext", "pageNum": str(page),
                "pageSize": str(PAGE_SIZE), "column": _exchange_column(symbol), "category": "",
                "seDate": f"{start}~{end}", "isHLtitle": "false",
            })
            rows, has_more = payload["announcements"], payload["hasMore"]
            if type(has_more) is not bool or (rows is not None and not isinstance(rows, list)):
                raise RuntimeError("巨潮公告列表格式无法验证")
            for row in rows or []:
                record = _verified_announcement(row, ts_code, org_id, start, end)
                if record is None:
                    rejected += 1
                    continue
                if accepted.setdefault(record.announcement_id, record) != record:
                    raise RuntimeError("巨潮列表存在相同公告标识但元数据不一致的记录")
            if not has_more:
                log.info("cninfo_sync ts_code=%s accepted=%d rejected=%d", ts_code, len(accepted), rejected)
                return list(accepted.values())
            await asyncio.sleep(1.5)
    raise RuntimeError("巨潮公告查询达到分页上限，请缩小同步窗口")


async def _request_json(client: httpx.AsyncClient, method: str, path: str, *, data: dict[str, str] | None = None) -> dict:
    content = bytearray()
    async with client.stream(method, path, data=data) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes(chunk_size=65536):
            if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                raise RuntimeError("巨潮响应超过同步允许的大小")
            content.extend(chunk)
    payload = json.loads(content)
    if not isinstance(payload, dict):
        raise RuntimeError("巨潮响应不是 JSON 对象")
    return payload


async def persist_announcements(db: AsyncSession, records: list[Announcement]) -> int:
    if not records:
        return 0
    statement = insert(CompanyAnnouncement).values([asdict(record) for record in records])
    result = await db.scalars(statement.on_conflict_do_nothing(
        index_elements=[CompanyAnnouncement.ts_code, CompanyAnnouncement.announcement_id],
    ).returning(CompanyAnnouncement.announcement_id))
    return len(result.all())
