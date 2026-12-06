"""Fault injection around the release controller's real decision path."""
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
from pathlib import Path
import sys
from unittest.mock import Mock
from uuid import uuid4

import pytest

_SPEC = spec_from_file_location("release_gate", Path(__file__).resolve().parents[2] / "scripts" / "release_gate.py")
gate = module_from_spec(_SPEC)
sys.modules[_SPEC.name] = gate
_SPEC.loader.exec_module(gate)


def test_release_asset_probe_rejects_a_different_asset_at_same_path(monkeypatch):
    asset = BytesIO(b'old-tab entry point')
    asset.status = 200
    opener = Mock()
    opener.open.return_value = asset
    monkeypatch.setattr(gate, 'build_opener', Mock(return_value=opener))
    path = '/assets/ChatCopilotView-BhPpB4c-.js'
    with pytest.raises(gate.GateError, match='RELEASE_ASSET_DIGEST_MISMATCH'):
        gate.Probe().assets('https://public.example.test', {path: '1' * 64})
    assert opener.open.call_args.args[0].full_url == 'https://public.example.test' + path


@pytest.fixture
def panxiao_fixture():
    now = datetime.fromisoformat('2026-11-10T16:05:00+08:00')
    index = {
        'ts_code': '000300.SH', 'source': 'tushare', 'latest_settled_trade_date': '2026-11-10',
        'previous_settled_trade_date': '2026-11-09', 'today_is_trade_day': True, 'today_close_pending': False,
        'snapshot': {'trade_date': '2026-11-10', 'verified_at': '2026-11-10T16:01:00+08:00', 'close': 3500},
    }
    quote = {
        'market': 'CN', 'symbol': '000001', 'latest_price': 12.34, 'change_pct': -1.25,
        'quote_status': 'ok', 'quote_provider': 'sina', 'quote_stale': False, 'data_state': 'snapshot',
        'trade_date': '2026-11-10', 'time_precision': 'timestamp', 'as_of': '2026-11-10T15:00:00+08:00',
        'observed_at': '2026-11-10T16:02:00+08:00',
    }
    return now, index, quote


def run_panxiao_fixture(probe, now):
    smoke = gate.SmokeResult('token', 'session', 'client', 'assistant', 'answer', 'payload')
    gate.panxiao_smoke(probe, 'https://candidate.example.test', smoke, watchlist_symbol='000001', now=now)


@pytest.mark.parametrize('clock,market_updates,snapshot_day,verified_at', [
    ('2026-11-10T16:05:00+08:00', {}, '2099-11-10', '2099-11-10T16:00:00+08:00'),
    ('2026-11-10T16:05:00+08:00', {}, '2026-11-10', '2026-11-10T16:06:00+08:00'),
    ('2026-11-10T16:05:00+08:00', {}, '2026-11-10', '2026-11-10T14:59:59+08:00'),
    ('2026-11-10T14:58:00+08:00', {}, '2026-11-10', '2026-11-10T14:57:00+08:00'),
    ('2026-11-10T16:05:00+08:00', {}, '2026-11-09', '2026-11-09T16:00:00+08:00'),
    ('2026-11-10T16:05:00+08:00', {'today_close_pending': True}, '2026-11-06', '2026-11-06T16:00:00+08:00'),
    ('2026-11-10T16:05:00+08:00', {'today_is_trade_day': None}, '2026-11-10', '2026-11-10T16:01:00+08:00'),
])
def test_panxiao_smoke_rejects_unverified_index_day(panxiao_fixture, clock, market_updates, snapshot_day, verified_at):
    _, index, _ = panxiao_fixture
    index.update(market_updates)
    index['snapshot'].update(trade_date=snapshot_day, verified_at=verified_at)
    probe = Mock()
    probe.request.side_effect = [index]
    with pytest.raises(gate.GateError, match='HOME_INDEX_SMOKE_FAILED'):
        run_panxiao_fixture(probe, datetime.fromisoformat(clock))
    assert probe.request.call_count == 1


