"""Synthetic archive receipts only; no supplier requests or real admission."""
from datetime import date, datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.ai_engine_v2.beta_scope import BetaScope, EquityIdentity, fingerprint
from app.ai_engine_v2.beta_equity_source import BetaSourceProfile, BetaEquityAdmission, FIELDS, plan_requests
from app.services.industry_source_archive import PrivateSourceArchive


@pytest.fixture
def source(tmp_path):
    now = datetime(2026, 11, 29, 21, tzinfo=timezone.utc)
    with PrivateSourceArchive(tmp_path / "synthetic-archive", b"synthetic-archive-key-only-000000000") as archive:
        identities = []
        for index, (exchange, symbol) in enumerate([
            ("SZSE", "000001"), ("SSE", "600001"), ("SZSE", "000002"),
            ("SZSE", "300001"), ("SZSE", "002001"),
        ]):
            original = archive.write_raw(f"Synthetic identity {index}, not official evidence".encode())
            identities.append(EquityIdentity(
                entity_id=f"CN/{exchange}/{symbol}", symbol=symbol, exchange=exchange,
                ts_code=symbol + (".SH" if exchange == "SSE" else ".SZ"), name=f"合成证券{index}",
                asset_type="A_share", identity_status="verified_public_identity",
                verified_at=now-timedelta(hours=2), independent_url="https://www.sse.com.cn/synthetic",
                locator="synthetic fixture only", identity_extract_sha256=original,
                candidate_master_sha256="c"*64))
        scope = BetaScope(equities=tuple(identities))
        owner = uuid4()
        doc = archive.write_raw(b"Synthetic use review, NOT a supplier authorization")
        review = archive.write_signed("bundle", {
            "kind": "source_use_review.v1", "account_ref": "a"*64, "scope": "website_display",
            "reviewer_ref": "synthetic-review-only", "reviewed_at": (now-timedelta(hours=1)).isoformat(),
            "valid_from": (now-timedelta(days=1)).isoformat(), "valid_until": (now+timedelta(days=5)).isoformat(),
            "owner_ids": [str(owner)], "endpoints": list(FIELDS), "environments": ["shadow"],
            "supplier_document_ref": doc,
        })
        profile = BetaSourceProfile(version="synthetic-v1", scope=scope, roster_sha256=scope.roster_sha256,
            account_ref="a"*64, source_use_review_ref=review, archive_config_ref="b"*64,
            release_id="synthetic-r1", image_sha256="d"*64,
            valid_from=now-timedelta(days=1), valid_until=now+timedelta(days=5), state="reviewed_configuration")
        def receipt(endpoint, params, rows, manifest="e"*64):
            raw = archive.write_raw(json.dumps({"code": 0, "data": {
                "fields": list(FIELDS[endpoint]), "items": [[r[k] for k in FIELDS[endpoint]] for r in rows]}}).encode())
            return archive.write_signed("receipt", {
                "origin": "https://api.tushare.pro", "request_id": str(uuid4()), "endpoint": endpoint,
                "params": params, "fields": list(FIELDS[endpoint]), "requested_at": (now-timedelta(minutes=3)).isoformat(),
                "completed_at": (now-timedelta(minutes=2)).isoformat(), "account_ref": profile.account_ref,
                "release_id": profile.release_id, "image_sha256": profile.image_sha256,
                "manifest_sha256": manifest, "http_status": 200, "provider_code": 0,
                "row_count": len(rows), "error_category": None, "response_complete": True, "payload_sha256": raw})
        masters = [{"ts_code": r.ts_code, "symbol": r.symbol, "name": r.name, "exchange": r.exchange,
                    "list_status": "L", "list_date": "20200101", "delist_date": None} for r in identities]
        cp = {"exchange": "SSE", "start_date": "20261116", "end_date": "20261130"}
        calendar = [{"exchange": "SSE", "cal_date": "20261127", "is_open": 1, "pretrade_date": "20261126"}]
        daily = {"ts_code": identities[0].ts_code, "trade_date": "20261127", "open": "20", "high": "22",
                 "low": "19", "close": "21", "pre_close": "20", "change": "1", "pct_chg": "5", "vol": "100", "amount": "210"}
        kwargs = dict(owner=owner, entity_id=identities[0].entity_id, trade_date=date(2026, 11, 27),
            as_of=now, now=now, metadata_manifest_sha256="e"*64, daily_manifest_sha256="f"*64,
            master_receipt_ref=receipt("stock_basic", {"list_status": "L"}, masters),
            calendar_receipt_ref=receipt("trade_cal", cp, calendar),
            daily_receipt_ref=receipt("daily", {"ts_code": identities[0].ts_code, "trade_date": "20261127"}, [daily], "f"*64),
            calendar_params=cp)
        yield dict(profile=profile, archive=archive, archive_root=tmp_path / "synthetic-archive", now=now, receipt=receipt, kwargs=kwargs,
                   daily=daily, masters=masters, calendar=calendar)


def gate(source, profile=None):
    p = profile or source["profile"]
    return BetaEquityAdmission(p, source["archive"], expected_profile_sha256=fingerprint(p.model_dump(mode="json")))


