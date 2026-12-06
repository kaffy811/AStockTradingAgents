"""Zero-model, read-only HTTP evidence bound to one immutable candidate.

This is a G3 preflight, not a substitute for authenticated conversations, a
provider/load exercise or two verified trading days. No deployment or chat POST.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import BaseModel, ConfigDict, Field, model_validator


def digest(value: dict[str, Any]) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    release_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    backend_image: str = Field(pattern=r"^(?:[A-Za-z0-9._:/-]+@)?sha256:[a-f0-9]{64}$")
    frontend_image: str = Field(pattern=r"^(?:[A-Za-z0-9._:/-]+@)?sha256:[a-f0-9]{64}$")
    schema_version: str = Field(pattern=r"^[a-z0-9]{6,40}$")
    origin: str = Field(max_length=300)
    index_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    environment: str = Field(pattern=r"^(private_candidate|target_staging|production)$")

    @model_validator(mode="after")
    def safe_origin(self) -> Candidate:
        url = urlsplit(self.origin)
        if (not url.hostname or url.username or url.password or url.path or url.query or url.fragment
                or not (url.scheme == "https" or (url.scheme == "http" and url.hostname in {"127.0.0.1", "::1", "localhost"}))):
            raise ValueError("PINNED_HTTPS_OR_LOOPBACK_ORIGIN_REQUIRED")
        return self


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_json(path: Path) -> Any:
    if path.stat().st_size > 2_000_000:
        raise ValueError("EVIDENCE_FILE_TOO_LARGE")
    return json.loads(path.read_text())


def collect_http(candidate: Candidate) -> dict[str, Any]:
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def get(path: str) -> tuple[int, bytes, str]:
        try:
            with opener.open(Request(candidate.origin + path, headers={"Cache-Control": "no-cache"}), timeout=10) as response:
                body = response.read(2_000_001)
                if len(body) > 2_000_000:
                    raise ValueError("HTTP_PROBE_BODY_TOO_LARGE")
                return response.status, body, response.headers.get("Cache-Control", "")
        except HTTPError as error:
            return error.code, error.read(4096), error.headers.get("Cache-Control", "")

    checks: dict[str, bool] = {}
    status, body, _ = get("/api/v1/health/ready")
    ready = json.loads(body)
    checks["same_release_and_schema"] = status == 200 and ready.get("status") == "ready" and (
        ready.get("release_id"), ready.get("schema_version")) == (candidate.release_id, candidate.schema_version)
    checks["report_qa_and_rag_closed"] = ready.get("report_qa_enabled") is False and ready.get("report_rag_enabled") is False
    status, body, cache = get("/api/v1/research/capabilities")
    capabilities = json.loads(body)
    checks["capabilities_fail_closed"] = status == 200 and "no-store" in cache.lower() and (
        capabilities.get("report_qa_enabled") is False and capabilities.get("full_report_analysis_enabled") is False)
    for path in ("/api/v1/stock/000333/report-chat/status", "/api/v2/company/CN/000333/reports/1/rag/query", "/api/v1/full-reports"):
        status, body, cache = get(path)
        checks[path] = status == 503 and json.loads(body).get("error_code") == "REPORT_QA_DISABLED" and "no-store" in cache.lower()
    checks["authentication_required"] = get("/api/v1/auth/me")[0] == 401
    status, index, _ = get("/")
    checks["fixed_frontend_index"] = status == 200 and sha256(index).hexdigest() == candidate.index_sha256
    return {"kind": "http_preflight", "candidate_sha256": digest(candidate.model_dump()),
            "observed_at": datetime.now(timezone.utc).isoformat(), "environment": candidate.environment,
            "checks": checks, "passed": all(checks.values()), "model_calls": 0,
            "valid_chat_requests_sent": 0, "authenticated_conversation_accepted": False}


EXPECTED_CHECKS = frozenset({'same_release_and_schema', 'report_qa_and_rag_closed', 'capabilities_fail_closed',
    '/api/v1/stock/000333/report-chat/status', '/api/v2/company/CN/000333/reports/1/rag/query',
    '/api/v1/full-reports', 'authentication_required', 'fixed_frontend_index'})


def _verify_lines(lines: list[str], candidate_hash: str) -> list[dict[str, Any]]:
    previous = "0" * 64
    rows = []
    for line in lines:
        row = json.loads(line)
        checksum = row.pop("record_sha256")
        if (row.get("candidate_sha256") != candidate_hash or row.get("previous_sha256") != previous
                or digest(row) != checksum or row.get("kind") != "http_preflight"):
            raise ValueError("OBSERVATION_CHAIN_OR_CANDIDATE_MISMATCH")
        checks = row.get('checks')
        if (not isinstance(checks, dict) or set(checks) != EXPECTED_CHECKS
                or any(type(value) is not bool for value in checks.values())
                or row.get('passed') is not all(checks.values()) or row.get('model_calls') != 0
                or row.get('valid_chat_requests_sent') != 0 or row.get('authenticated_conversation_accepted') is not False):
            raise ValueError('OBSERVATION_MEASUREMENT_INVALID')
        observed = datetime.fromisoformat(row["observed_at"])
        if observed.utcoffset() is None or observed > datetime.now(timezone.utc):
            raise ValueError("OBSERVATION_TIME_INVALID")
        previous = checksum
        rows.append({**row, "record_sha256": checksum})
    return rows


def append_observation(path: Path, candidate_hash: str, evidence: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or os.fstat(stream.fileno()).st_size > 2_000_000:
            raise ValueError("OBSERVATION_FILE_INVALID")
        rows = _verify_lines(stream.read().splitlines(), candidate_hash)
        row = {**evidence, "previous_sha256": rows[-1]["record_sha256"] if rows else "0" * 64}
        if row.get("candidate_sha256") != candidate_hash:
            raise ValueError("OBSERVATION_CANDIDATE_MISMATCH")
        row["record_sha256"] = digest(row)
        serialized = json.dumps(row, sort_keys=True, separators=(",", ":"))
        _verify_lines([json.dumps(old) for old in rows] + [serialized], candidate_hash)
        stream.write(serialized + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def assess(candidate: Candidate, path: Path) -> dict[str, Any]:
    candidate_hash = digest(candidate.model_dump())
    if path.exists() and path.stat().st_size > 2_000_000:
        raise ValueError("OBSERVATION_FILE_TOO_LARGE")
    rows = _verify_lines(path.read_text().splitlines(), candidate_hash) if path.exists() else []
    # Repeated health GETs and two calendar dates cannot satisfy a real-trading-day requirement.
    return {"candidate_sha256": candidate_hash, "release_id": candidate.release_id,
            "http_preflight_passed": bool(rows) and all(row.get("passed") is True for row in rows),
            "observations": len(rows), "g3_release_accepted": False,
            "pending": ["G1_INDEPENDENT_ACCEPTANCE", "REAL_DATA_COVERAGE_ACCEPTANCE",
                        "GOOGLE_LOGIN_AND_NEW_CONVERSATION", "TARGET_LOAD_AND_COST", "ACTUAL_PROXY_ROLLBACK",
                        "TWO_VERIFIED_TRADING_DAYS"],
            "scope": "Zero-model read-only preflight; full G3 must be independently accepted."}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["collect-http", "assess"])
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (len({args.candidate.resolve(), args.ledger.resolve(), args.output.resolve()}) != 3
            or args.output.is_symlink()):
        raise ValueError('DISTINCT_NON_SYMLINK_EVIDENCE_OUTPUT_REQUIRED')
    candidate = Candidate.model_validate(read_json(args.candidate))
    if args.action == "collect-http":
        row = collect_http(candidate)
        append_observation(args.ledger, digest(candidate.model_dump()), row)
        result = row
    else:
        result = assess(candidate, args.ledger)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    if args.action == 'assess' and result.get('g3_release_accepted') is not True:
        return 2  # Incomplete is not a successful release decision.
    return 0 if result.get("passed", False) else 1


if __name__ == "__main__":
    raise SystemExit(main())