@pytest.mark.parametrize('quote_updates', [
    {'quote_status': 'failed', 'data_state': 'unavailable', 'latest_price': None, 'change_pct': None},
    {'quote_provider': 'kline_proxy'},
    {'quote_provider': None},
    {'as_of': None},
    {'as_of': '2026-11-10T16:06:00+08:00', 'observed_at': '2026-11-10T16:07:00+08:00'},
    {'observed_at': '2026-11-10T16:06:00+08:00'},
    {'as_of': '2026-11-09T15:00:00+08:00', 'trade_date': '2026-11-09'},
    {'as_of': '2026-11-10', 'time_precision': 'date'},
    {'quote_stale': True, 'data_state': 'stale'},
    {'latest_price': float('nan')},
    {'symbol': '600519'},
])
def test_panxiao_smoke_rejects_unverified_fixture_quote(panxiao_fixture, quote_updates):
    now, index, quote = panxiao_fixture
    quote.update(quote_updates)
    probe = Mock()
    probe.request.side_effect = [index, {'items': [quote]}]
    with pytest.raises(gate.GateError, match='HOME_WATCHLIST_SMOKE_FAILED'):
        run_panxiao_fixture(probe, now)
    assert probe.request.call_count == 2


@pytest.mark.parametrize('scenario', ['current_close', 'close_pending', 'before_close', 'non_trading_day'])
def test_panxiao_smoke_accepts_calendar_and_a_healthy_quote_with_an_explicit_failed_row(panxiao_fixture, scenario):
    now, index, quote = panxiao_fixture
    if scenario == 'close_pending':
        index['today_close_pending'] = True
    elif scenario == 'before_close':
        now = datetime.fromisoformat('2026-11-10T14:30:00+08:00')
        index.update(latest_settled_trade_date='2026-11-09', previous_settled_trade_date='2026-11-06')
        quote.update(as_of='2026-11-10T14:29:00+08:00', observed_at='2026-11-10T14:29:01+08:00')
    elif scenario == 'non_trading_day':
        now = datetime.fromisoformat('2026-11-14T17:00:00+08:00')
        index.update(today_is_trade_day=False, latest_settled_trade_date='2026-11-13', previous_settled_trade_date='2026-11-12')
        index['snapshot'].update(trade_date='2026-11-13', verified_at='2026-11-13T16:00:00+08:00')
        quote.update(trade_date='2026-11-13', as_of='2026-11-13T15:00:00+08:00', observed_at='2026-11-13T15:00:01+08:00')
    if scenario in ('close_pending', 'before_close'):
        index['snapshot'].update(trade_date='2026-11-09', verified_at='2026-11-09T16:00:00+08:00')
    probe = Mock()
    official = {'payload': {'kind': 'company_news', 'records': ['official'], 'scope': {'ts_code': '688146.SH'}}}
    close = {'payload': {'kind': 'industry_hot_stocks', 'records': ['close'],
                         'scope': {'ranking_kind': 'close', 'source': 'tushare_daily', 'batch_id': 'batch'}}}
    reply = {'assistant_message_id': 'message', 'metadata': {'evidence_available': True}}
    probe.request.side_effect = [index, {'items': [quote, {'market': 'CN', 'symbol': '600519', 'quote_status': 'failed',
                                                          'data_state': 'unavailable', 'latest_price': None}]},
                                 reply, official, official, reply, close, close]
    run_panxiao_fixture(probe, now)
    assert probe.request.call_count == 8


def test_panxiao_smoke_rejects_quote_evidence_in_place_of_official_news(panxiao_fixture):
    now, index, quote = panxiao_fixture
    probe = Mock()
    probe.request.side_effect = [index, {'items': [quote]},
        {'assistant_message_id': 'wrong-evidence', 'metadata': {'evidence_available': True}},
        {'payload': {'kind': 'stock_eod', 'records': [{'ts_code': '688146.SH'}]}},
    ]
    with pytest.raises(gate.GateError, match='PANXIAO_SMOKE_EVIDENCE_INVALID'):
        run_panxiao_fixture(probe, now)


