"""Versioned, atomic public-data snapshots shared by the collector and page APIs.

Fetching a company profile is an observation, not proof of its effective date.
The source's financial period and disclosure date are kept separately.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.services.security_entity_resolver import ts_code_for

SCHEMA = 1


def root() -> Path:
    return Path(os.environ.get("A_SHARE_DATA_DIR", "/tmp/a_share_market_data"))


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with pending.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def validate_universe(rows: list[dict], *, today: date) -> dict[str, dict]:
    result = {}
    for row in rows:
        code, symbol, exchange = row.get("ts_code"), row.get("symbol"), row.get("exchange")
        if not isinstance(symbol, str) or not re.fullmatch(r"\d{6}", symbol):
            raise ValueError("UNIVERSE_INVALID_SYMBOL")
        if exchange not in {"SSE", "SZSE", "BSE"} or ts_code_for("CN", symbol, exchange) != code:
            raise ValueError("UNIVERSE_EXCHANGE_MISMATCH")
        if ts_code_for("CN", symbol) != code or row.get("list_status") != "L":
            raise ValueError("UNIVERSE_NOT_ACTIVE_ASHARE")
        if not isinstance(row.get("name"), str) or not row["name"].strip() or code in result:
            raise ValueError("UNIVERSE_DUPLICATE_OR_NAME_MISSING")
        if datetime.strptime(row["list_date"], "%Y%m%d").date() > today:
            raise ValueError("UNIVERSE_FUTURE_LISTING")
        result[code] = dict(row)
    return result


def write_snapshot(kind: str, ts_code: str, data, *, source: str, observed: datetime) -> dict:
    if kind not in {"profiles", "financials"} or not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", ts_code):
        raise ValueError("SNAPSHOT_IDENTITY_INVALID")
    if ts_code_for("CN", ts_code[:6]) != ts_code or observed.tzinfo is None:
        raise ValueError("SNAPSHOT_IDENTITY_INVALID")
    envelope = {"schema": SCHEMA, "kind": kind, "ts_code": ts_code, "source": source,
                "observed_at": observed.isoformat(), "data": data}
    envelope["sha256"] = digest(envelope)
    atomic_json(root() / kind / f"{ts_code}.json", envelope)
    return envelope


def read_snapshot(kind: str, ts_code: str, *, max_age: timedelta = timedelta(days=2)) -> dict | None:
    if kind not in {"profiles", "financials"} or not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", ts_code):
        return None
    try:
        path = root() / kind / f"{ts_code}.json"
        if path.stat().st_size > 4 * 1024 * 1024:
            return None
        value = json.loads(path.read_text())
        expected = value.pop("sha256")
        if value.get("schema") != SCHEMA or value.get("kind") != kind or value.get("ts_code") != ts_code:
            return None
        observed = datetime.fromisoformat(value["observed_at"])
        age = datetime.now(timezone.utc) - observed
        if digest(value) != expected or age < timedelta(minutes=-5) or age > max_age:
            return None
        value["sha256"] = expected
        return value
    except (OSError, ValueError, TypeError, KeyError):
        return None


def profile_for_page(symbol: str) -> dict | None:
    if not re.fullmatch(r"\d{6}", symbol):
        return None
    ts_code = ts_code_for("CN", symbol)
    snapshot = read_snapshot("profiles", ts_code)
    if not snapshot or snapshot.get("source") != "tushare_stock_basic+stock_company":
        return None
    data = snapshot["data"]
    if not isinstance(data, dict) or data.get("basic", {}).get("ts_code") != ts_code:
        return None
    basic, company = data["basic"], data.get("company") or {}
    if not isinstance(company, dict) or company.get("ts_code") != ts_code:
        return None
    try:
        validate_universe([basic], today=datetime.now(ZoneInfo('Asia/Shanghai')).date())
    except (ValueError, TypeError, KeyError):
        return None
    listed = datetime.strptime(basic["list_date"], "%Y%m%d").date().isoformat()
    profile = {
        "symbol": symbol, "ts_code": ts_code, "market": "CN",
        "company_name": basic.get("fullname") or basic["name"], "short_name": basic["name"],
        "exchange": {"SSE": "上交所", "SZSE": "深交所", "BSE": "北交所"}[basic["exchange"]],
        "list_date": listed, "list_year": int(listed[:4]), "delist_date": None,
        "list_date_status": "exact", "industry": basic.get("industry") or "",
        "area": basic.get("area") or company.get("province") or "",
        "registered_address": None, "office_address": company.get("office"),
        "main_business": company.get("main_business"), "business_scope": company.get("business_scope"),
        "introduction": company.get("introduction"), "website": company.get("website"),
        # The existing page labels `chairman` as legal representative. Only the
        # official company supplement can populate that legacy display field.
        "chairman": None, "board_chairman": company.get("chairman"), "source": "tushare_stock_basic",
        "profile_source": "tushare_stock_company", "updated_at": snapshot["observed_at"],
        "source_metadata": {"primary": "tushare_stock_basic", "company_profile": "tushare_stock_company",
                            "observed_at": snapshot["observed_at"], "as_of_date": None,
                            "snapshot_sha256": snapshot["sha256"]},
    }
    profile["field_availability"] = {key: bool(profile.get(key)) for key in (
        "company_name", "short_name", "symbol", "exchange", "industry", "list_date",
        "registered_address", "office_address", "main_business", "business_scope", "introduction",
    )}
    return profile
