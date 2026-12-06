"""No paid providers: real isolated Redis checks the atomic stock call gate."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
import redis

from app.core.config import settings
from app.llm import stock_gemini as module
from app.llm.factory import get_llm_client

MESSAGES = [{"role": "user", "content": "synthetic fixture"}]


@pytest.fixture
def scope(monkeypatch):
    monkeypatch.setattr(settings, "stock_analysis_enabled", True)
    monkeypatch.setattr(settings, "stock_analysis_gemini_api_key", "stock-fixture-only")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "app_env", "stock-test-" + uuid4().hex)
    monkeypatch.setattr(settings, "stock_analysis_global_daily_calls", 100)
    monkeypatch.setattr(settings, "stock_analysis_user_daily_calls", 20)
    monkeypatch.setattr(settings, "stock_analysis_global_concurrency", 4)
    monkeypatch.setattr(settings, "stock_analysis_user_concurrency", 2)


@pytest.fixture
def quota(scope, monkeypatch):
    url = os.environ.get("TRADING_STOCK_TEST_REDIS_URL")
    if not url or not url.startswith("unix:///private/tmp/"):
        pytest.fail("Isolated Unix Redis required; never use a production database")
    monkeypatch.setattr(settings, "redis_url", url)
    client = redis.Redis.from_url(url)
    try:
        yield client
    finally:
        keys = list(client.scan_iter(f"ta:{settings.app_env}:stock-model:*"))
        if keys:
            client.delete(*keys)
        client.close()


def client():
    c = module.StockGeminiClient(str(uuid4()))
    c._inner.chat = Mock(return_value="fixture answer")
    return c


def test_scope_does_not_enable_factory_or_accept_a_different_model(scope):
    c = client()
    assert c._inner._key == "stock-fixture-only"
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        get_llm_client()
    with pytest.raises(ValueError, match="MODEL_OVERRIDE"):
        c.chat(MESSAGES, model="unapproved-model")
    with pytest.raises(ValueError, match="CONTEXT_LIMIT"):
        c.chat([{"role": "user", "content": "长" * 65536}])
    c._inner.chat.assert_not_called()


def test_redis_failure_stops_before_provider(scope, monkeypatch):
    c = client()
    monkeypatch.setattr(c, "_redis", Mock(side_effect=ConnectionError("secret-url")))
    with pytest.raises(RuntimeError, match="QUOTA_UNAVAILABLE") as exc:
        c.chat(MESSAGES)
    assert "secret-url" not in str(exc.value)
    c._inner.chat.assert_not_called()


def test_success_counts_and_releases_only_own_lease(quota):
    c = client()
    assert c.chat(MESSAGES) == "fixture answer"
    keys = c._keys()
    assert [int(quota.get(k)) for k in keys[:2]] == [1, 1]
    assert [quota.zcard(k) for k in keys[2:]] == [0, 0]
    assert c._actor in keys[1] and "synthetic" not in " ".join(keys)


def test_unknown_failure_keeps_count_and_lease(quota):
    c = client()
    c._inner.chat.side_effect = TimeoutError("fixture")
    with pytest.raises(TimeoutError):
        c.chat(MESSAGES)
    assert [int(quota.get(k)) for k in c._keys()[:2]] == [1, 1]
    assert [quota.zcard(k) for k in c._keys()[2:]] == [1, 1]


def test_global_daily_limit_shared_across_actors(quota, monkeypatch):
    monkeypatch.setattr(settings, "stock_analysis_global_daily_calls", 1)
    first, second = client(), client()
    first.chat(MESSAGES)
    with pytest.raises(RuntimeError, match="CALL_LIMIT"):
        second.chat(MESSAGES)
    second._inner.chat.assert_not_called()


def test_user_limit_does_not_block_other_user(quota, monkeypatch):
    monkeypatch.setattr(settings, "stock_analysis_user_daily_calls", 1)
    first, second = client(), client()
    first.chat(MESSAGES)
    with pytest.raises(RuntimeError, match="CALL_LIMIT"):
        first.chat(MESSAGES)
    assert second.chat(MESSAGES)


def test_atomic_concurrent_gate_and_per_run_limit(quota, monkeypatch):
    monkeypatch.setattr(settings, "stock_analysis_global_concurrency", 1)
    monkeypatch.setattr(settings, "stock_analysis_max_calls_per_run", 1)
    first, second = client(), client()
    entered, release = Event(), Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return "fixture answer"

    first._inner.chat.side_effect = slow
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(first.chat, MESSAGES)
        assert entered.wait(5)
        try:
            with pytest.raises(RuntimeError, match="CALL_LIMIT"):
                second.chat(MESSAGES)
            with pytest.raises(RuntimeError, match="RUN_CALL_LIMIT"):
                first.chat(MESSAGES)
        finally:
            release.set()
        assert running.result() == "fixture answer"
    second._inner.chat.assert_not_called()


def test_actor_and_feature_gate(scope, monkeypatch):
    with pytest.raises(ValueError):
        module.StockGeminiClient("not-an-authenticated-id")
    monkeypatch.setattr(settings, "stock_analysis_enabled", False)
    with pytest.raises(RuntimeError, match="DISABLED"):
        client()