@pytest.fixture
def candidate(tmp_path):
    manifest = gate.Manifest(
        app_env="staging", release_id="candidate", previous_id="old", commit="a" * 40, previous_commit="b" * 40,
        backend_image="example.test/backend@sha256:" + "1" * 64,
        frontend_image="example.test/frontend@sha256:" + "2" * 64,
        previous_backend_image="example.test/backend@sha256:" + "3" * 64,
        previous_frontend_image="example.test/frontend@sha256:" + "4" * 64,
        expected_head="v0w1x2y3z4a5", previous_head="u9v0w1x2y3z4", project="candidate",
        previous_project="old", dependency_network="isolated-data", private_port=18418,
        candidate_url="https://candidate.example.test", previous_url="https://old.example.test",
        public_url="https://public.example.test", config_file=str(tmp_path / "env"),
        preflight_hook="/test/recovery", credential_hook="/test/google", proxy_hook="/test/proxy",
        smoke_user_id=str(uuid4()),
    )
    release = gate.Release(manifest, tmp_path / "manifest.json", state_dir=tmp_path / "state",
                           mode="model-acceptance", allow_model_calls=True)
    release.service_hashes = Mock(return_value={"candidate-api": "a" * 64, "frontend": "b" * 64})
    release.runtime_environment = Mock(return_value={"DATABASE_URL": "fixture-db", "DEPLOYMENT_RELEASE_ID": "candidate",
                                                     "LLM_PROVIDER": "deepseek"})
    return release


@pytest.mark.parametrize(("fault", "expected", "started"), [
    ("migration_exit", "MIGRATION_FAILED_EXIT_42", False),
    ("migration_timeout", "MIGRATION_FAILED_TIMEOUT", False),
    ("pre_version", "DATABASE_PREFLIGHT_FAILED_EXIT_1", False),
    ("post_version", "MIGRATED_SCHEMA_INVALID_EXIT_1", False),
    ("image_head", "IMAGE_SCHEMA_VERSION_MISMATCH", False),
    ("degraded", "CANDIDATE_NOT_READY", True),
    ("auth_failed", "AUTHENTICATION_SMOKE_FAILED", True),
])
def test_failures_leave_old_traffic_in_place(monkeypatch, candidate, fault, expected, started):
    commands = []
    m = candidate.m

    def run(args, *, code, **kwargs):
        commands.append((code, args))
        failures = {
            "migration_exit": "MIGRATION_FAILED_EXIT_42",
            "migration_timeout": "MIGRATION_FAILED_TIMEOUT",
            "pre_version": "DATABASE_PREFLIGHT_FAILED_EXIT_1",
            "post_version": "MIGRATED_SCHEMA_INVALID_EXIT_1",
        }
        failure = failures.get(fault)
        if failure and failure.startswith(code):
            raise gate.GateError(failure)
        if code == "IMAGE_IDENTITY_UNAVAILABLE":
            return m.commit
        if code == "CANDIDATE_HEAD_UNAVAILABLE":
            return "wrong_head" if fault == "image_head" else m.expected_head
        return ""

    monkeypatch.setattr(gate, "run", run)
    candidate.verify_images = Mock()
    smoke = Mock(side_effect=gate.GateError("AUTHENTICATION_SMOKE_FAILED"))
    monkeypatch.setattr(gate, "auth_smoke", smoke)

    def http(origin, path):
        if path == "/localization/capabilities":
            return {"dynamic_english_mode": "off", "presentation_policy_version": "en-original-v1"}
        if origin in {m.public_url, m.previous_url}:
            return {"release_id": m.previous_id, "status": "ok", "redis_status": "ok"}
        return {"release_id": m.release_id, "schema_version": m.expected_head,
                "status": "degraded" if fault == "degraded" else "ready"}

    candidate.probe.request = Mock(side_effect=http)
    with pytest.raises(gate.GateError, match=expected):
        candidate.deploy()
    assert any(code == "PRIVATE_CANDIDATE_START_FAILED" for code, _ in commands) is started
    assert not any(code.startswith("PROXY_") for code, _ in commands)
    assert not any("down" in args or "stop" in args for _, args in commands)
    if fault == "migration_timeout":
        assert any(args[:3] == ["docker", "rm", "-f"] and args[-1].startswith("ta-migration-")
                   for _, args in commands)
    assert smoke.called is (fault == "auth_failed")


