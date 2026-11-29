"""Bounded asynchronous Tushare transport with private authenticated receipts.

No retries, model access, configurable URL, proxy inheritance or redirects.
A committed account-scoped permit is mandatory before each HTTP attempt.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import re
from typing import Any, Callable, Protocol
from uuid import UUID

import httpx

from app.services.industry_source_archive import (
    ArchiveError, MAX_BYTES, PrivateSourceArchive, decode_json,
)
from app.services.industry_publication_quality import digest

log = logging.getLogger(__name__)
URL = "https://api.tushare.pro"
FIELDS = {
    "trade_cal": ("exchange", "cal_date", "is_open", "pretrade_date"),
    "index_classify": ("index_code", "industry_name", "parent_code", "level"),
    "index_member_all": ("l1_code", "l1_name", "l2_code", "l2_name", "l3_code", "l3_name",
                         "ts_code", "name", "in_date", "out_date", "is_new"),
    "stock_basic": ("ts_code", "symbol", "name", "exchange", "list_status", "list_date", "delist_date"),
    "daily": ("ts_code", "trade_date", "open", "high", "low", "close", "pre_close",
              "change", "pct_chg", "vol", "amount"),
    "suspend_d": ("ts_code", "trade_date", "suspend_timing", "suspend_type"),
}
LIMITS = {"trade_cal": 400, "index_classify": 1000, "index_member_all": 2000,
          "stock_basic": 6000, "daily": 6000, "suspend_d": 5000}


class SourceFailure(ValueError):
    def __init__(self, category: str, receipt_ref: str | None = None) -> None:
        super().__init__(category)
        self.category = category
        self.receipt_ref = receipt_ref


class RequestPermit(Protocol):
    account_ref: str

    async def outcome(self, request_id: UUID, status: str, category: str, receipt_ref: str | None = None) -> None: ...

    async def reserve(self, request_id: UUID, endpoint: str, params_hash: str) -> bool:
        """Return True only for a NEW committed account-wide reservation.

        Replays must return False, not authorize another HTTP execution. A lost
        response consumes the attempt; recovery is the ledger owner's decision.
        """
        ...


def validate_request(api: str, params: dict[str, str]) -> None:
    if api not in FIELDS or not isinstance(params, dict) or any(
            type(k) is not str or type(v) is not str for k, v in params.items()):
        raise SourceFailure("request_invalid")
    date_value = r"[0-9]{8}"
    if api == "trade_cal":
        ok = (set(params) == {"exchange", "start_date", "end_date"} and params["exchange"] == "SSE"
              and all(re.fullmatch(date_value, params[k]) for k in ("start_date", "end_date")))
        if ok:
            try:
                start = datetime.strptime(params["start_date"], "%Y%m%d")
                end = datetime.strptime(params["end_date"], "%Y%m%d")
                ok = 0 <= (end - start).days <= 366
            except ValueError:
                ok = False
    elif api == "index_classify":
        ok = set(params) == {"level", "src"} and params["level"] in ("L1", "L2") and params["src"] == "SW2021"
    elif api == "index_member_all":
        keys = set(params) - {"is_new"}
        key = next(iter(keys)) if len(keys) == 1 else ""
        ok = (key in ("l1_code", "l2_code") and params.get("is_new") == "Y"
              and re.fullmatch(r"[0-9]{6}\.SI", params[key]) is not None)
    elif api == "stock_basic":
        ok = (set(params) in ({"list_status"}, {"exchange", "list_status"})
              and params["list_status"] in ("L", "P")
              and params.get("exchange", "SSE") in ("SSE", "SZSE", "BSE"))
    else:
        keys = {"trade_date", "suspend_type"} if api == "suspend_d" else {"trade_date"}
        ok = set(params) == keys and re.fullmatch(date_value, params.get("trade_date", "")) is not None
        if api == "suspend_d":
            ok = ok and params.get("suspend_type") == "S"
        if ok:
            try:
                datetime.strptime(params["trade_date"], "%Y%m%d")
            except ValueError:
                ok = False
    if not ok:
        raise SourceFailure("request_invalid")


def parse_response(api: str, status: int | None, raw: bytes) -> tuple[list[dict[str, Any]], int | None, str | None]:
    if status == 401:
        return [], None, "credential_invalid"
    if status == 403:
        return [], None, "permission_denied"
    if status == 429:
        return [], None, "rate_limited"
    if status != 200:
        return [], None, "provider_error"
    try:
        payload = decode_json(raw)
        if not isinstance(payload, dict) or type(payload.get("code")) is not int:
            raise ValueError("schema")
        code = payload["code"]
        if code != 0:
            # No verified provider-specific error-code map yet. Never infer a
            # permission error from free text or every RuntimeError.
            return [], code, "provider_error"
        data = payload["data"]
        fields, items = data["fields"], data["items"]
        if set(data) - {'fields', 'items', 'has_more'}:
            raise ValueError('unknown data envelope')
        if 'has_more' in data:
            if type(data['has_more']) is not bool:
                raise ValueError('invalid has_more')
            if data['has_more']:
                return [], code, 'truncation_suspected'
        if (not isinstance(fields, list) or any(type(f) is not str for f in fields)
                or len(set(fields)) != len(fields) or set(fields) != set(FIELDS[api])
                or not isinstance(items, list)
                or any(not isinstance(row, list) or len(row) != len(fields) for row in items)):
            raise ValueError("schema")
        if len(items) >= LIMITS[api]:
            return [], code, "truncation_suspected"
        rows = [dict(zip(fields, row, strict=True)) for row in items]
        return rows, code, "empty_result" if not rows else None
    except (ArchiveError, ValueError, KeyError, TypeError, RecursionError):
        return [], None, "response_schema_invalid"


class ArchivedTushareClient:
    def __init__(self, token: str, archive: PrivateSourceArchive, permit: RequestPermit | None, *,
                 release_id: str, image_sha256: str, manifest_sha256: str, account_ref: str,
                 transport: httpx.AsyncBaseTransport | None = None,
                 _clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        if (not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", release_id)
                or any(not re.fullmatch(r"[a-f0-9]{64}", v) for v in (image_sha256, manifest_sha256, account_ref))):
            raise SourceFailure("release_identity_invalid")
        if permit is not None and getattr(permit, 'account_ref', None) != account_ref:
            raise SourceFailure('request_budget_scope_invalid')
        self._token, self.archive, self.permit = token, archive, permit
        self.identity = {"release_id": release_id, "image_sha256": image_sha256,
                         "manifest_sha256": manifest_sha256, "account_ref": account_ref}
        self.transport, self.clock = transport, _clock

    async def fetch(self, request_id: UUID, api: str, params: dict[str, str]) -> str:
        params = dict(params)
        validate_request(api, params)
        if not self._token:
            raise SourceFailure("credential_invalid")
        if self.permit is None:
            raise SourceFailure("request_budget_required")
        request_hash = digest({"endpoint": api, "params": params, "fields": FIELDS[api]})
        try:
            reserved = await self.permit.reserve(request_id, api, request_hash)
        except Exception:
            log.warning("industry_source_budget_unavailable request_id=%s", request_id)
            raise SourceFailure("request_budget_unavailable") from None
        if reserved is not True:
            raise SourceFailure("request_not_reserved")
        start = self.clock()
        if start.utcoffset() is None:
            raise SourceFailure("clock_invalid")
        raw, status, category, provider_code = b"", None, None, None
        response_complete = False
        buffer = bytearray()
        rows: list[dict[str, Any]] = []
        try:
            async with asyncio.timeout(15):
                async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False,
                                             transport=self.transport, headers={"Accept-Encoding": "identity"}) as client:
                    async with client.stream("POST", URL, json={"api_name": api, "token": self._token,
                                              "params": params, "fields": ",".join(FIELDS[api])}) as response:
                        status = response.status_code
                        if response.headers.get("content-encoding", "identity").lower() not in ("", "identity"):
                            category = "unsupported_content_encoding"
                        else:
                            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                                if len(buffer) + len(chunk) > MAX_BYTES:
                                    category = "response_size_exceeded"
                                    break
                                buffer.extend(chunk)
                            else:
                                response_complete = True
                        raw = bytes(buffer)
            if category is None:
                rows, provider_code, category = parse_response(api, status, raw)
        except asyncio.CancelledError:
            try:
                async with asyncio.timeout(2):
                    await self.permit.outcome(request_id, 'unknown', 'cancelled')
            except Exception:
                log.warning('industry_source_cancel_settlement_unconfirmed request_id=%s', request_id)
            raise
        except (TimeoutError, httpx.TimeoutException):
            category = "transport_timeout"
        except httpx.HTTPError:
            category = "transport_error"
        # Cancellation propagates; the committed reservation remains consumed.
        raw = bytes(buffer)
        completed = self.clock()
        if completed.utcoffset() is None or completed < start:
            raise SourceFailure("clock_invalid")
        raw_ref = await asyncio.to_thread(self.archive.write_raw, raw)
        receipt = {"origin": URL, "request_id": str(request_id), "endpoint": api,
                   "params": params, "fields": list(FIELDS[api]), "requested_at": start.isoformat(),
                   "completed_at": completed.isoformat(), "http_status": status,
                   "provider_code": provider_code, "row_count": len(rows), "error_category": category,
                   "payload_sha256": raw_ref, "response_complete": response_complete, **self.identity}
        ref = await asyncio.to_thread(self.archive.write_signed, "receipt", receipt)
        outcome = ('completed' if category in (None, 'empty_result') else
                   'unknown' if category in ('transport_timeout', 'transport_error') else 'failed')
        await self.permit.outcome(request_id, outcome, category or 'success', ref)
        if category not in (None, "empty_result"):
            log.warning("industry_source_failed request_id=%s category=%s", request_id, category)
            raise SourceFailure(category, ref)
        return ref
