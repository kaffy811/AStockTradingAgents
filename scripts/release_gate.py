"""Deploy fixed images without generation; model acceptance requires explicit opt-in."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time as clock_time, timedelta, timezone
import fcntl
from hashlib import sha256
from http.cookiejar import CookieJar
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"[a-zA-Z0-9._:/-]+@sha256:[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
REVISION = re.compile(r"[a-z0-9]{6,40}")
COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
ASSET_PATH = re.compile(r"/assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:js|css)")
PANXIAO_HEAD = "y3z4a5b6c7d8"
SHANGHAI = ZoneInfo("Asia/Shanghai")
MARKET_CLOSE = clock_time(15)
INDEX_LOOKBACK = timedelta(days=21)
CN_QUOTE_PROVIDERS = {"eastmoney", "sina", "tencent"}
MIGRATION_NAME = re.compile(r"ta-migration-[0-9a-f]{32}")
STATE_DIR = Path("/var/lib/tradingagents-release")
READ_PROBES = re.compile(
    r"/(?:health(?:/ready|\?release_probe=[a-f0-9]{32})?|localization/capabilities|auth/google/config|auth/me"
    r"|stocks/market-snapshot|watchlist/home"
    r"|chat/sessions/[a-f0-9-]{36}/(?:turns/[a-f0-9-]{36}|messages/[a-f0-9-]{36}/evidence))"
)


class GateError(RuntimeError):
    pass


def require(condition: object, code: str) -> None:
    if not condition:
        raise GateError(code)


@dataclass(frozen=True)
class Manifest:
    app_env: str
    release_id: str
    previous_id: str
    commit: str
    previous_commit: str
    backend_image: str
    frontend_image: str
    previous_backend_image: str
    previous_frontend_image: str
    expected_head: str
    previous_head: str
    project: str
    previous_project: str
    dependency_network: str
    private_port: int
    candidate_url: str
    previous_url: str
    public_url: str
    config_file: str
    preflight_hook: str
    credential_hook: str
    proxy_hook: str
    smoke_user_id: str
    previous_backend_service: str = "candidate-api"
    migration_timeout: int = 120
    observe_seconds: int = 15
    report_fixture: dict | None = None
    previous_assets: dict[str, str] | None = None
    candidate_assets: dict[str, str] | None = None
    smoke_watchlist_symbol: str | None = None
    gemini_model: str | None = None
    replay_fixture: dict[str, str] | None = None
    report_archive_sha256: str | None = None

    @property
    def market_probes_required(self) -> bool:
        return self.app_env == 'production' or self.expected_head == PANXIAO_HEAD or self.smoke_watchlist_symbol is not None

    def validate(self) -> None:
        require(self.app_env in {"production", "staging"}, "INVALID_ENVIRONMENT")
        for value in (self.release_id, self.previous_id, self.project, self.previous_project):
            require(IDENTIFIER.fullmatch(value), "INVALID_RELEASE_IDENTIFIER")
        require(self.project != self.previous_project and self.release_id != self.previous_id, "CANDIDATE_MUST_BE_PRIVATE")
        require(IDENTIFIER.fullmatch(self.dependency_network), "INVALID_DEPENDENCY_NETWORK")
        require(self.previous_backend_service in {"candidate-api", "backend"}, "INVALID_PREVIOUS_BACKEND_SERVICE")
        require(COMMIT.fullmatch(self.commit) and COMMIT.fullmatch(self.previous_commit), "INVALID_BUILD_COMMIT")
        for image in (self.backend_image, self.frontend_image, self.previous_backend_image, self.previous_frontend_image):
            require(DIGEST.fullmatch(image), "IMAGE_DIGEST_REQUIRED")
        require(REVISION.fullmatch(self.expected_head) and REVISION.fullmatch(self.previous_head), "INVALID_SCHEMA_REVISION")
        require(type(self.private_port) is int and 1024 <= self.private_port <= 65535, "INVALID_PRIVATE_PORT")
        for url in (self.candidate_url, self.previous_url, self.public_url):
            parts = urlsplit(url)
            require(
                parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and not parts.path and not parts.query and not parts.fragment,
                "HTTPS_ORIGIN_REQUIRED",
            )
        origins = {(urlsplit(url).hostname, urlsplit(url).port or 443)
                   for url in (self.candidate_url, self.previous_url, self.public_url)}
        require(len(origins) == 3, "DISTINCT_ORIGINS_REQUIRED")
        config = Path(self.config_file)
        require(config.is_absolute() and config.is_file(), "RELEASE_RUNTIME_CONFIG_MISSING")
        for hook in (self.preflight_hook, self.credential_hook, self.proxy_hook):
            path = Path(hook)
            require(path.is_absolute() and path.is_file() and os.access(path, os.X_OK), "RELEASE_HOOK_UNAVAILABLE")
        require(str(UUID(self.smoke_user_id)) == self.smoke_user_id, "INVALID_SMOKE_ACCOUNT")
        if self.market_probes_required:
            require(isinstance(self.smoke_watchlist_symbol, str)
                    and re.fullmatch(r"[0-9]{6}", self.smoke_watchlist_symbol), "INVALID_WATCHLIST_SMOKE_FIXTURE")
        require(type(self.migration_timeout) is int and 1 <= self.migration_timeout <= 900, "INVALID_MIGRATION_TIMEOUT")
        require(type(self.observe_seconds) is int and 1 <= self.observe_seconds <= 120, "INVALID_OBSERVATION_WINDOW")
        for assets in (self.previous_assets, self.candidate_assets):
            if assets is None and not self.market_probes_required:
                continue
            require(isinstance(assets, dict) and 3 <= len(assets) <= 12 and all(
                isinstance(path, str) and ASSET_PATH.fullmatch(path)
                and isinstance(digest, str) and SHA256.fullmatch(digest)
                for path, digest in assets.items()
            ) and any(path.endswith(".css") for path in assets)
                and any(path.startswith("/assets/ChatCopilotView-") and path.endswith(".js") for path in assets)
                and any(path.startswith("/assets/index-") and path.endswith(".js") for path in assets),
                "INVALID_RELEASE_ASSET_PROBE")
        if self.previous_assets and self.candidate_assets:
            require(all(self.previous_assets[path] == self.candidate_assets[path]
                        for path in self.previous_assets.keys() & self.candidate_assets.keys()), "RELEASE_ASSET_DIGEST_CONFLICT")
        if self.app_env == "production" or self.gemini_model is not None:
            require(isinstance(self.gemini_model, str) and re.fullmatch(r"gemini-[a-z0-9._-]{1,80}", self.gemini_model)
                    and isinstance(self.report_fixture, dict), "GEMINI_SMOKE_FIXTURE_REQUIRED")
        if self.report_fixture is not None:
            fixture = self.report_fixture
            fields = {"symbol", "report_id", "question"} | ({"period_end"} if self.gemini_model else set())
            require(isinstance(fixture, dict) and set(fixture) == fields
                    and isinstance(fixture["symbol"], str) and re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", fixture["symbol"])
                    and type(fixture["report_id"]) is int and 1 <= fixture["report_id"] <= 2_147_483_647
                    and isinstance(fixture["question"], str) and 1 <= len(fixture["question"].strip()) <= 160,
                    "INVALID_REPORT_SMOKE_FIXTURE")
            if self.gemini_model:
                try:
                    _market_date(fixture["period_end"])
                except (TypeError, ValueError):
                    raise GateError("INVALID_REPORT_SMOKE_FIXTURE") from None
        if self.replay_fixture is not None:
            fixture = self.replay_fixture
            identifiers = {"session_id", "client_turn_id", "assistant_id"}
            hashes = {"answer_sha256", "payload_sha256"}
            try:
                require(isinstance(fixture, dict) and set(fixture) == identifiers | hashes
                        and all(isinstance(fixture[k], str) and str(UUID(fixture[k])) == fixture[k] for k in identifiers)
                        and all(isinstance(fixture[k], str) and SHA256.fullmatch(fixture[k]) for k in hashes),
                        "INVALID_REPLAY_SMOKE_FIXTURE")
            except (TypeError, ValueError):
                raise GateError("INVALID_REPLAY_SMOKE_FIXTURE") from None
        if self.report_archive_sha256 is not None:
            require(isinstance(self.report_archive_sha256, str) and SHA256.fullmatch(self.report_archive_sha256)
                    and self.report_fixture, "INVALID_REPORT_ARCHIVE_FIXTURE")


@dataclass(frozen=True)
class ReleaseState:
    fingerprint: str
    release_id: str
    migration: str
    phase: str = "migration_pending"
    validation_mode: str = "model-acceptance"


class ReleaseJournal:
    """Private, durable state for one public origin, protected by the release lock."""

    def __init__(self, directory: Path, public_url: str) -> None:
        self.directory = directory
        origin = urlsplit(public_url)
        key = sha256(f"{origin.hostname.rstrip('.')}:{origin.port or 443}".encode()).hexdigest()
        self.path = directory / f"{key}.json"

    def read(self) -> ReleaseState | None:
        try:
            self.directory.mkdir(mode=0o700, exist_ok=True)
            info = self.directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o700, "RELEASE_STATE_DIRECTORY_UNSAFE")
            try:
                fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return None
            with os.fdopen(fd) as handle:
                info = os.fstat(handle.fileno())
                require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                        and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 4096, "RELEASE_STATE_UNSAFE")
                state = ReleaseState(**json.load(handle))
            require(SHA256.fullmatch(state.fingerprint) and IDENTIFIER.fullmatch(state.release_id)
                    and MIGRATION_NAME.fullmatch(state.migration)
                    and state.phase in {"migration_pending", "schema_verified", "traffic_pending", "released"},
                    "RELEASE_STATE_INVALID")
            require(state.validation_mode in {'deploy', 'model-acceptance'}, 'RELEASE_STATE_INVALID')
            return state
        except (OSError, TypeError, ValueError):
            raise GateError("RELEASE_STATE_UNAVAILABLE") from None

    def write(self, state: ReleaseState) -> None:
        tmp = None
        try:
            with NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as handle:
                tmp = Path(handle.name)
                json.dump(asdict(state), handle)
                handle.flush()
                os.fsync(handle.fileno())
            tmp.replace(self.path)
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            raise GateError("RELEASE_STATE_WRITE_FAILED") from None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def run(args: list[str], *, timeout: int, code: str, env: dict[str, str] | None = None) -> str:
    try:
        result = subprocess.run(
            args, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise GateError(f"{code}_TIMEOUT") from None
    except OSError:
        raise GateError(code) from None
    require(result.returncode == 0, f"{code}_EXIT_{result.returncode}")
    return result.stdout.strip()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Neither credentials nor probe responses may be redirected to another origin.
        return None


class Probe:
    def __init__(self, *, allow_model_calls: bool = False) -> None:
        require(type(allow_model_calls) is bool, 'INVALID_MODEL_CALL_OPT_IN')
        self.allow_model_calls = allow_model_calls
        self.client = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(CookieJar()))

    def request(
        self, origin: str, path: str, *, body: dict | None = None, token: str | None = None,
        timeout: int = 10, stateless: bool = False, smoke_nonce: str | None = None,
        expected_status: int | None = None,
    ) -> dict:
        if not self.allow_model_calls:
            # Even a diagnostic expected to return 403, disabled translation,
            # or a supposedly deterministic chat could reach a model on a bug.
            # Refuse before constructing or sending any such request.
            allowed = path == "/auth/google" if body is not None else bool(READ_PROBES.fullmatch(path))
            require(allowed, "GENERATION_REQUEST_FORBIDDEN_IN_DEPLOY_MODE")
        headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if smoke_nonce:
            headers["X-Release-Smoke-Nonce"] = smoke_nonce
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(f"{origin}/api/v1{path}", data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            client = build_opener(ProxyHandler({}), NoRedirect()) if stateless else self.client
            try:
                response = client.open(req, timeout=timeout)
            except HTTPError as exc:
                if exc.code != expected_status:
                    exc.close()
                    raise
                response = exc
            with response:
                accepted = {200, 201} if expected_status is None else {expected_status}
                require(response.status in accepted and response.headers.get_content_type() == "application/json",
                        "UNEXPECTED_SMOKE_RESPONSE")
                body_bytes = response.read(1024 * 1024 + 1)
                require(len(body_bytes) <= 1024 * 1024, "SMOKE_RESPONSE_TOO_LARGE")
                data = json.loads(body_bytes)
        except (URLError, OSError, ValueError):
            raise GateError("HTTP_PROBE_FAILED") from None
        require(isinstance(data, dict), "UNEXPECTED_SMOKE_RESPONSE")
        return data

    def identity(self, origin: str, release_id: str, *, head: str | None = None) -> None:
        data = self.request(origin, "/health/ready" if head else "/health")
        require(data.get("release_id") == release_id, "RELEASE_IDENTITY_MISMATCH")
        if head:
            require(data.get("status") == "ready" and data.get("schema_version") == head, "CANDIDATE_NOT_READY")
        else:
            require(data.get("status") == "ok" and data.get("redis_status") == "ok", "PREVIOUS_SERVICE_UNAVAILABLE")
        policy = self.request(origin, "/localization/capabilities")
        require(policy.get("dynamic_english_mode") == "off" and policy.get("presentation_policy_version") == "en-original-v1",
                "DYNAMIC_TRANSLATION_NOT_DISABLED")

    def assets(self, origin: str, assets: dict[str, str]) -> None:
        client = build_opener(ProxyHandler({}), NoRedirect())
        for path, digest in assets.items():
            require(ASSET_PATH.fullmatch(path) and SHA256.fullmatch(digest), "INVALID_RELEASE_ASSET_PROBE")
            try:
                req = Request(origin + path, headers={"Cache-Control": "no-cache", "Accept-Encoding": "identity"})
                with client.open(req, timeout=10) as response:
                    body = response.read(8 * 1024 * 1024 + 1)
                    require(response.status == 200 and len(body) <= 8 * 1024 * 1024
                            and sha256(body).hexdigest() == digest, "RELEASE_ASSET_DIGEST_MISMATCH")
            except (URLError, OSError, ValueError):
                raise GateError("RELEASE_ASSET_UNAVAILABLE") from None

    def report_archive(self, origin: str, fixture: dict, digest: str, *, token: str) -> None:
        """GET one immutable registered PDF, never a download/indexing endpoint."""
        require(SHA256.fullmatch(digest) and re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", fixture['symbol'])
                and type(fixture['report_id']) is int and fixture['report_id'] > 0,
                "INVALID_REPORT_ARCHIVE_FIXTURE")
        path = f"/api/v1/stocks/CN/{fixture['symbol']}/reports/{fixture['report_id']}/pdf/{digest}.pdf"
        req = Request(origin + path, headers={"Authorization": f"Bearer {token}", "Cache-Control": "no-cache"})
        try:
            with self.client.open(req, timeout=20) as response:
                content = response.read(64 * 1024 * 1024 + 1)
                require(response.status == 200 and response.headers.get_content_type() == 'application/pdf'
                        and len(content) <= 64 * 1024 * 1024 and content.startswith(b'%PDF-')
                        and sha256(content).hexdigest() == digest, "REPORT_ARCHIVE_SMOKE_FAILED")
        except (URLError, OSError, ValueError):
            raise GateError("REPORT_ARCHIVE_SMOKE_FAILED") from None


@dataclass(frozen=True)
class SmokeResult:
    token: str
    session_id: str
    client_turn_id: str
    assistant_id: str
    answer_sha256: str
    payload_sha256: str
    report_request_id: str | None = None
    report_nonce: str | None = None


def authenticate(probe: Probe, manifest: Manifest) -> str:
    origin = manifest.candidate_url
    login = probe.request(origin, "/auth/google/config")
    require(login.get("enabled") is True and isinstance(login.get("nonce"), str)
            and isinstance(login.get("client_id"), str), "GOOGLE_LOGIN_NOT_READY")
    credential = run(
        [manifest.credential_hook], timeout=180, code="GOOGLE_CREDENTIAL_HOOK",
        env={**os.environ, "SMOKE_ORIGIN": origin, "SMOKE_GOOGLE_NONCE": login["nonce"],
             "SMOKE_GOOGLE_CLIENT_ID": login["client_id"],
             "RELEASE_VALIDATION_MODE": 'model-acceptance' if probe.allow_model_calls else 'deploy',
             "RELEASE_ALLOW_MODEL_CALLS": 'true' if probe.allow_model_calls else 'false'},
    )
    require(re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", credential)
            and len(credential) <= 12000, "INVALID_GOOGLE_CREDENTIAL")
    token = probe.request(origin, "/auth/google", body={"credential": credential}).get("access_token")
    require(isinstance(token, str) and token, "AUTHENTICATION_SMOKE_FAILED")
    account = probe.request(origin, "/auth/me", token=token)
    require(account.get("id") == manifest.smoke_user_id and account.get("is_active") is True
            and account.get("is_admin") is False, "UNEXPECTED_SMOKE_ACCOUNT")
    return token


def deployment_smoke(probe: Probe, manifest: Manifest) -> SmokeResult:
    """Authenticate and restore an existing answer; never create a chat turn."""
    require(not probe.allow_model_calls and manifest.replay_fixture, "DEPLOY_REPLAY_FIXTURE_REQUIRED")
    token = authenticate(probe, manifest)
    smoke = SmokeResult(token=token, **manifest.replay_fixture)
    replay_smoke(probe, manifest.candidate_url, smoke)
    if manifest.market_probes_required:
        panxiao_read_smoke(probe, manifest.candidate_url, token, watchlist_symbol=manifest.smoke_watchlist_symbol)
    return smoke


def auth_smoke(probe: Probe, manifest: Manifest) -> SmokeResult:
    """Full legacy/model acceptance; never use as a zero-model deployment probe."""
    require(probe.allow_model_calls is True, "MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED")
    origin = manifest.candidate_url
    token = authenticate(probe, manifest)
    if manifest.gemini_model:
        for path in ("/llm/test", "/llm/test-pro"):
            denied = probe.request(origin, path, token=token, body={"message": "release authorization check"}, expected_status=403)
            require(denied.get("detail") == "Admin access required", "DIAGNOSTIC_AUTHORIZATION_UNVERIFIED")
    translation_smoke(probe, origin, token)
    session = probe.request(origin, "/chat/sessions", body={"title": f"Release smoke {manifest.release_id}"}, token=token)
    session_id = str(UUID(session["session_id"]))
    key = str(uuid4())
    route = f"/chat/sessions/{session_id}"
    result = probe.request(origin, f"{route}/messages",
                           body={"content": "600519行情", "client_turn_id": key}, token=token, timeout=65)
    assistant_id = str(UUID(result["assistant_message_id"]))
    require(result.get("answer") and (result.get("metadata") or {}).get("evidence_available") is True,
            "SMOKE_EVIDENCE_REQUIRED")
    evidence = probe.request(origin, f"{route}/messages/{assistant_id}/evidence", token=token)
    payload = evidence.get("payload") or {}
    require(evidence.get("message_id") == assistant_id and payload.get("facts")
            and (payload.get("scope") or {}).get("symbol") == "600519", "SMOKE_EVIDENCE_REQUIRED")
    hashes = (evidence.get("answer_sha256"), evidence.get("payload_sha256"))
    require(all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes),
            "SMOKE_EVIDENCE_REQUIRED")
    smoke = SmokeResult(token, session_id, key, assistant_id, *hashes)
    replay_smoke(probe, origin, smoke)
    if manifest.market_probes_required:
        panxiao_smoke(probe, origin, smoke, watchlist_symbol=manifest.smoke_watchlist_symbol)
    report_enabled = probe.request(origin, "/health/ready").get("report_rag_enabled") is True
    if manifest.gemini_model:
        require(report_enabled, "GEMINI_REPORT_RAG_REQUIRED")
    if report_enabled:
        fixture = manifest.report_fixture
        require(fixture, "REPORT_SMOKE_FIXTURE_REQUIRED")
        nonce = uuid4().hex if manifest.gemini_model else None
        probe_options = {"smoke_nonce": nonce} if nonce else {}
        report = probe.request(
            origin, f"/stock/{fixture['symbol']}/report-chat", token=token, timeout=65,
            body={"report_id": fixture["report_id"], "question": fixture["question"], "use_memory": False,
                  "force_refresh": True}, **probe_options,
        )
        facts = report.get("report_facts") or []
        require(
            report.get("answer") and not report.get("error_code") and any(
                isinstance(fact, dict) and fact.get("ts_code") == fixture["symbol"] and fact.get("evidence")
                and all(isinstance(row, dict) and row.get("report_id") == fixture["report_id"]
                        for row in fact["evidence"])
                for fact in facts
            ), "REPORT_SMOKE_EVIDENCE_REQUIRED",
        )
        if nonce:
            request_id = report.get("request_id")
            validation = report.get("numeric_validation")
            require(isinstance(request_id, str) and re.fullmatch(r"[a-f0-9]{32}", request_id)
                    and isinstance(validation, dict) and validation.get("valid") is True
                    and isinstance(facts, list) and all(
                        isinstance(fact, dict) and fact.get("ts_code") == fixture["symbol"]
                        and fact.get("period_end") == fixture["period_end"]
                        and isinstance(fact.get("fact_id"), str) and SHA256.fullmatch(fact["fact_id"])
                        and isinstance(fact.get("evidence"), list) and fact["evidence"]
                        and all(isinstance(row, dict) and row.get("report_id") == fixture["report_id"]
                                and row.get("period_end") == fixture["period_end"] for row in fact["evidence"])
                        for fact in facts
                    ) and report.get("claim_ids") == [fact["fact_id"] for fact in facts], "GEMINI_REPORT_EVIDENCE_UNVERIFIED")
            smoke = replace(smoke, report_request_id=request_id, report_nonce=nonce)
    return smoke


def _market_date(raw: str) -> date:
    day = date.fromisoformat(raw)
    if raw != day.isoformat():
        raise ValueError("expected ISO market date")
    return day


def _index_trade_dates(index: dict, cutoff: datetime) -> set[date]:
    failure = "HOME_INDEX_SMOKE_FAILED"
    snapshot = index.get("snapshot")
    require(index.get("ts_code") == "000300.SH" and index.get("source") == "tushare"
            and isinstance(snapshot, dict) and type(snapshot.get("close")) in (int, float)
            and math.isfinite(snapshot["close"]) and snapshot["close"] > 0, failure)
    try:
        day = _market_date(snapshot["trade_date"])
        target = _market_date(index["latest_settled_trade_date"])
        previous_raw = index["previous_settled_trade_date"]
        previous = _market_date(previous_raw) if previous_raw is not None else None
        verified = datetime.fromisoformat(snapshot["verified_at"])
    except (KeyError, TypeError, ValueError):
        raise GateError(failure) from None
    local = cutoff.astimezone(SHANGHAI)
    today = local.date()
    trade_day, pending = index.get("today_is_trade_day"), index.get("today_close_pending")
    require(type(trade_day) is bool and type(pending) is bool, failure)
    require(today - INDEX_LOOKBACK <= day <= target <= today
            and (previous is None or today - INDEX_LOOKBACK <= previous < target)
            and (target == today) == (trade_day and local.time() >= MARKET_CLOSE)
            and verified.tzinfo is not None and datetime.combine(day, MARKET_CLOSE, SHANGHAI) <= verified <= cutoff,
            failure)
    require((target == today and day == previous) if pending else day == target, failure)
    return {target, today} if trade_day else {target}


def _check_home_watchlist(watchlist: object, symbol: str | None, allowed_dates: set[date], cutoff: datetime) -> None:
    failure = "HOME_WATCHLIST_SMOKE_FAILED"
    require(isinstance(watchlist, list) and 1 <= len(watchlist) <= 4, failure)
    quotes = {}
    for item in watchlist:
        require(isinstance(item, dict) and item.get("market") == "CN", failure)
        code = item.get("symbol")
        require(isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code) and code not in quotes, failure)
        quotes[code] = item
        if item.get("quote_status") == "failed":
            require(item.get("latest_price") is None and item.get("change_pct") is None
                    and item.get("data_state") == "unavailable", failure)
        else:
            require(item.get("quote_status") == "ok" and item.get("data_state") in ("snapshot", "delayed", "stale"), failure)

    quote = quotes.get(symbol, {})
    price = quote.get("latest_price")
    require(quote.get("quote_status") == "ok" and quote.get("data_state") in ("snapshot", "delayed")
            and quote.get("quote_stale") is False and quote.get("time_precision") == "timestamp"
            and isinstance(quote.get("quote_provider"), str) and quote["quote_provider"] in CN_QUOTE_PROVIDERS
            and type(price) in (int, float) and math.isfinite(price) and price > 0, failure)
    try:
        day = _market_date(quote["trade_date"])
        as_of = datetime.fromisoformat(quote["as_of"])
        observed = datetime.fromisoformat(quote["observed_at"])
    except (KeyError, TypeError, ValueError):
        raise GateError(failure) from None
    require(as_of.tzinfo is not None and observed.tzinfo is not None
            and day in allowed_dates and as_of.astimezone(SHANGHAI).date() == day
            and as_of <= observed <= cutoff, failure)


def panxiao_smoke(
    probe: Probe, origin: str, smoke: SmokeResult, *, watchlist_symbol: str | None, now: datetime | None = None,
) -> None:
    panxiao_read_smoke(probe, origin, smoke.token, watchlist_symbol=watchlist_symbol, now=now)
    route = f"/chat/sessions/{smoke.session_id}"
    for content, kind in (("688146 最新消息", "company_news"), ("半导体收盘榜", "industry_hot_stocks")):
        key = str(uuid4())
        response = probe.request(origin, f"{route}/messages", token=smoke.token, timeout=65,
                                 body={"content": content, "client_turn_id": key})
        identifier = response.get("assistant_message_id")
        require(isinstance(identifier, str) and (response.get("metadata") or {}).get("evidence_available") is True,
                "PANXIAO_SMOKE_EVIDENCE_MISSING")
        evidence = probe.request(origin, f"{route}/messages/{identifier}/evidence", token=smoke.token)
        payload = evidence.get("payload") or {}
        scope = payload.get("scope") or {}
        require(payload.get("kind") == kind and payload.get("records")
                and (scope.get("ts_code") == "688146.SH" if kind == "company_news"
                     else scope.get("ranking_kind") == "close" and scope.get("source") == "tushare_daily" and scope.get("batch_id")),
                "PANXIAO_SMOKE_EVIDENCE_INVALID")
        require(probe.request(origin, f"{route}/messages/{identifier}/evidence", token=smoke.token) == evidence,
                "PANXIAO_SMOKE_EVIDENCE_CHANGED")


def panxiao_read_smoke(
    probe: Probe, origin: str, token: str, *, watchlist_symbol: str | None, now: datetime | None = None,
) -> None:
    index = probe.request(origin, "/stocks/market-snapshot", token=token)
    allowed_dates = _index_trade_dates(index, now or datetime.now(timezone.utc))
    watchlist = probe.request(origin, "/watchlist/home", token=token).get("items")
    _check_home_watchlist(watchlist, watchlist_symbol, allowed_dates, now or datetime.now(timezone.utc))


def translation_smoke(probe: Probe, origin: str, token: str) -> None:
    result = probe.request(origin, "/localization/english", body={"texts": ["净利润同比下降 20%"]}, token=token)
    require(result.get("translations") == [None] and result.get("results") == [
        {"status": "failed", "text": None, "error_code": "TRANSLATION_DISABLED", "retryable": False},
    ], "TRANSLATION_SMOKE_FAILED")


def replay_smoke(probe: Probe, origin: str, smoke: SmokeResult) -> None:
    route = f"/chat/sessions/{smoke.session_id}"
    result = probe.request(origin, f"{route}/turns/{smoke.client_turn_id}", token=smoke.token)
    require(result.get("status") == "completed" and (result.get("result") or {}).get("assistant_message_id") == smoke.assistant_id,
            "TURN_REPLAY_SMOKE_FAILED")
    evidence = probe.request(origin, f"{route}/messages/{smoke.assistant_id}/evidence", token=smoke.token)
    require(evidence.get("answer_sha256") == smoke.answer_sha256 and evidence.get("payload_sha256") == smoke.payload_sha256,
            "EVIDENCE_REPLAY_SMOKE_FAILED")


class Release:
    def __init__(
        self, manifest: Manifest, manifest_path: Path, *, state_dir: Path = STATE_DIR,
        mode: str = "deploy", allow_model_calls: bool = False,
    ) -> None:
        require(mode in {"deploy", "model-acceptance"}, "INVALID_RELEASE_MODE")
        require((mode == "model-acceptance") == allow_model_calls, "MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED")
        self.mode = mode
        self.m = manifest
        self.manifest_path = manifest_path
        self.probe = Probe(allow_model_calls=allow_model_calls)
        self.journal = ReleaseJournal(state_dir, manifest.public_url)
        self.env = {
            **os.environ,
            "RELEASE_VALIDATION_MODE": mode,
            "RELEASE_ALLOW_MODEL_CALLS": 'true' if allow_model_calls else 'false',
            "RELEASE_APP_ENV": manifest.app_env,
            "RELEASE_ID": manifest.release_id,
            "RELEASE_BACKEND_IMAGE": manifest.backend_image,
            "RELEASE_COMMIT": manifest.commit,
            "RELEASE_FRONTEND_IMAGE": manifest.frontend_image,
            "RELEASE_CONFIG_FILE": manifest.config_file,
            "RELEASE_PRIVATE_PORT": str(manifest.private_port),
            "RELEASE_DEPENDENCY_NETWORK": manifest.dependency_network,
        }
        self.compose = ["docker", "compose", "-p", manifest.project, "-f", str(ROOT / "docker-compose.release.yml")]

    def command(self, args: list[str], code: str, timeout: int = 30) -> str:
        return run(self.compose + args, timeout=timeout, code=code, env=self.env)

    def probe_image(self, args: list[str], code: str) -> str:
        return self.command(["run", "--rm", "--no-deps", "-T", "candidate-api", "uv", "run", "python", "-m",
                             "app.core.release_readiness", *args], code)

    def migrate(self, name: str) -> None:
        try:
            self.command(["run", "--rm", "--no-deps", "-T", "--name", name, "candidate-api",
                          "uv", "run", "alembic", "upgrade", "head"], "MIGRATION_FAILED", self.m.migration_timeout)
        except (GateError, KeyboardInterrupt):
            # A timed-out Compose CLI can leave its one-shot container running.
            try:
                run(["docker", "rm", "-f", name], timeout=15, code="MIGRATION_CLEANUP_FAILED")
            except GateError:
                if run(["docker", "ps", "-a", "-q", "--filter", f"name=^/{name}$"],
                       timeout=10, code="MIGRATION_STATE_UNKNOWN"):
                    raise GateError("MIGRATION_STATE_UNKNOWN") from None
            raise

    def service_hashes(self) -> dict[str, str]:
        output = self.command(["config", "--hash", "*"], "CANDIDATE_CONFIG_UNAVAILABLE")
        hashes = dict(line.split() for line in output.splitlines())
        require(hashes.keys() == {"candidate-api", "frontend"} and all(map(SHA256.fullmatch, hashes.values())),
                "CANDIDATE_CONFIG_INVALID")
        return hashes

    def runtime_environment(self) -> dict[str, str]:
        config = json.loads(self.command(["config", "--format", "json"], "CANDIDATE_CONFIG_UNAVAILABLE"))
        environment = config["services"]["candidate-api"]["environment"]
        # Compose service hashes exclude values from env_file. Bind the resolved
        # environment without printing or persisting its credentials.
        return {key: value for key, value in environment.items() if value is not None}

    def fingerprint(self, hashes: dict[str, str], environment: dict[str, str]) -> str:
        manifest = asdict(self.m)
        # Explicit model mode may resume an old controller's paid-mode journal.
        # Default deployment mode must never reuse that journal's acceptance.
        for field in ('replay_fixture', 'report_archive_sha256'):
            if manifest[field] is None:
                manifest.pop(field)
        data = [manifest, hashes, environment]
        if self.mode == 'deploy':
            data.append('zero-model-deployment-v1')
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def check_model_configuration(self, environment: dict[str, str]) -> None:
        provider = environment.get("LLM_PROVIDER", "gemini").lower()
        if self.m.app_env == "production" or provider == "gemini" or self.m.gemini_model:
            require(self.m.gemini_model and self.m.report_fixture, "GEMINI_SMOKE_FIXTURE_REQUIRED")
            model = environment.get("GEMINI_MODEL", "gemini-3.8-flash")
            require(provider == "gemini" and model == self.m.gemini_model
                    and environment.get("REPORT_CHAT_MODEL_PROVIDER", "system") in {"system", "gemini"}
                    and (environment.get("REPORT_CHAT_MODEL") or model) == model
                    and environment.get("GEMINI_API_KEY", "").strip()
                    and environment.get("ENABLE_REPORT_CHAT_RATE_LIMIT", "true").lower() in {"true", "1", "yes", "on"}
                    and environment.get("ENABLE_REPORT_RAG", "false").lower() in {"true", "1", "yes", "on"},
                    "GEMINI_RUNTIME_CONFIG_MISMATCH")

    def verify_model_receipt(self, smoke: SmokeResult) -> None:
        require(self.mode == 'model-acceptance' and self.probe.allow_model_calls is True,
                "MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED")
        m = self.m
        if not m.gemini_model:
            return
        require(smoke.report_request_id and smoke.report_nonce and m.report_fixture, "GEMINI_COLD_CALL_RECEIPT_MISSING")
        result = self.command([
            "exec", "-T", "candidate-api", "/app/.venv/bin/python", "-m", "app.core.release_model_probe",
            "--request-id", smoke.report_request_id, "--nonce", smoke.report_nonce,
            "--report-id", str(m.report_fixture["report_id"]), "--model", m.gemini_model,
            "--commit", m.commit, "--image", m.backend_image, "--release-id", m.release_id,
        ], "GEMINI_COLD_CALL_UNVERIFIED", 12)
        require(result == "GEMINI_COLD_CALL_VERIFIED", "GEMINI_COLD_CALL_UNVERIFIED")

    def check_candidate_project(
        self, *, resume: bool, hashes: dict[str, str], environment: dict[str, str],
    ) -> None:
        m = self.m
        ids = run(["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={m.project}"],
                  timeout=10, code="CANDIDATE_PROJECT_UNAVAILABLE").splitlines()
        require(resume or not ids, "CANDIDATE_PROJECT_IN_USE")
        images = {"candidate-api": m.backend_image, "frontend": m.frontend_image}
        for identifier in ids:
            require(re.fullmatch(r"[a-f0-9]{12,64}", identifier), "CANDIDATE_CONTAINER_INVALID")
            raw = run(["docker", "inspect", "--format",
                       "{{json .Config.Labels}}{{println}}{{json .Config.Image}}{{println}}{{json .Config.Env}}",
                       identifier], timeout=10, code="CANDIDATE_CONTAINER_UNAVAILABLE")
            labels, image, values = map(json.loads, raw.splitlines())
            require(isinstance(labels, dict) and isinstance(values, list), "CANDIDATE_CONTAINER_MISMATCH")
            service = labels.get("com.docker.compose.service")
            require(service in images and labels.get("com.docker.compose.project") == m.project
                    and labels.get("com.docker.compose.oneoff", "").lower() == "false"
                    and labels.get("com.docker.compose.config-hash") == hashes[service]
                    and labels.get("org.opencontainers.image.revision") == m.commit
                    and image == images.pop(service), "CANDIDATE_CONTAINER_MISMATCH")
            if service == "candidate-api":
                actual = dict(value.split("=", 1) for value in values)
                require(all(actual.get(key) == value for key, value in environment.items()),
                        "CANDIDATE_CONTAINER_CONFIG_MISMATCH")

    def verify_images(self, project: str, expected: dict[str, str], commit: str) -> None:
        if project == self.m.project:
            identifiers = {service: self.command(["ps", "-q", service], "CANDIDATE_CONTAINER_MISSING")
                           for service in expected}
        else:
            identifiers = {service: run(
                ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                 "--filter", f"label=com.docker.compose.service={service}"],
                timeout=10, code="PREVIOUS_CONTAINER_MISSING",
            ) for service in expected}
        for service, image in expected.items():
            identifier = identifiers[service]
            require(re.fullmatch(r"[a-f0-9]{12,64}", identifier), "UNEXPECTED_CONTAINER_COUNT")
            observed = run(["docker", "inspect", "--format",
                            '{{.Config.Image}} {{index .Config.Labels "org.opencontainers.image.revision"}}', identifier],
                           timeout=10, code="IMAGE_IDENTITY_UNAVAILABLE")
            require(observed == f"{image} {commit}", "IMAGE_IDENTITY_MISMATCH")

    def switch(self, action: str) -> None:
        run([self.m.proxy_hook, action, str(self.manifest_path)], timeout=30,
            code=f"PROXY_{action.upper()}_FAILED", env=self.env)

    def public_release(self) -> str:
        """Identify the public upstream independently of application readiness."""
        m = self.m
        observed = set()
        for _ in range(3):
            try:
                data = self.probe.request(
                    m.public_url, f"/health?release_probe={uuid4().hex}", timeout=5, stateless=True,
                )
                release_id = data.get("release_id")
                observed.add(release_id if release_id in (m.previous_id, m.release_id) else None)
            except (Exception, KeyboardInterrupt):
                observed.add(None)
        if observed == {m.previous_id}:
            return "previous"
        if observed == {m.release_id}:
            return "candidate"
        return "unconfirmed"

    def rollback(self, state: ReleaseState, smoke: SmokeResult, failure: BaseException) -> None:
        def reason(exc: BaseException) -> str:
            return str(exc) if isinstance(exc, GateError) else type(exc).__name__

        hook = "ok"
        try:
            self.switch("rollback")
        except (Exception, KeyboardInterrupt) as exc:
            hook = reason(exc)

        traffic = self.public_release()
        readback = "not_verified"
        if traffic == "previous":
            try:
                self.probe.identity(self.m.public_url, self.m.previous_id)
                replay_smoke(self.probe, self.m.public_url, smoke)
                self.check_report_archive(self.m.public_url, smoke)
                self.check_assets(self.m.public_url)
                self.journal.write(replace(state, phase="schema_verified"))
                readback = "verified"
            except (Exception, KeyboardInterrupt) as exc:
                readback = reason(exc)
        outcome = "CANDIDATE_ROLLED_BACK" if readback == "verified" else "RELEASE_TRAFFIC_RECONCILIATION_REQUIRED"
        raise GateError(f"{outcome} original={reason(failure)} hook={hook} public={traffic} evidence={readback}") from None

    def deploy(self, *, resume: bool = False) -> None:
        m = self.m
        if self.mode == 'deploy':
            require(m.replay_fixture, 'DEPLOY_REPLAY_FIXTURE_REQUIRED')
            require(not m.report_fixture or m.report_archive_sha256, 'DEPLOY_REPORT_ARCHIVE_REQUIRED')
        state = self.journal.read()
        if resume:
            require(state is not None and state.phase != "released", "NO_RESUMABLE_RELEASE")
            require(state.validation_mode == self.mode, 'RELEASE_RESUME_VALIDATION_MODE_MISMATCH')
        elif state is not None:
            require(state.phase == "released", "RELEASE_STATE_REQUIRES_RESUME")
            require(state.release_id == m.previous_id, "RELEASE_PREVIOUS_ID_MISMATCH")
        hashes = self.service_hashes()
        environment = self.runtime_environment()
        fingerprint = self.fingerprint(hashes, environment)
        if resume:
            require(state.release_id == m.release_id and state.fingerprint == fingerprint,
                    "RELEASE_RESUME_MANIFEST_MISMATCH")
        self.check_model_configuration(environment)
        if resume:
            traffic = self.public_release()
            require(traffic == "previous", f"RELEASE_TRAFFIC_RECONCILIATION_REQUIRED public={traffic}")

        run([m.preflight_hook, str(self.manifest_path)], timeout=60, code="RECOVERY_PREFLIGHT_FAILED", env=self.env)
        self.verify_images(m.previous_project, {m.previous_backend_service: m.previous_backend_image,
                                               "frontend": m.previous_frontend_image},
                           m.previous_commit)
        self.probe.identity(m.public_url, m.previous_id)
        self.probe.identity(m.previous_url, m.previous_id)
        self.check_candidate_project(resume=resume, hashes=hashes, environment=environment)
        self.command(["pull"], "PINNED_IMAGE_PULL_FAILED", 180)
        for image in (m.backend_image, m.frontend_image):
            revision = run(["docker", "image", "inspect", "--format",
                            '{{index .Config.Labels "org.opencontainers.image.revision"}}', image],
                           timeout=10, code="IMAGE_IDENTITY_UNAVAILABLE")
            require(revision == m.commit, "IMAGE_IDENTITY_MISMATCH")
        require(self.probe_image(["head"], "CANDIDATE_HEAD_UNAVAILABLE") == m.expected_head, "IMAGE_SCHEMA_VERSION_MISMATCH")
        if resume:
            active = run(["docker", "ps", "-a", "-q", "--filter", f"name=^/{state.migration}$"],
                         timeout=10, code="MIGRATION_STATE_UNKNOWN")
            require(not active, "MIGRATION_CONTAINER_STILL_PRESENT")
            # A missing acknowledgement is indistinguishable from a completed migration
            # until the candidate verifies the committed head and its schema.
            try:
                self.probe_image(["after", m.expected_head], "RESUME_SCHEMA_INVALID")
            except GateError as schema_error:
                if state.phase != "migration_pending" or m.previous_head == m.expected_head:
                    raise
                try:
                    self.probe_image(["before", m.previous_head], "RESUME_ORIGINAL_SCHEMA_UNVERIFIED")
                except GateError:
                    raise schema_error from None
                # Only a proven original head with no outstanding migration may retry.
                state = replace(state, migration=f"ta-migration-{uuid4().hex}")
                self.journal.write(state)
                self.migrate(state.migration)
                self.probe_image(["after", m.expected_head], "MIGRATED_SCHEMA_INVALID")
        else:
            self.probe_image(["before", m.previous_head], "DATABASE_PREFLIGHT_FAILED")
            state = ReleaseState(fingerprint, m.release_id, f"ta-migration-{uuid4().hex}", validation_mode=self.mode)
            self.journal.write(state)
            if m.previous_head != m.expected_head:
                self.migrate(state.migration)
            self.probe_image(["after", m.expected_head], "MIGRATED_SCHEMA_INVALID")
        state = replace(state, phase="schema_verified")
        self.journal.write(state)
        print("Migration and schema checks passed" if m.previous_head != m.expected_head
              else "Schema verified; no migration required", flush=True)
        self.command(["up", "-d", "--no-build", "--no-recreate", "--pull", "never", "--wait", "--wait-timeout", "100", "candidate-api", "frontend"],
                     "PRIVATE_CANDIDATE_START_FAILED", 115)
        self.verify_images(m.project, {"candidate-api": m.backend_image, "frontend": m.frontend_image}, m.commit)
        self.probe.identity(f"http://127.0.0.1:{m.private_port}", m.release_id, head=m.expected_head)
        self.probe.identity(m.candidate_url, m.release_id, head=m.expected_head)
        self.check_assets(m.candidate_url)
        self.check_assets(m.previous_url)
        if self.mode == 'model-acceptance':
            smoke = auth_smoke(self.probe, m)
            self.verify_model_receipt(smoke)
        else:
            smoke = deployment_smoke(self.probe, m)
            self.check_report_archive(m.candidate_url, smoke)
        # Prove the rollback target can read newly committed data after the migration.
        self.probe.identity(m.previous_url, m.previous_id)
        replay_smoke(self.probe, m.previous_url, smoke)
        if self.mode == 'model-acceptance':
            translation_smoke(self.probe, m.previous_url, smoke.token)
        else:
            self.check_report_archive(m.previous_url, smoke)
        self.probe.identity(m.public_url, m.previous_id)
        if m.previous_assets:
            self.probe.assets(m.public_url, m.previous_assets)
        print("Private candidate and rollback target checks passed", flush=True)
        state = replace(state, phase="traffic_pending")
        self.journal.write(state)
        try:
            self.switch("switch")
            self.check_assets(m.public_url)
            self.check_report_archive(m.public_url, smoke)
            until = time.monotonic() + m.observe_seconds
            while True:
                self.probe.identity(m.public_url, m.release_id, head=m.expected_head)
                replay_smoke(self.probe, m.public_url, smoke)
                if time.monotonic() >= until:
                    break
                time.sleep(1)
            self.journal.write(replace(state, phase="released"))
        except (Exception, KeyboardInterrupt) as exc:
            self.rollback(state, smoke, exc)

    def accept_model(self) -> dict[str, str | None]:
        """Validate the already deployed candidate, without migration/cutover.

        This may consume model quota and commit smoke conversations. It neither
        publishes full reports nor substitutes for their seven-question reviews.
        An uncertain outcome is returned as failure, never retried here.
        """
        require(self.mode == 'model-acceptance' and self.probe.allow_model_calls is True,
                'MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED')
        m = self.m
        require(m.gemini_model and m.report_fixture, 'GEMINI_SMOKE_FIXTURE_REQUIRED')
        self.check_model_configuration(self.runtime_environment())
        self.verify_images(m.project, {'candidate-api': m.backend_image, 'frontend': m.frontend_image}, m.commit)
        self.probe.identity(m.candidate_url, m.release_id, head=m.expected_head)
        self.probe.identity(m.public_url, m.release_id, head=m.expected_head)
        self.check_assets(m.candidate_url)
        self.check_assets(m.public_url)
        smoke = auth_smoke(self.probe, m)
        self.verify_model_receipt(smoke)
        replay_smoke(self.probe, m.public_url, smoke)
        return {'scope': 'model_smoke_only_not_full_report_publication', 'release_id': m.release_id,
                'commit': m.commit, 'backend_image': m.backend_image, 'model': m.gemini_model,
                'report_request_id': smoke.report_request_id, 'status': 'passed'}

    def check_assets(self, origin: str) -> None:
        assets = {**(self.m.previous_assets or {}), **(self.m.candidate_assets or {})}
        if assets:
            self.probe.assets(origin, assets)

    def check_report_archive(self, origin: str, smoke: SmokeResult) -> None:
        if self.mode == 'deploy' and self.m.report_fixture:
            self.probe.report_archive(origin, self.m.report_fixture, self.m.report_archive_sha256, token=smoke.token)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('deploy', 'model-acceptance'), default='deploy',
                        help='deploy performs no generation; model-acceptance may spend tokens')
    parser.add_argument('--allow-model-calls', action='store_true',
                        help='explicit opt-in for model-acceptance; does not grant budget authorization')
    parser.add_argument("--resume", action="store_true", help="resume a recorded release with the same manifest")
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        require((args.mode == 'model-acceptance') == args.allow_model_calls,
                'MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED')
        require(args.mode != 'model-acceptance' or not args.resume, 'MODEL_ACCEPTANCE_CANNOT_RESUME_DEPLOYMENT')
        path = args.manifest.resolve(strict=True)
        manifest = Manifest(**json.loads(path.read_text()))
        manifest.validate()
        # Serialize all release targets on this deployment controller.
        lock_path = Path("/var/lock/tradingagents-release.lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            info = os.fstat(lock.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid(), "INVALID_RELEASE_LOCK")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise GateError("RELEASE_IN_PROGRESS") from None
            release = Release(manifest, path, mode=args.mode, allow_model_calls=args.allow_model_calls)
            if args.mode == 'deploy':
                release.deploy(resume=args.resume)
            else:
                print(json.dumps(release.accept_model(), ensure_ascii=False))
    except GateError as exc:
        print(f"Release blocked ({exc})", file=sys.stderr)
        return 1
    except (KeyError, OSError, TypeError, ValueError):
        print("Release blocked (INVALID_RELEASE_INPUT_OR_RESPONSE)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Release interrupted", file=sys.stderr)
        return 1
    print('Code deployment checks passed; model acceptance NOT EXECUTED' if args.mode == 'deploy'
          else 'Model smoke checks passed; full-report publication NOT EXECUTED')
    return 0


if __name__ == "__main__":
    def interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    raise SystemExit(main())