@pytest.mark.parametrize(("failure", "traffic"), [
    (None, "candidate"),
    ("healthy_rollback", "previous"),
    ("hook_error_after_switch", "previous"),
    ("hook_timeout_candidate", "candidate"),
    ("mixed_public", "unconfirmed"),
    ("public_unavailable", "unconfirmed"),
    ("old_without_evidence", "previous"),
])
def test_cutover_and_rollback_check_public_independently(monkeypatch, candidate, failure, traffic):
    m = candidate.m
    events = []
    active = m.previous_id

    def run(args, *, code, **kwargs):
        nonlocal active
        events.append(code)
        if code == "IMAGE_IDENTITY_UNAVAILABLE":
            return m.commit
        if code == "CANDIDATE_HEAD_UNAVAILABLE":
            return m.expected_head
        if code == "PROXY_SWITCH_FAILED":
            active = m.release_id
        if code == "PROXY_ROLLBACK_FAILED":
            if traffic == "previous":
                active = m.previous_id
            if failure == "hook_error_after_switch":
                raise gate.GateError("PROXY_ROLLBACK_FAILED_EXIT_42")
            if failure in {"hook_timeout_candidate", "mixed_public", "public_unavailable"}:
                raise gate.GateError("PROXY_ROLLBACK_FAILED_TIMEOUT")
        assert "downgrade" not in args and "down" not in args
        return ""

    def identity(origin, release_id, *, head=None):
        events.append(("identity", origin, release_id))
        if origin == m.public_url:
            assert active == release_id
            if failure and active == m.release_id:
                raise gate.GateError("PROBE_FAILED")

    def public_request(origin, path, *, timeout, stateless):
        assert origin == m.public_url and path.startswith("/health?release_probe=") and timeout == 5 and stateless
        events.append("public_sample")
        if failure == "public_unavailable":
            raise gate.GateError("HTTP_PROBE_FAILED")
        if failure == "mixed_public" and events.count("public_sample") == 2:
            return {"release_id": m.previous_id}
        return {"release_id": active, "status": "degraded"}

    def authenticate(probe, manifest):
        events.append("authenticated")
        return smoke

    def replay(probe, origin, result):
        assert result is smoke
        events.append(("evidence", origin, active))
        if failure == "old_without_evidence" and origin == m.public_url:
            raise gate.GateError("EVIDENCE_REPLAY_SMOKE_FAILED")

    smoke = gate.SmokeResult("private", "session", "turn", "assistant", "a", "b")
    monkeypatch.setattr(gate, "run", run)
    monkeypatch.setattr(gate, "auth_smoke", authenticate)
    monkeypatch.setattr(gate, "replay_smoke", replay)
    monkeypatch.setattr(gate, "translation_smoke", Mock())
    monkeypatch.setattr(gate.time, "monotonic", Mock(side_effect=[0, m.observe_seconds]))
    candidate.verify_images = Mock()
    candidate.probe.identity = Mock(side_effect=identity)
    candidate.probe.request = Mock(side_effect=public_request)
    if failure:
        verified = traffic == "previous" and failure != "old_without_evidence"
        expected = "CANDIDATE_ROLLED_BACK" if verified else "RELEASE_TRAFFIC_RECONCILIATION_REQUIRED"
        with pytest.raises(gate.GateError, match=expected) as error:
            candidate.deploy()
        assert f"public={traffic}" in str(error.value) and "original=PROBE_FAILED" in str(error.value)
        assert candidate.probe.request.call_count == 3
        assert events.index("PROXY_ROLLBACK_FAILED") < events.index("public_sample")
        assert candidate.journal.read().phase == ("schema_verified" if verified else "traffic_pending")
        if failure.startswith("hook_"):
            assert "hook=PROXY_ROLLBACK_FAILED" in str(error.value)
        if traffic == "previous":
            assert events[-1] == ("evidence", m.public_url, m.previous_id)
        else:
            with pytest.raises(gate.GateError, match="RELEASE_STATE_REQUIRES_RESUME"):
                candidate.deploy()
    else:
        candidate.deploy()
        assert active == m.release_id
        assert candidate.journal.read().phase == "released"
        assert events[-1] == ("evidence", m.public_url, active)
    assert events.index("MIGRATION_FAILED") < events.index("MIGRATED_SCHEMA_INVALID")
    assert events.index("MIGRATED_SCHEMA_INVALID") < events.index("PRIVATE_CANDIDATE_START_FAILED")
    assert events.index("authenticated") < events.index(("evidence", m.previous_url, m.previous_id))
    assert events.index(("evidence", m.previous_url, m.previous_id)) < events.index("PROXY_SWITCH_FAILED")


