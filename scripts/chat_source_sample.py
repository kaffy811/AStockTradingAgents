"""At most two existing Tushare HTTPS reads; no business publication or model; shared quota ledger is required.

Calendar selects the latest open date strictly before today's Shanghai date.
Raw public-market rows stay in a private server directory, never printed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Callable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend") if (ROOT / "backend").is_dir() else str(ROOT))
from app.datasource.tushare_http import fetch_tushare_rows  # noqa: E402
from app.services.shared_daily import DAILY_UNITS, normalize_daily  # noqa: E402


def collect_sample(directory: Path, *, now: datetime | None = None, fetch: Callable = fetch_tushare_rows) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("AWARE_SAMPLE_TIME_REQUIRED")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:
        raise ValueError("PRIVATE_SAMPLE_DIRECTORY_REQUIRED")
    last = now.astimezone(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)
    summary = {"provider": "tushare_pro_https", "requested_at": now.isoformat(), "requests": 0,
               "request_count_basis": "fetch_invocations_not_provider_confirmed", "model_calls": 0, "business_database_writes": 0, "quota_ledger": "required_by_transport", "published": False, "industry_coverage_verified": False}
    try:
        summary["requests"] += 1
        calendar = fetch("trade_cal", {"exchange": "SSE", "start_date": (last - timedelta(days=9)).strftime("%Y%m%d"),
                                      "end_date": last.strftime("%Y%m%d")}, "exchange,cal_date,is_open", timeout=10)
        dates = []
        if not 1 <= len(calendar) <= 10:
            raise ValueError("CALENDAR_SAMPLE_INVALID")
        for row in calendar:
            day = datetime.strptime(row["cal_date"], "%Y%m%d").date()
            if (row.get("exchange") != "SSE" or not last - timedelta(days=9) <= day <= last
                    or str(row.get("is_open")) not in {"0", "1"}):
                raise ValueError("CALENDAR_SAMPLE_INVALID")
            if str(row["is_open"]) == "1": dates.append(day)
        if not dates:
            raise ValueError("NO_VERIFIED_CLOSED_TRADING_DATE")
        day = max(dates)
        summary["trade_date"] = day.isoformat()
        summary["requests"] += 1
        rows = fetch("daily", {"trade_date": day.strftime("%Y%m%d")}, ",".join(("ts_code", "trade_date", *DAILY_UNITS)), timeout=10)
        quotes, invalid = normalize_daily(rows, day)
        raw = json.dumps({"source": "https://api.tushare.pro", "requested_at": now.isoformat(),
                          "trade_date": day.isoformat(), "calendar": calendar, "rows": rows},
                         sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        checksum = sha256(raw).hexdigest()
        target = directory / (day.isoformat() + "-" + checksum + ".json.gz")
        with target.open("xb") as output: output.write(gzip.compress(raw))
        target.chmod(0o600)
        summary.update(status="sample_validated", received_rows=len(rows), valid_rows=len(quotes),
                       excluded_rows=len(invalid), uncompressed_sha256=checksum, archive_name=target.name,
                       caveat="A daily sample is not intraday coverage, industry membership or production publication.")
    except Exception as exc:
        summary.update(status="unavailable", reason_code=str(exc) if isinstance(exc, ValueError) and str(exc).isupper() else type(exc).__name__)
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-directory", type=Path, required=True)
    args = parser.parse_args()
    result = collect_sample(args.output_directory)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "sample_validated" else 1


if __name__ == "__main__":
    raise SystemExit(main())
