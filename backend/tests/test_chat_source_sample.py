from datetime import datetime, timezone
import gzip
import json
from unittest.mock import Mock

from scripts.chat_source_sample import collect_sample


def test_private_sample_is_bounded_and_does_not_publish_or_write_business_data(tmp_path):
    output = tmp_path / "private"
    quote = {"ts_code": "600519.SH", "trade_date": "20261116", "open": 100., "high": 112., "low": 99.,
             "close": 110., "pre_close": 100., "change": 10., "pct_chg": 10., "vol": 20., "amount": 50.}
    fetch = Mock(side_effect=[[{"exchange": "SSE", "cal_date": "20261116", "is_open": 1}], [quote]])
    result = collect_sample(output, now=datetime(2026, 11, 16, 23, tzinfo=timezone.utc), fetch=fetch)
    assert result["status"] == "sample_validated" and result["requests"] == fetch.call_count == 2
    assert result["business_database_writes"] == result["model_calls"] == 0
    assert result["published"] is False and result["industry_coverage_verified"] is False
    assert output.stat().st_mode & 0o077 == 0
    assert json.loads(gzip.decompress((output / result["archive_name"]).read_bytes()))["rows"] == [quote]


def test_bad_calendar_stops_before_daily_read_and_secrets_are_not_returned(tmp_path):
    fetch = Mock(side_effect=OSError("private key details"))
    result = collect_sample(tmp_path / "private", fetch=fetch)
    assert fetch.call_count == result["requests"] == 1
    assert result["status"] == "unavailable"
    assert "private key details" not in str(result)