@pytest.mark.parametrize("fault", [None, "wrong_report", "wrong_period", "rag_disabled", "diagnostic_open"])
def test_auth_smoke_checks_exact_account_round_trip_and_report_evidence(monkeypatch, candidate, fault):
    from dataclasses import replace

    m = replace(candidate.m, gemini_model="gemini-3.8-flash", report_fixture={
        "symbol": "600519.SH", "report_id": 42, "question": "2025年半年报ROE", "period_end": "2025-06-30",
    })
    sid, aid = str(uuid4()), str(uuid4())
    key = None
    report_nonce = None
    request_id = uuid4().hex

    def call(origin, path, *, body=None, token=None, **kwargs):
        nonlocal key, report_nonce
        assert origin == m.candidate_url
        if path == "/auth/google/config":
            return {"enabled": True, "client_id": "fixture", "nonce": "challenge"}
        if path == "/auth/google":
            assert body == {"credential": "signed.google.token"}
            return {"access_token": "verified"}
        if path == "/health/ready":
            return {"report_rag_enabled": fault != "rag_disabled"}
        assert token == "verified"
        if path == "/auth/me":
            return {"id": m.smoke_user_id, "is_active": True, "is_admin": False}
        if path in {"/llm/test", "/llm/test-pro"}:
            assert kwargs["expected_status"] == 403
            return {} if fault == "diagnostic_open" else {"detail": "Admin access required"}
        if path == "/localization/english":
            return {"translations": [None], "results": [
                {"status": "failed", "text": None, "error_code": "TRANSLATION_DISABLED", "retryable": False},
            ]}
        if path == "/chat/sessions":
            return {"session_id": sid}
        if path == f"/chat/sessions/{sid}/messages":
            assert body["content"] == "600519行情"
            key = body["client_turn_id"]
            return {"assistant_message_id": aid, "answer": "quote", "metadata": {"evidence_available": True}}
        if path == f"/chat/sessions/{sid}/turns/{key}":
            return {"status": "completed", "result": {"assistant_message_id": aid}}
        if path == f"/chat/sessions/{sid}/messages/{aid}/evidence":
            return {"message_id": aid, "answer_sha256": "a" * 64, "payload_sha256": "b" * 64,
                    "payload": {"scope": {"symbol": "600519"}, "facts": [{"value": "1.00"}]}}
        assert path == "/stock/600519.SH/report-chat" and body["report_id"] == 42
        assert body["force_refresh"] is True and body["use_memory"] is False
        assert gate.re.fullmatch(r"[a-f0-9]{32}", kwargs["smoke_nonce"])
        report_nonce = kwargs["smoke_nonce"]
        return {"answer": "ROE", "request_id": request_id, "claim_ids": ["a" * 64],
                "numeric_validation": {"valid": True}, "report_facts": [{
                    "fact_id": "a" * 64, "ts_code": "600519.SH",
                    "period_end": "2025-03-31" if fault == "wrong_period" else "2025-06-30",
                    "evidence": [{"report_id": 43 if fault == "wrong_report" else 42, "period_end": "2025-06-30"}],
                }]}

    def credential(args, *, env, **kwargs):
        assert args == [m.credential_hook]
        assert env["SMOKE_GOOGLE_NONCE"] == "challenge"
        return "signed.google.token"

    candidate.probe.request = Mock(side_effect=call)
    monkeypatch.setattr(gate, "run", credential)
    expected = {"wrong_report": "REPORT_SMOKE_EVIDENCE_REQUIRED", "wrong_period": "GEMINI_REPORT_EVIDENCE_UNVERIFIED",
                "rag_disabled": "GEMINI_REPORT_RAG_REQUIRED", "diagnostic_open": "DIAGNOSTIC_AUTHORIZATION_UNVERIFIED"}
    if fault:
        with pytest.raises(gate.GateError, match=expected[fault]):
            gate.auth_smoke(candidate.probe, m)
    else:
        smoke = gate.auth_smoke(candidate.probe, m)
        assert (smoke.assistant_id, smoke.report_request_id, smoke.report_nonce) == (aid, request_id, report_nonce)


