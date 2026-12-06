"""Real PostgreSQL publication/replay of the labelled news digest; no provider calls."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from app.agents import chat_orchestrator
from app.models.chat import ChatMessage, ChatEvidenceSnapshot
from app.routers import chat
from app.services import company_news_digest as digest
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_round2_turns import turn_env, turn_app  # noqa: F401


@pytest.mark.parametrize('protocol', ['messages', 'messages/stream'])
@pytest.mark.parametrize('official_failed', [False, True])
async def test_news_digest_survives_commit_replay_and_owner_checks(turn_env, monkeypatch, protocol, official_failed):
    sessions, _, owner, outsider, sid = turn_env
    now = datetime.now(timezone.utc) - timedelta(minutes=5)
    media = Mock(return_value={'market': 'CN', 'symbol': '688146', 'data_quality': {'status': 'ok'},
        'items': [{'title': '行业榜单', 'summary': '中船特气 688146 位列样本榜单',
                   'url': 'https://www.stcn.com/article/detail/123.html', 'publish_time': now.isoformat()}]})
    monkeypatch.setattr(digest.news_data_service, 'get_stock_news', media)
    official = AsyncMock(side_effect=TimeoutError()) if official_failed else AsyncMock(
        return_value=([], 'unavailable', 'NO_VERIFIED_COMPANY_NEWS'))
    monkeypatch.setattr(digest, 'company_news_publication', official)
    entity = SimpleNamespace(symbol='688146', ts_code='688146.SH', market='CN', short_name='中船特气')
    calls = 0

    async def process(**kwargs):
        nonlocal calls
        calls += 1
        return await chat_orchestrator._handle_news(kwargs['content'], kwargs['db'], kwargs['user_id'],
                                                     resolved_result={'entities': [entity]})

    monkeypatch.setattr(chat, 'process_message', process)
    route = f'/api/v1/chat/sessions/{sid}'
    key = str(uuid4())
    body = {'content': '688146 最新消息', 'client_turn_id': key}
    async with turn_app(sessions, owner) as api, turn_app(sessions, outsider) as foreign:
        first = await api.post(f'{route}/{protocol}', json=body)
        assert first.status_code == 200
        result = (await api.get(f'{route}/turns/{key}')).json()['result']
        assert '行业或榜单中提及' in result['answer'] and 'https://www.stcn.com/' in result['answer']
        assert result['metadata']['source_status']['media'] == 'ok'
        assert result['metadata']['reason_code'] == ('COMPANY_NEWS_SOURCE_PARTIAL' if official_failed else 'COMPANY_NEWS_SCOPE_LIMITED')
        replay = await api.post(f'{route}/messages', json=body)
        assert replay.json() == result and calls == media.call_count == 1
        evidence_route = f"{route}/messages/{result['assistant_message_id']}/evidence"
        assert (await api.get(evidence_route)).status_code == 200
        assert (await foreign.get(evidence_route)).status_code == 404
        assert (await foreign.get(f'{route}/turns/{key}')).status_code == 404
        history = (await api.get(route)).json()
        assert history['messages'][-1]['content'] == result['answer']
        async with sessions.begin() as db:
            snapshot = await db.get(ChatEvidenceSnapshot, UUID(result['assistant_message_id']))
            assert snapshot.payload['version'] == 3  # Old clients cannot label media as official.
            assert snapshot.payload['records'][0]['source_type'] == 'media_report'
            assert snapshot.payload['records'][0]['reported_claims_verified'] is False
            assert snapshot.payload['scope']['source_policy'] == digest.POLICY_VERSION
            message = await db.get(ChatMessage, snapshot.message_id)
            message.content = 'tampered company news'
            metadata = dict(message.msg_metadata)
            metadata.pop('evidence_available')
            message.msg_metadata = metadata
        for path in (route, f'{route}/turns/{key}', evidence_route):
            response = await api.get(path)
            assert response.status_code == 503 and 'tampered company news' not in response.text
        assert calls == 1


def test_news_projection_rejects_bad_links_and_keeps_metadata_bounded():
    import json
    from app.services.chat_service import compact_chat_message_metadata, public_message_metadata
    raw = {'response_kind': 'news', 'route': 'company_news', 'coverage': ['malformed'],
           'as_of': 'not a time', 'source_status': {'media': 'ok', 'official': 'private diagnostic'},
           'prompt': 'PRIVATE_SENTINEL', 'limitations': ['coverage incomplete'],
           'sources': [{'source_type': 'media_report', 'source_name': 'official fake',
                        'source_url': 'https://www.stcn.com/article/detail/123.html'},
                       {'source_type': 'media_report', 'source_url': 'javascript:alert(1)'},
                       {'source_type': 'media_report', 'source_url': 'https://stcn.com.evil.test/a'},
                       {'source_type': 'official_disclosure', 'source_url': 'https://user@static.cninfo.com.cn/a.pdf'}]}
    compact = compact_chat_message_metadata(raw)
    public = public_message_metadata(compact)
    assert public['source_status'] == {'media': 'ok'}
    assert len(public['sources']) == 1 and public['sources'][0]['source_name'] == '证券时报'
    assert 'as_of' not in public and 'coverage' not in public
    assert 'PRIVATE_SENTINEL' not in json.dumps(public) and len(json.dumps(compact).encode()) < 8192
    assert public_message_metadata({'response_kind': 'education', 'sources': raw['sources']}) == {'response_kind': 'education'}