def test_two_metadata_and_five_daily_slots_without_industry_chain(source):
    p, now = source["profile"], source["now"]
    window = dict(window_start=now.replace(hour=8)+timedelta(days=1),
                  window_end=now.replace(hour=8, minute=10)+timedelta(days=1), now=now)
    metadata = plan_requests(p, phase="metadata", target_day=None, max_requests=2, **window)
    assert metadata["planned_requests"] == 2 and {s["endpoint"] for s in metadata["slots"]} == {"stock_basic", "trade_cal"}
    daily = plan_requests(p, phase="first_close", target_day=date(2026, 11, 27), max_requests=5, **window)
    assert daily["planned_requests"] == 5 and daily["automatic_retries"] == 0
    assert len({s["slot_id"] for s in daily["slots"]}) == 5
    assert all(dict(s["parameters"])["ts_code"] in {r.ts_code for r in p.scope.equities} for s in daily["slots"])
    unknown = plan_requests(p, phase="second_close", target_day=None, max_requests=6, **window)
    assert unknown["planned_requests"] is None and unknown["max_requests"] == 6
    assert "target_trade_date_unresolved" in unknown["unresolved_dependencies"]
    assert not any(r["executable"] for r in (metadata, daily, unknown))
    with pytest.raises(ValueError, match="EXACT_TASK_CAP"):
        plan_requests(p, phase="first_close", target_day=None, max_requests=100, **window)


def test_capability_version_is_shared_but_not_an_execution_or_model_grant(source):
    document = source["profile"].scope.capability_document()
    assert len(document["recommendations"]) == 3
    assert document["production_enabled"] is document["source_admitted"] is document["model_execution_authorized"] is False
    assert document["availability"]["verified_close_records"] == "pending_R2_real_admission"
    assert all(item["requires"] for item in document["conditional_recommendations"])
    assert "report_qa" in document["closed"] and "industry_ranking" in document["closed"]


def test_future_and_naive_planning_dates_refused(source):
    p, now = source["profile"], source["now"]
    with pytest.raises(ValueError, match="FUTURE_TRADE"):
        plan_requests(p, phase="first_close", target_day=date(2027, 1, 1), window_start=now+timedelta(days=1),
                      window_end=now+timedelta(days=1, minutes=5), now=now, max_requests=5)
    with pytest.raises(ValueError, match="AWARE"):
        plan_requests(p, phase="metadata", target_day=None, window_start=now.replace(tzinfo=None),
                      window_end=now+timedelta(minutes=5), now=now, max_requests=2)


def test_real_archive_gate_admits_synthetic_close_only_and_keeps_unknown_source_time(source):
    row = gate(source).admit(**source["kwargs"])
    assert str(row.close) == "21" and row.source_time is None
    assert row.unit == "CNY" and row.price_basis == "nominal_unadjusted"
    assert row.available_at == source["now"]-timedelta(minutes=2)
    assert len(row.receipt_refs) == len(row.payload_refs) == 3
    assert row.available_at > datetime(2026, 11, 27, 16, tzinfo=timezone.utc)


@pytest.mark.parametrize("field,value", [
    ("entity_id", "CN/SSE/600519"), ("trade_date", date(2027, 1, 1)),
    ("as_of", datetime(2027, 1, 1, tzinfo=timezone.utc)),
    ("as_of", datetime(2026, 11, 29, 21)), ("owner", uuid4()),
    ("daily_receipt_ref", "0"*64), ("daily_manifest_sha256", "0"*64),
])
def test_outside_scope_future_missing_original_owner_and_wrong_manifest_rejected(source, field, value):
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source).admit(**{**source["kwargs"], field: value})


@pytest.mark.parametrize("field,value", [("close", "-1"), ("close", None), ("vol", "-10"),
    ("close", "NaN"), ("ts_code", "600519.SH"), ("trade_date", "20261126"), ("high", "18")])
def test_original_row_values_identity_and_date_must_match(source, field, value):
    row = {**source["daily"], field: value}
    ref = source["receipt"]("daily", {"ts_code": source["daily"]["ts_code"], "trade_date": "20261127"}, [row], "f"*64)
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source).admit(**{**source["kwargs"], "daily_receipt_ref": ref})


def test_draft_invalid_use_original_and_forged_archive_cannot_admit(source):
    draft = source["profile"].model_copy(update={"state": "draft"})
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source, draft).admit(**source["kwargs"])
    p = source["profile"].model_copy(update={"source_use_review_ref": "0"*64})
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source, p).admit(**source["kwargs"])
    with pytest.raises(ValueError, match="REAL_ARCHIVE"):
        BetaEquityAdmission(source["profile"], object(), expected_profile_sha256="0"*64)
    with pytest.raises(ValueError, match="REAL_ARCHIVE"):
        BetaEquityAdmission(source["profile"], source["archive"], expected_profile_sha256="0"*64)
    identity = source["profile"].scope.equities[0].model_dump()
    with pytest.raises(ValidationError):
        EquityIdentity(**{**identity, "exchange": "SSE"})


@pytest.mark.parametrize("change", [{"endpoints": ["daily"]}, {"account_ref": "b"*64},
    {"valid_until": "2026-11-28T00:00:00+00:00"}])
def test_existing_but_wrong_use_review_is_rejected(source, change):
    original = source["archive"].read_signed("bundle", source["profile"].source_use_review_ref)
    ref = source["archive"].write_signed("bundle", {**original, **change})
    p = source["profile"].model_copy(update={"source_use_review_ref": ref})
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source, p).admit(**source["kwargs"])


def test_boolean_calendar_and_lost_raw_original_are_not_close_evidence(source):
    ref = source["receipt"]("trade_cal", source["kwargs"]["calendar_params"],
                            [{**source["calendar"][0], "is_open": True}])
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source).admit(**{**source["kwargs"], "calendar_receipt_ref": ref})
    ref = source["kwargs"]["daily_receipt_ref"]
    raw_ref = source["archive"].read_signed("receipt", ref)["payload_sha256"]
    # Deliberately remove only a synthetic test original to exercise fail-closed.
    (source["archive_root"] / ("raw-" + raw_ref)).unlink()
    with pytest.raises(ValueError, match="NOT_ADMITTED"):
        gate(source).admit(**source["kwargs"])