def test_gemini_release_requires_config_and_exact_receipt(candidate):
    from dataclasses import replace

    with pytest.raises(gate.GateError, match="GEMINI_SMOKE_FIXTURE_REQUIRED"):
        candidate.check_model_configuration({"LLM_PROVIDER": "gemini"})
    candidate.m = replace(candidate.m, gemini_model="gemini-3.8-flash", report_fixture={"report_id": 42})
    with pytest.raises(gate.GateError, match="GEMINI_RUNTIME_CONFIG_MISMATCH"):
        candidate.check_model_configuration({"LLM_PROVIDER": "gemini", "ENABLE_REPORT_RAG": "false"})
    env = {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "fixture", "ENABLE_REPORT_RAG": "true"}
    with pytest.raises(gate.GateError, match="GEMINI_RUNTIME_CONFIG_MISMATCH"):
        candidate.check_model_configuration({**env, "ENABLE_REPORT_CHAT_RATE_LIMIT": "false"})
    candidate.check_model_configuration(env)
    smoke = gate.SmokeResult("token", "session", "key", "answer", "hash", "payload", uuid4().hex, uuid4().hex)
    candidate.command = Mock(return_value="GEMINI_COLD_CALL_UNVERIFIED")
    with pytest.raises(gate.GateError, match="GEMINI_COLD_CALL_UNVERIFIED"):
        candidate.verify_model_receipt(smoke)
    command = candidate.command.call_args.args[0]
    assert command[:3] == ["exec", "-T", "candidate-api"]
    assert all(arg in command for arg in (candidate.m.commit, candidate.m.backend_image, smoke.report_nonce, smoke.report_request_id))


