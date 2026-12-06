"""Single synchronous Tushare HTTP boundary; every attempt uses shared quota."""

from __future__ import annotations

from uuid import uuid4, UUID
from threading import Event
import httpx

from app.core.config import settings
from app.services.industry_source_archive import decode_json
from app.services.industry_publication_quality import digest
from app.services.provider_budget_bridge import legacy_budget


def fetch_tushare_rows(
    api: str,
    params: dict,
    fields: str,
    *,
    timeout: float = 10,
    token: str | None = None,
    request_id: UUID | None = None,
    _cancelled: Event | None = None,
) -> list[dict]:
    token = token or settings.tushare_token
    if not token:
        raise RuntimeError("TUSHARE_CREDENTIAL_REQUIRED")
    request_id = request_id or uuid4()
    request_hash = digest({"endpoint": api, "params": params, "fields": fields})
    if (
        legacy_budget(
            "reserve", token, request_id, endpoint=api, params_hash=request_hash
        )
        is not True
    ):
        raise RuntimeError("TUSHARE_REQUEST_NOT_RESERVED")
    status, category = "unknown", "transport_unknown"
    try:
        if _cancelled is not None and _cancelled.is_set():
            category = "cancelled_before_send"
            raise RuntimeError("TUSHARE_REQUEST_CANCELLED")
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept-Encoding": "identity"},
        ) as client:
            with client.stream(
                "POST",
                "https://api.tushare.pro",
                json={
                    "api_name": api,
                    "token": token,
                    "params": params,
                    "fields": fields,
                },
            ) as response:
                if response.status_code != 200:
                    status = "failed"
                    category = {
                        401: "credential_invalid",
                        403: "permission_denied",
                        429: "rate_limited",
                    }.get(response.status_code, "provider_error")
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity") not in (
                    "",
                    "identity",
                ):
                    status, category = "failed", "response_schema_invalid"
                    raise ValueError("TUSHARE_RESPONSE_ENCODING_INVALID")
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if _cancelled is not None and _cancelled.is_set():
                        category = "cancelled_in_flight"
                        raise RuntimeError("TUSHARE_REQUEST_CANCELLED")
                    if len(raw) + len(chunk) > 8 * 1024 * 1024:
                        status, category = "failed", "response_size_exceeded"
                        raise ValueError("TUSHARE_RESPONSE_SIZE_EXCEEDED")
                    raw.extend(chunk)
        payload = decode_json(bytes(raw))
        if (
            not isinstance(payload, dict)
            or type(payload.get("code")) is not int
            or payload["code"] != 0
        ):
            status, category = "failed", "provider_error"
            raise RuntimeError("TUSHARE_PROVIDER_ERROR")
        data = payload["data"]
        names, rows = data["fields"], data["items"]
        if (
            not isinstance(names, list)
            or any(type(n) is not str for n in names)
            or len(set(names)) != len(names)
            or not isinstance(rows, list)
            or any(not isinstance(row, list) or len(row) != len(names) for row in rows)
            or data.get("has_more", False) is not False
        ):
            status, category = "failed", "response_schema_invalid"
            raise ValueError("TUSHARE_RESPONSE_SCHEMA_INVALID")
        result = [dict(zip(names, row, strict=True)) for row in rows]
        status, category = "completed", "success"
        return result
    finally:
        # Even if this write fails or the worker dies, the reservation is retained.
        legacy_budget("outcome", token, request_id, status=status, category=category)
