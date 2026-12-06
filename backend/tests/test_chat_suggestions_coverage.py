"""Sparse/closed capabilities still offer useful, accurately labelled prompts."""
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.config import settings
from app.models.watchlist_item import WatchlistItem
from app.services.chat_suggestions import education_questions, get_chat_suggestions
from tests.test_chat_data_recovery import recovery_db  # noqa: F401


@pytest.mark.parametrize('english', [False, True])
async def test_empty_data_rotates_four_reviewed_questions_without_opening_reports(recovery_db, monkeypatch, english):
    monkeypatch.setattr(settings, 'enable_report_qa', False)
    status = AsyncMock(side_effect=AssertionError('closed reports cannot be prepared'))
    monkeypatch.setattr('app.services.chat_suggestions.get_report_chat_status', status)
    user = uuid4()
    first = await get_chat_suggestions(recovery_db, user, english=english)
    second = await get_chat_suggestions(recovery_db, user, english=english, offset=first['next_offset'])
    assert len(first['items']) == len(second['items']) == 4
    assert {i['id'] for i in first['items']}.isdisjoint(i['id'] for i in second['items'])
    for item in first['items'] + second['items']:
        assert item['kind'] == 'education' and item['symbol'] is None and item['as_of'] is None
        assert item['basis'] == ('Financial basics · no live data needed' if english else '基础知识 · 无需实时数据')
    status.assert_not_awaited()


async def test_single_watchlist_is_supplemented_without_leaking_another_account(recovery_db, monkeypatch):
    monkeypatch.setattr(settings, 'enable_report_qa', False)
    owner = uuid4()
    recovery_db.add_all([
        WatchlistItem(user_id=owner, market='CN', symbol='688146', name='样本公司'),
        WatchlistItem(user_id=uuid4(), market='CN', symbol='600519', name='另一账号'),
    ])
    await recovery_db.commit()
    result = await get_chat_suggestions(recovery_db, owner)
    assert len(result['items']) == 4
    assert result['items'][0]['id'] == 'watchlist:688146'
    assert [i['kind'] for i in result['items'][1:]] == ['education'] * 3
    assert '600519' not in str(result) and '另一账号' not in str(result)


@pytest.mark.parametrize('english', [False, True])
def test_every_education_prompt_has_an_existing_zero_model_answer(monkeypatch, english):
    from app.agents.chat_request_router import plan_request
    from app.services.financial_concept_service import financial_concept_answer
    model = Mock(side_effect=AssertionError('suggestions cannot invoke a model'))
    monkeypatch.setattr('app.llm.factory.get_llm_client', model)
    for item in education_questions(english=english):
        assert financial_concept_answer(item['prompt'], english=english) is not None
        assert plan_request(item['prompt']).route.value == 'broker_education'
    model.assert_not_called()


async def test_shuffle_cursor_remains_within_endpoint_range(recovery_db, monkeypatch):
    monkeypatch.setattr(settings, 'enable_report_qa', False)
    result = await get_chat_suggestions(recovery_db, uuid4(), offset=10000)
    assert len(result['items']) == 4
    assert 0 <= result['next_offset'] < len(education_questions())