@pytest.mark.parametrize("failure", ["candidate_start", "authentication", "migration_reply_lost"])
def test_resume_same_manifest_after_commit_with_one_migration(monkeypatch, candidate, failure):
    m = candidate.m
    state_dir = candidate.journal.directory
    images = {"candidate-api": m.backend_image, "frontend": m.frontend_image}
    names = {"a" * 12: "candidate-api", "b" * 12: "frontend"}
    hashes = candidate.service_hashes.return_value
    head = m.previous_head
    containers = []
    calls = []
    retrying = False

    def run(args, *, code, **kwargs):
        nonlocal head, containers
        calls.append((code, args))
        if code == "IMAGE_IDENTITY_UNAVAILABLE":
            return m.commit
        if code == "CANDIDATE_HEAD_UNAVAILABLE":
            return m.expected_head
        if code == "DATABASE_PREFLIGHT_FAILED":
            assert head == m.previous_head and args[-1] == head
        if code == "MIGRATION_FAILED":
            head = m.expected_head
            if failure == "migration_reply_lost":
                raise gate.GateError("MIGRATION_FAILED_TIMEOUT")
        if code in {"MIGRATED_SCHEMA_INVALID", "RESUME_SCHEMA_INVALID"}:
            assert head == m.expected_head and args[-1] == head
        if code == "CANDIDATE_PROJECT_UNAVAILABLE":
            return "\n".join(containers)
        if code == "CANDIDATE_CONTAINER_UNAVAILABLE":
            service = names[args[-1]]
            labels = {
                "com.docker.compose.project": m.project, "com.docker.compose.service": service,
                "com.docker.compose.oneoff": "False", "com.docker.compose.config-hash": hashes[service],
                "org.opencontainers.image.revision": m.commit,
            }
            env = [f"{key}={value}" for key, value in candidate.runtime_environment.return_value.items()]
            return "\n".join(map(json.dumps, (labels, images[service], env)))
        if code == "PRIVATE_CANDIDATE_START_FAILED":
            assert "--no-recreate" in args
            containers = list(names)
            if not retrying and failure == "candidate_start":
                containers = containers[:1]
                raise gate.GateError("PRIVATE_CANDIDATE_START_FAILED_TIMEOUT")
        return ""

    def authenticate(probe, manifest):
        if not retrying and failure == "authentication":
            raise gate.GateError("AUTHENTICATION_SMOKE_FAILED")
        return gate.SmokeResult("private", "session", "turn", "assistant", "a", "b")

    monkeypatch.setattr(gate, "run", run)
    monkeypatch.setattr(gate, "auth_smoke", authenticate)
    monkeypatch.setattr(gate, "replay_smoke", Mock())
    monkeypatch.setattr(gate, "translation_smoke", Mock())
    candidate.verify_images = Mock()
    candidate.probe.identity = Mock()
    with pytest.raises(gate.GateError):
        candidate.deploy()
    assert head == m.expected_head
    assert not any(code.startswith("PROXY_") for code, _ in calls)

    retrying = True
    next_process = gate.Release(m, candidate.manifest_path, state_dir=state_dir,
                                mode="model-acceptance", allow_model_calls=True)
    next_process.service_hashes = Mock(return_value=hashes)
    next_process.runtime_environment = candidate.runtime_environment
    next_process.verify_images = Mock()
    next_process.probe.identity = Mock()
    next_process.probe.request = Mock(return_value={"release_id": m.previous_id})
    monkeypatch.setattr(gate.time, "monotonic", Mock(side_effect=[0, m.observe_seconds]))
    next_process.deploy(resume=True)
    assert next_process.journal.read().phase == "released"
    assert sum(code == "MIGRATION_FAILED" for code, _ in calls) == 1
    assert sum(code == "DATABASE_PREFLIGHT_FAILED" for code, _ in calls) == 1
    assert sum(code == "RESUME_SCHEMA_INVALID" for code, _ in calls) == 1
    assert sum(code == "PROXY_SWITCH_FAILED" for code, _ in calls) == 1


@pytest.mark.parametrize("fault", ["manifest", "runtime_config", "foreign_container", "container_env",
                                  "migration_running", "traffic_candidate", "bad_schema"])
