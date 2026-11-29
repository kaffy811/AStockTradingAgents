"""Rebuild publishable inputs from authenticated source files, never flags.

Completeness policy: pinned catalogue, L1 versus ALL catalogue L2 partitions,
exchange/global master reconciliation, and exact daily universe after explicit
full-day suspensions. This detects inconsistencies, not systematic supplier lies.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, TYPE_CHECKING
from uuid import UUID
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.datasource.industry_source_client import FIELDS, URL, SourceFailure, parse_response, validate_request
from app.services.chat_industry_ranking import MARKET_ZONE
from app.services.industry_publication_quality import HASH, L1, RecordedInputs, digest, validate_and_aggregate
from app.services.industry_source_archive import ArchiveError, PrivateSourceArchive


if TYPE_CHECKING:
    from app.models.industry_publication import IndustryPublication


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceProfile(Contract):
    """Pinned by trusted release configuration, not supplied by a chat caller."""
    catalogue_l1: list[dict[str, str]] = Field(min_length=9, max_length=100)
    catalogue_l2: list[dict[str, str]] = Field(min_length=9, max_length=500)
    minimum_listed_per_exchange: dict[str, int]


class MemberPartitions(Contract):
    parent: str = Field(pattern=HASH)
    children: dict[str, str]


class SourceBundle(Contract):
    version: int = 1
    trade_date: str = Field(pattern=r"^[0-9]{8}$")
    profile_ref: str = Field(pattern=HASH)
    calendar: str = Field(pattern=HASH)
    classification_l1: str = Field(pattern=HASH)
    classification_l2: str = Field(pattern=HASH)
    master: dict[str, str]
    memberships: dict[str, MemberPartitions]
    daily: str | None = Field(default=None, pattern=HASH)
    suspensions: str | None = Field(default=None, pattern=HASH)


def _same_rows(left: list[dict[str, Any]], right: list[dict[str, Any]], key: str) -> bool:
    return digest(sorted(left, key=lambda r: r[key])) == digest(sorted(right, key=lambda r: r[key]))


def _unique(rows: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        value = row.get(key)
        if not isinstance(value, str) or value in result:
            raise SourceFailure("source_identity_or_duplicate_invalid")
        result[value] = row
    return result


class ArchivedInputAdmission:
    def __init__(self, archive: PrivateSourceArchive, profile: SourceProfile, *,
                 release_id: str, image_sha256: str, manifest_sha256: str, account_ref: str) -> None:
        self.archive, self.profile = archive, profile.model_copy(deep=True)
        self.identity = {"release_id": release_id, "image_sha256": image_sha256,
                         "manifest_sha256": manifest_sha256, "account_ref": account_ref}
        self.profile_ref = digest(profile.model_dump(mode="json"))
        self._validate_profile()

    def _validate_profile(self) -> None:
        p1 = _unique(self.profile.catalogue_l1, "index_code")
        p2 = _unique(self.profile.catalogue_l2, "index_code")
        if set(self.profile.minimum_listed_per_exchange) != {"SSE", "SZSE", "BSE"} or any(
                type(n) is not int or n < 1 for n in self.profile.minimum_listed_per_exchange.values()):
            raise SourceFailure("profile_invalid")
        for level, rows in (("L1", p1), ("L2", p2)):
            for code, row in rows.items():
                if (set(row) != set(FIELDS["index_classify"]) or not re.fullmatch(r"[0-9]{6}\.SI", code)
                        or row["level"] != level or not 1 <= len(row["industry_name"]) <= 64):
                    raise SourceFailure("profile_invalid")
                parent = row["parent_code"]
                if level == "L1" and parent != "0":
                    raise SourceFailure("profile_invalid")
                if level == "L2" and parent.removesuffix(".SI") + ".SI" not in p1:
                    raise SourceFailure("profile_invalid")
        for code, name in L1.items():
            if p1.get(code + ".SI", {}).get("industry_name") != name or not any(
                    row["parent_code"].removesuffix(".SI") == code for row in p2.values()):
                raise SourceFailure("profile_pilot_scope_invalid")

    async def verify_inputs(self, inputs: RecordedInputs, cutoff: datetime) -> None:
        if inputs.archive_bundle_ref is None:
            raise SourceFailure("archive_bundle_required")
        expected = await self.admit(inputs.archive_bundle_ref, cutoff)
        if digest(expected.model_dump(mode="json")) != digest(inputs.model_dump(mode="json")):
            raise SourceFailure("archived_input_binding_mismatch")

    async def verify_publication(self, publication: IndustryPublication, cutoff: datetime) -> None:
        admission = publication.payload.get("quality", {}).get("source_admission", {})
        ref = admission.get("bundle_ref")
        if not isinstance(ref, str):
            raise SourceFailure("archive_bundle_required")
        inputs = await self.admit(ref, cutoff)
        candidate = validate_and_aggregate(inputs, cutoff)
        if candidate["input_hash"] != publication.input_hash or candidate["output_hash"] != publication.output_hash:
            raise SourceFailure("archived_publication_binding_mismatch")

    async def admit(self, bundle_ref: str, cutoff: datetime) -> RecordedInputs:
        # Disk reads, parsing and reconciliation do not hold a database session.
        return await asyncio.to_thread(self._admit, bundle_ref, cutoff)

    def _admit(self, bundle_ref: str, cutoff: datetime) -> RecordedInputs:
        if cutoff.utcoffset() is None:
            raise SourceFailure("clock_invalid")
        try:
            bundle = SourceBundle.model_validate(self.archive.read_signed("bundle", bundle_ref))
            if bundle.version != 1 or bundle.profile_ref != self.profile_ref:
                raise SourceFailure("source_profile_mismatch")
            day = datetime.strptime(bundle.trade_date, "%Y%m%d").date()
            if day > cutoff.astimezone(MARKET_ZONE).date():
                raise SourceFailure("source_date_future")
            seen_requests: set[str] = set()
            cache: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}

            def load(ref: str, api: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
                validate_request(api, params)
                if ref in cache:
                    # Reusing a receipt as another partition is never complete.
                    raise SourceFailure("source_receipt_reused")
                receipt = self.archive.read_signed("receipt", ref)
                required = {"origin", "request_id", "endpoint", "params", "fields", "requested_at",
                            "completed_at", "http_status", "provider_code", "row_count", "error_category",
                            "payload_sha256", "release_id", "image_sha256", "manifest_sha256", "response_complete", "account_ref"}
                if set(receipt) != required or any(receipt[k] != v for k, v in self.identity.items()):
                    raise SourceFailure("source_receipt_identity_invalid")
                if (receipt["origin"] != URL or receipt["endpoint"] != api or receipt["params"] != params
                        or receipt["fields"] != list(FIELDS[api])):
                    raise SourceFailure("source_request_binding_invalid")
                request = str(UUID(receipt["request_id"]))
                start, completed = (datetime.fromisoformat(receipt[k]) for k in ("requested_at", "completed_at"))
                if (request in seen_requests or start.utcoffset() is None or completed.utcoffset() is None
                        or not start <= completed <= cutoff
                        or start.astimezone(MARKET_ZONE).date() != day
                        or completed.astimezone(MARKET_ZONE).date() != day):
                    raise SourceFailure("source_receipt_time_or_identity_invalid")
                seen_requests.add(request)
                raw = self.archive.read_raw(receipt["payload_sha256"])
                rows, provider_code, category = parse_response(api, receipt["http_status"], raw)
                if (receipt['response_complete'] is not True
                        or category not in (None, "empty_result") or receipt["error_category"] != category
                        or type(receipt["row_count"]) is not int or receipt["row_count"] != len(rows)
                        or type(receipt["provider_code"]) is not int or receipt["provider_code"] != provider_code):
                    raise SourceFailure(category or "source_receipt_schema_invalid")
                cache[ref] = (rows, receipt)
                return rows, receipt

            calendar, calendar_receipt = load(bundle.calendar, "trade_cal", {
                "exchange": "SSE", "start_date": bundle.trade_date, "end_date": bundle.trade_date})
            if (len(calendar) != 1 or calendar[0]["exchange"] != "SSE"
                    or calendar[0]["cal_date"] != bundle.trade_date or type(calendar[0]["is_open"]) is not int
                    or calendar[0]["is_open"] not in (0, 1)):
                raise SourceFailure("calendar_unverified")
            if calendar[0]["is_open"] == 0:
                raise SourceFailure("market_closed")
            class1, _ = load(bundle.classification_l1, "index_classify", {"level": "L1", "src": "SW2021"})
            class2, _ = load(bundle.classification_l2, "index_classify", {"level": "L2", "src": "SW2021"})
            _unique(class1, "index_code")
            _unique(class2, "index_code")
            if (not _same_rows(class1, self.profile.catalogue_l1, "index_code")
                    or not _same_rows(class2, self.profile.catalogue_l2, "index_code")):
                raise SourceFailure("classification_profile_changed")
            if set(bundle.master) != {f"{exchange}:{status}" for exchange in ("all", "SSE", "SZSE", "BSE")
                                      for status in ("L", "P")}:
                raise SourceFailure("master_partition_plan_incomplete")
            master: dict[str, dict] = {}
            for status in ("L", "P"):
                union: list[dict] = []
                for exchange, suffix in (("SSE", "SH"), ("SZSE", "SZ"), ("BSE", "BJ")):
                    rows, _ = load(bundle.master[f"{exchange}:{status}"], "stock_basic",
                                   {"exchange": exchange, "list_status": status})
                    if status == "L" and len(rows) < self.profile.minimum_listed_per_exchange[exchange]:
                        raise SourceFailure("master_partition_count_invalid")
                    for symbol, row in _unique(rows, "ts_code").items():
                        if (not re.fullmatch(r"[0-9]{6}\." + suffix, symbol) or row["exchange"] != exchange
                                or row["symbol"] != symbol[:6] or row["list_status"] != status
                                or not isinstance(row["name"], str) or not row["name"]
                                or datetime.strptime(row["list_date"], "%Y%m%d").date() > day
                                or row["delist_date"] not in (None, "")):
                            raise SourceFailure("master_identity_invalid")
                    union.extend(rows)
                full, _ = load(bundle.master[f"all:{status}"], "stock_basic", {"list_status": status})
                selected = _unique(union, "ts_code")
                _unique(full, "ts_code")
                if not _same_rows(union, full, "ts_code") or set(master) & set(selected):
                    raise SourceFailure("master_partition_reconciliation_failed")
                master.update(selected)
            suspended, _ = load(bundle.suspensions or "", "suspend_d",
                                {"trade_date": bundle.trade_date, "suspend_type": "S"})
            full_day: set[str] = set()
            for symbol, row in _unique(suspended, "ts_code").items():
                if (symbol not in master or row["trade_date"] != bundle.trade_date
                        or row["suspend_type"] != "S" or row["suspend_timing"] is not None
                        and not isinstance(row["suspend_timing"], str)):
                    raise SourceFailure("suspension_identity_invalid")
                if row["suspend_timing"] in (None, ""):
                    full_day.add(symbol)
            daily, daily_receipt = load(bundle.daily or "", "daily", {"trade_date": bundle.trade_date})
            daily_codes = set(_unique(daily, "ts_code"))
            expected_codes = {code for code, row in master.items() if row["list_status"] == "L"} - full_day
            if daily_codes != expected_codes or any(row["trade_date"] != bundle.trade_date for row in daily):
                raise SourceFailure("daily_unexplained_missing_or_extra")
            memberships: dict[str, dict] = {}
            if set(bundle.memberships) - set(L1):
                raise SourceFailure("membership_pilot_scope_invalid")
            failures: dict[str, str] = {}
            for code, partition in bundle.memberships.items():
                try:
                    children = {row["index_code"] for row in class2
                                if row["parent_code"].removesuffix(".SI") == code}
                    parent, parent_receipt = load(partition.parent, "index_member_all", {"l1_code": code + ".SI", "is_new": "Y"})
                    if set(partition.children) != children:
                        raise SourceFailure("membership_partition_plan_incomplete")
                    merged: list[dict] = []
                    for child, ref in partition.children.items():
                        rows, _ = load(ref, "index_member_all", {"l2_code": child, "is_new": "Y"})
                        if any(row["l2_code"] != child or row["l1_code"] != code + ".SI" for row in rows):
                            raise SourceFailure("membership_partition_identity_invalid")
                        merged.extend(rows)
                    _unique(parent, "ts_code")
                    _unique(merged, "ts_code")
                    if not parent or not _same_rows(parent, merged, "ts_code"):
                        raise SourceFailure("membership_partition_reconciliation_failed")
                    memberships[code] = {"source": self._source(partition.parent, parent_receipt, bundle_ref),
                                         "period_basis": "target_day_recording", "rows": parent}
                except SourceFailure as exc:
                    failures[code] = exc.category
                except (ArchiveError, ValueError, TypeError, KeyError, AttributeError):
                    failures[code] = 'source_archive_or_contract_invalid'
            return RecordedInputs(trade_date=day, archive_bundle_ref=bundle_ref,
                classification_ref=digest({"l1": sorted(class1, key=lambda r: r["index_code"]),
                                           "l2": sorted(class2, key=lambda r: r["index_code"])}),
                calendar_source=self._source(bundle.calendar, calendar_receipt, bundle_ref),
                calendar_row={k: calendar[0][k] for k in ("exchange", "cal_date", "is_open")},
                membership=memberships, membership_source_failures=failures, quote_source=self._source(bundle.daily, daily_receipt, bundle_ref),
                quote_rows=daily, security_master_codes=sorted(master),
                security_master_ref=digest(sorted(master.values(), key=lambda r: r["ts_code"])))
        except SourceFailure:
            raise
        except (ArchiveError, ValidationError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise SourceFailure("source_archive_or_contract_invalid") from exc

    @staticmethod
    def _source(ref: str, receipt: dict, bundle_ref: str) -> dict:
        return {"raw_ref": ref, "payload_sha256": receipt["payload_sha256"],
                "observed_at": receipt["completed_at"], "completeness": "verified",
                "verification_ref": bundle_ref}
