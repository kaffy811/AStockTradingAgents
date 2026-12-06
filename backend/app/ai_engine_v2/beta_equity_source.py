"""Five-equity source contract, pure finite planner and independent archive gate.

No industry inheritance, test permit, HTTP, settings import, database write or
production registration. Only original signed receipts can admit a close row.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import logging
import re
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field, model_validator

from .beta_scope import HASH, BetaScope, fingerprint
from .contracts import StrictModel

log = logging.getLogger(__name__)
ZONE = ZoneInfo("Asia/Shanghai")
FIELDS = {
    "stock_basic": ("ts_code", "symbol", "name", "exchange", "list_status", "list_date", "delist_date"),
    "trade_cal": ("exchange", "cal_date", "is_open", "pretrade_date"),
    "daily": ("ts_code", "trade_date", "open", "high", "low", "close", "pre_close", "change", "pct_chg", "vol", "amount"),
}
UNITS = {"open": "CNY", "high": "CNY", "low": "CNY", "close": "CNY",
         "pre_close": "CNY_adjusted_previous_close", "change": "CNY", "pct_chg": "percent",
         "vol": "lot_100_shares", "amount": "thousand_CNY"}


class BetaSourceRejected(ValueError):
    """Stable public error with a bounded internal reason, never source text."""
    def __init__(self, reason_code: str) -> None:
        super().__init__("BETA_SOURCE_NOT_ADMITTED")
        self.reason_code = reason_code


def parse_original(endpoint: str, raw: bytes) -> list[dict]:
    """Validate every JSON container before accessing fields (R41-01)."""
    from app.services.industry_source_archive import decode_json
    payload = decode_json(raw)
    if not isinstance(payload, dict):
        raise ValueError("BETA_RESPONSE_TOP_LEVEL_INVALID")
    if type(payload.get("code")) is not int or payload["code"] != 0:
        raise ValueError("BETA_PROVIDER_RESPONSE_INVALID")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("BETA_RESPONSE_DATA_INVALID")
    fields, items = data.get("fields"), data.get("items")
    if (not isinstance(fields, list) or any(type(f) is not str for f in fields)
            or len(fields) != len(set(fields)) or set(fields) != set(FIELDS[endpoint])):
        raise ValueError("BETA_RESPONSE_FIELDS_INVALID")
    if (not isinstance(items, list) or data.get("has_more", False) is not False
            or len(items) >= {"stock_basic": 6000, "trade_cal": 400, "daily": 6000}[endpoint]
            or any(not isinstance(row, list) or len(row) != len(fields) for row in items)):
        raise ValueError("BETA_RESPONSE_ITEMS_INVALID")
    return [dict(zip(fields, row, strict=True)) for row in items]


class ArchiveReader(Protocol):
    def read_raw(self, ref: str) -> bytes: ...
    def read_signed(self, kind: str, ref: str) -> dict: ...


class BetaSourceProfile(StrictModel):
    kind: Literal["beta_equity_source.v1"] = "beta_equity_source.v1"
    version: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,96}$")
    scope: BetaScope
    roster_sha256: str = Field(pattern=HASH)
    environment: Literal["isolation"] = "isolation"
    price_basis: Literal["nominal_unadjusted"] = "nominal_unadjusted"
    account_ref: str | None = Field(default=None, pattern=HASH)
    source_use_review_ref: str | None = Field(default=None, pattern=HASH)
    archive_config_ref: str | None = Field(default=None, pattern=HASH)
    release_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,96}$")
    image_sha256: str | None = Field(default=None, pattern=HASH)
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    state: Literal["draft", "reviewed_configuration"] = "draft"

    @model_validator(mode="after")
    def fixed_profile(self) -> BetaSourceProfile:
        if (self.roster_sha256 != self.scope.roster_sha256
                or not timedelta(0) < self.valid_until - self.valid_from <= timedelta(days=7)):
            raise ValueError("BETA_PROFILE_BINDING_OR_WINDOW_INVALID")
        return self


class RequestSlot(StrictModel):
    slot_id: str
    endpoint: Literal["stock_basic", "trade_cal", "daily"]
    parameters: tuple[tuple[str, str], ...]
    fields: tuple[str, ...]
    parameter_sha256: str = Field(pattern=HASH)


def slot(slot_id: str, endpoint: str, params: dict[str, str]) -> RequestSlot:
    return RequestSlot(slot_id=slot_id, endpoint=endpoint,
                       parameters=tuple(sorted(params.items())), fields=FIELDS[endpoint],
                       parameter_sha256=fingerprint({"endpoint": endpoint, "params": params,
                                                     "fields": list(FIELDS[endpoint])}))


def plan_requests(profile: BetaSourceProfile, *, phase: Literal["metadata", "first_close", "second_close"],
                  target_day: date | None, window_start: datetime, window_end: datetime,
                  now: datetime, max_requests: int) -> dict:
    """Check-only plan. Source/budget approval and real calendar remain external."""
    if (any(x.utcoffset() is None for x in (now, window_start, window_end))
            or not now <= window_start < window_end <= window_start + timedelta(minutes=15)
            or not profile.valid_from <= window_start < window_end <= profile.valid_until
            or type(max_requests) is not int or max_requests < 1):
        raise ValueError("BETA_FINITE_AWARE_WINDOW_REQUIRED")
    if phase not in {"metadata", "first_close", "second_close"}:
        raise ValueError("BETA_PHASE_INVALID")
    for identity in profile.scope.equities:
        profile.scope.identity(identity.entity_id, now)
    if target_day is not None and (type(target_day) is not date
            or target_day > now.astimezone(ZONE).date()):
        raise ValueError("BETA_FUTURE_TRADE_DATE_FORBIDDEN")
    if (phase != "metadata" and target_day is not None
            and target_day == window_start.astimezone(ZONE).date()
            and window_start.astimezone(ZONE).hour < 16):
        raise ValueError("BETA_EOD_COLLECTION_WINDOW_REQUIRED")
    slots: list[RequestSlot] = []
    if phase == "metadata":
        end = target_day or now.astimezone(ZONE).date()
        slots = [slot("metadata_master", "stock_basic", {"list_status": "L"}),
                 slot("metadata_calendar", "trade_cal", {"exchange": "SSE",
                     "start_date": (end - timedelta(days=14)).strftime("%Y%m%d"),
                     "end_date": end.strftime("%Y%m%d")})]
    elif target_day is not None:
        day = target_day.strftime("%Y%m%d")
        if phase == "second_close":
            slots.append(slot("second_calendar", "trade_cal", {
                "exchange": "SSE", "start_date": day, "end_date": day}))
        slots.extend(slot(f"{phase}_{r.symbol}", "daily", {"ts_code": r.ts_code, "trade_date": day})
                     for r in profile.scope.equities)
    maximum = {"metadata": 2, "first_close": 5, "second_close": 6}[phase]
    if max_requests != maximum or (slots and len(slots) != maximum):
        raise ValueError("BETA_EXACT_TASK_CAP_REQUIRED")
    dependencies = ["finite_task_budget_approval", "shared_account_caller_fence",
                    "archive_signing_configuration", "source_use_scope_review"]
    if phase != "metadata":
        dependencies += ["archived_metadata", "calendar_confirmed_target", "target_close_available"]
    if target_day is None and phase != "metadata":
        dependencies.append("target_trade_date_unresolved")
    result = {"kind": "beta_equity_request_plan.v1", "profile_sha256": fingerprint(profile.model_dump(mode="json")),
              "roster_sha256": profile.roster_sha256, "phase": phase,
              "target_day": target_day.isoformat() if target_day else None,
              "window_start": window_start.isoformat(), "window_end": window_end.isoformat(),
              "slots": [s.model_dump(mode="json") for s in slots],
              "planned_requests": len(slots) if slots else None, "max_requests": maximum,
              "archive_config_ref": profile.archive_config_ref, "automatic_retries": 0,
              "parallelism": 1, "unresolved_dependencies": dependencies,
              "stop_on": ["permission_denied", "rate_limit", "timeout_unknown", "archive_failure",
                          "unexpected_identity", "calendar_missing_or_closed", "missing_or_duplicate_row",
                          "invalid_value_unit_or_date", "cap_exceeded"],
              "executable": False, "provider_calls": 0, "model_calls": 0}
    return {**result, "manifest_sha256": fingerprint(result)}


@dataclass(frozen=True)
class BetaAdmittedClose:
    """Not a financial fact ID or a publication permit; downstream must bind it."""
    entity_id: str
    trade_date: date
    close: Decimal
    unit: Literal["CNY"]
    price_basis: Literal["nominal_unadjusted"]
    source_time: None
    fetched_at: datetime
    available_at: datetime
    read_as_of: datetime
    profile_sha256: str
    roster_sha256: str
    source_use_review_ref: str
    receipt_refs: tuple[str, ...]
    payload_refs: tuple[str, ...]
    input_sha256: str
    source_use_scope: Literal['website_display', 'private_personal_validation'] = 'website_display'


class BetaEquityAdmission:
    """Archive-only admission, independent of the industry publication graph."""
    def __init__(self, profile: BetaSourceProfile, archive: ArchiveReader, *,
                 expected_profile_sha256: str) -> None:
        from app.services.industry_source_archive import PrivateSourceArchive
        if (not isinstance(archive, PrivateSourceArchive)
                or fingerprint(profile.model_dump(mode="json")) != expected_profile_sha256):
            raise ValueError("PINNED_BETA_PROFILE_AND_REAL_ARCHIVE_REQUIRED")
        self.profile, self.archive = profile, archive

    def _rows(self, receipt_ref: str, endpoint: str, params: dict[str, str],
              manifest_hash: str, cutoff: datetime, now: datetime) -> tuple[list[dict], datetime, str]:
        p = self.profile
        receipt = self.archive.read_signed("receipt", receipt_ref)
        if (receipt.get("origin") != "https://api.tushare.pro" or receipt.get("endpoint") != endpoint
                or receipt.get("params") != params or receipt.get("fields") != list(FIELDS[endpoint])
                or receipt.get("account_ref") != p.account_ref
                or receipt.get("release_id") != p.release_id
                or receipt.get("image_sha256") != p.image_sha256
                or receipt.get("manifest_sha256") != manifest_hash
                or receipt.get("http_status") != 200 or receipt.get("provider_code") != 0
                or receipt.get("error_category") is not None or receipt.get("response_complete") is not True):
            raise ValueError("BETA_RECEIPT_BINDING_INVALID")
        UUID(receipt["request_id"])
        start, end = datetime.fromisoformat(receipt["requested_at"]), datetime.fromisoformat(receipt["completed_at"])
        if (start.utcoffset() is None or end.utcoffset() is None
                or not p.valid_from <= start <= end <= cutoff <= now < p.valid_until):
            raise ValueError("BETA_RECEIPT_TIME_INVALID")
        raw = self.archive.read_raw(receipt["payload_sha256"])
        rows = parse_original(endpoint, raw)
        if type(receipt.get("row_count")) is not int or len(rows) != receipt["row_count"]:
            raise ValueError("BETA_RESPONSE_SHAPE_OR_COMPLETENESS_INVALID")
        return rows, end, receipt["payload_sha256"]

    def admit(self, *, owner: UUID, entity_id: str, trade_date: date, as_of: datetime,
              now: datetime, metadata_manifest_sha256: str, daily_manifest_sha256: str,
              master_receipt_ref: str, calendar_receipt_ref: str, daily_receipt_ref: str,
              calendar_params: dict[str, str]) -> BetaAdmittedClose:
        """Caller paths/approved booleans are never accepted; refs are read back."""
        p = self.profile
        try:
            if (now.utcoffset() is None or as_of.utcoffset() is None or as_of > now
                    or trade_date > as_of.astimezone(ZONE).date()
                    or p.state != "reviewed_configuration"
                    or any(x is None for x in (p.account_ref, p.source_use_review_ref,
                                               p.archive_config_ref, p.release_id, p.image_sha256))):
                raise ValueError("BETA_SOURCE_NOT_READY")
            identity = p.scope.identity(entity_id, now)
            from .published_sources import SourceUseReview, verify_personal_source_use
            review = SourceUseReview.model_validate_json(__import__("json").dumps(
                self.archive.read_signed("bundle", p.source_use_review_ref)))
            if (review.account_ref != p.account_ref or owner not in review.owner_ids
                    or "shadow" not in review.environments
                    or not set(FIELDS) <= set(review.endpoints)
                    or not review.reviewed_at <= as_of <= now
                    or not review.valid_from <= as_of <= now < review.valid_until
                    or not self.archive.read_raw(review.supplier_document_ref)):
                raise ValueError("BETA_SOURCE_USE_INVALID")
            verify_personal_source_use(review, self.archive, account_ref=p.account_ref, owner=owner)
            # Each independent identity extract must still exist in the archive.
            for row in p.scope.equities:
                if not self.archive.read_raw(row.identity_extract_sha256):
                    raise ValueError("BETA_IDENTITY_ORIGINAL_MISSING")
            masters, master_at, master_raw = self._rows(master_receipt_ref, "stock_basic", {"list_status": "L"}, metadata_manifest_sha256, as_of, now)
            for row in p.scope.equities:
                matches = [m for m in masters if m["ts_code"] == row.ts_code]
                if (len(matches) != 1 or any(matches[0][key] != getattr(row, key)
                        for key in ("symbol", "name", "exchange")) or matches[0]["list_status"] != "L"):
                    raise ValueError("BETA_MASTER_IDENTITY_MISMATCH")
                if datetime.strptime(matches[0]["list_date"], "%Y%m%d").date() > trade_date:
                    raise ValueError("BETA_NOT_LISTED_AT_TARGET_DATE")
            if (set(calendar_params) != {"exchange", "start_date", "end_date"}
                    or calendar_params["exchange"] != "SSE"):
                raise ValueError("BETA_CALENDAR_PARAMETERS_INVALID")
            calendar, calendar_at, calendar_raw = self._rows(calendar_receipt_ref, "trade_cal", calendar_params, metadata_manifest_sha256, as_of, now)
            day = trade_date.strftime("%Y%m%d")
            if not calendar_params["start_date"] <= day <= calendar_params["end_date"]:
                raise ValueError("BETA_CALENDAR_DATE_OUTSIDE_REQUEST")
            days = [r for r in calendar if r["cal_date"] == day and r["exchange"] == "SSE"]
            if len(days) != 1 or type(days[0]["is_open"]) is not int or days[0]["is_open"] != 1:
                raise ValueError("BETA_TRADING_DATE_NOT_CONFIRMED")
            rows, fetched, daily_raw = self._rows(daily_receipt_ref, "daily", {
                "ts_code": identity.ts_code, "trade_date": day}, daily_manifest_sha256, as_of, now)
            if len(rows) != 1 or rows[0]["ts_code"] != identity.ts_code or rows[0]["trade_date"] != day:
                raise ValueError("BETA_DAILY_IDENTITY_OR_DATE_MISMATCH")
            # The entire OHLC row is checked; publishing only close does not
            # authorize invalid endpoints or synthetic zero-filled cells.
            numbers = {}
            for key in UNITS:
                value = rows[0][key]
                if isinstance(value, bool) or value is None:
                    raise ValueError("BETA_DAILY_VALUE_INVALID")
                number = Decimal(str(value))
                if not number.is_finite():
                    raise ValueError("BETA_DAILY_VALUE_INVALID")
                numbers[key] = number
            if (min(numbers[k] for k in ("open", "high", "low", "close", "pre_close")) <= 0
                    or numbers["low"] > min(numbers["open"], numbers["close"])
                    or numbers["high"] < max(numbers["open"], numbers["close"])
                    or min(numbers["vol"], numbers["amount"]) < 0
                    or fetched.astimezone(ZONE).date() < trade_date
                    or (fetched.astimezone(ZONE).date() == trade_date and fetched.astimezone(ZONE).hour < 16)):
                raise ValueError("BETA_DAILY_VALUE_OR_CLOSE_TIME_INVALID")
            available = max(master_at, calendar_at, fetched, review.reviewed_at,
                            *(r.verified_at for r in p.scope.equities))
            if available > as_of:
                raise ValueError("BETA_INPUT_NOT_AVAILABLE_AT_CUTOFF")
            refs = (master_receipt_ref, calendar_receipt_ref, daily_receipt_ref)
            inputs = {"receipts": refs, "profile": fingerprint(p.model_dump(mode="json")),
                      "entity": entity_id, "day": day, "available": available.isoformat()}
            return BetaAdmittedClose(entity_id, trade_date, numbers["close"], "CNY",
                "nominal_unadjusted", None, fetched, available, as_of,
                inputs["profile"], p.roster_sha256, p.source_use_review_ref, refs,
                (master_raw, calendar_raw, daily_raw), fingerprint(inputs), review.scope)
        except (ValueError, TypeError, KeyError, OSError, InvalidOperation) as exc:
            reason = str(exc) if re.fullmatch(r"BETA_[A-Z_]{1,80}", str(exc)) else "BETA_ORIGINAL_OR_CONFIGURATION_INVALID"
            log.warning("beta_source_admission_rejected reason=%s type=%s", reason, type(exc).__name__)
            raise BetaSourceRejected(reason) from None