def test_resume_refuses_unverified_state_before_start(monkeypatch, candidate, fault):
    m = candidate.m
    hashes = candidate.service_hashes.return_value
    candidate.journal.read()
    fingerprint = candidate.fingerprint(hashes, candidate.runtime_environment.return_value)
    candidate.journal.write(gate.ReleaseState(
        "0" * 64 if fault == "manifest" else fingerprint, m.release_id, "ta-migration-" + "a" * 32,
        "traffic_pending" if fault == "traffic_candidate" else "schema_verified",
    ))
    if fault == "runtime_config":
        candidate.runtime_environment.return_value = {"DATABASE_URL": "different-db"}
    commands = []

    def run(args, *, code, **kwargs):
        commands.append(code)
        if code == "CANDIDATE_PROJECT_UNAVAILABLE" and fault in {"foreign_container", "container_env"}:
            return "a" * 12
        if code == "CANDIDATE_CONTAINER_UNAVAILABLE":
            service = "foreign-service" if fault == "foreign_container" else "candidate-api"
            return "\n".join(map(json.dumps, ({
                "com.docker.compose.project": m.project, "com.docker.compose.service": service,
                "com.docker.compose.oneoff": "False", "com.docker.compose.config-hash": hashes["candidate-api"],
                "org.opencontainers.image.revision": m.commit,
            }, m.backend_image, ["DATABASE_URL=different-db"])))
        if code == "IMAGE_IDENTITY_UNAVAILABLE":
            return m.commit
        if code == "CANDIDATE_HEAD_UNAVAILABLE":
            return m.expected_head
        if code == "MIGRATION_STATE_UNKNOWN" and fault == "migration_running":
            return "a" * 12
        if code == "RESUME_SCHEMA_INVALID" and fault == "bad_schema":
            raise gate.GateError("RESUME_SCHEMA_INVALID_EXIT_1")
        return ""

    monkeypatch.setattr(gate, "run", run)
    candidate.verify_images = Mock()
    candidate.probe.identity = Mock()
    candidate.probe.request = Mock(return_value={"release_id": m.release_id if fault == "traffic_candidate" else m.previous_id})
    codes = {
        "manifest": "RELEASE_RESUME_MANIFEST_MISMATCH",
        "runtime_config": "RELEASE_RESUME_MANIFEST_MISMATCH",
        "foreign_container": "CANDIDATE_CONTAINER_MISMATCH",
        "container_env": "CANDIDATE_CONTAINER_CONFIG_MISMATCH",
        "migration_running": "MIGRATION_CONTAINER_STILL_PRESENT",
        "traffic_candidate": "RELEASE_TRAFFIC_RECONCILIATION_REQUIRED public=candidate",
        "bad_schema": "RESUME_SCHEMA_INVALID",
    }
    with pytest.raises(gate.GateError, match=codes[fault]):
        candidate.deploy(resume=True)
    assert not {"PRIVATE_CANDIDATE_START_FAILED", "MIGRATION_FAILED", "PROXY_SWITCH_FAILED"}.intersection(commands)


def test_resume_can_retry_only_when_original_head_is_confirmed(monkeypatch, candidate):
    m = candidate.m
    hashes = candidate.service_hashes.return_value
    fingerprint = candidate.fingerprint(hashes, candidate.runtime_environment.return_value)
    candidate.journal.read()
    original = gate.ReleaseState(fingerprint, m.release_id, "ta-migration-" + "a" * 32)
    candidate.journal.write(original)
    commands = []

    def run(args, *, code, **kwargs):
        commands.append((code, args))
        if code == "IMAGE_IDENTITY_UNAVAILABLE":
            return m.commit
        if code == "CANDIDATE_HEAD_UNAVAILABLE":
            return m.expected_head
        if code == "RESUME_SCHEMA_INVALID":
            raise gate.GateError("RESUME_SCHEMA_INVALID_EXIT_1")
        if code == "MIGRATION_FAILED":
            assert original.migration not in args
        if code == "PRIVATE_CANDIDATE_START_FAILED":
            raise gate.GateError("STOP_AFTER_SCHEMA")
        return ""

    monkeypatch.setattr(gate, "run", run)
    candidate.verify_images = Mock()
    candidate.probe.identity = Mock()
    candidate.probe.request = Mock(return_value={"release_id": m.previous_id})
    with pytest.raises(gate.GateError, match="STOP_AFTER_SCHEMA"):
        candidate.deploy(resume=True)
    codes = [code for code, _ in commands]
    assert codes.index("MIGRATION_STATE_UNKNOWN") < codes.index("RESUME_ORIGINAL_SCHEMA_UNVERIFIED") < codes.index("MIGRATION_FAILED")
    assert candidate.journal.read().phase == "schema_verified"
