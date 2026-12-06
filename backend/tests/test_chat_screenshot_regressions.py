"""Contrasts from production feedback; offline, no supplier/model calls."""
from uuid import uuid4
from unittest.mock import Mock

import pytest

from app.agents.chat_request_router import plan_request
from app.services.financial_concept_service import financial_concept_answer
from tests.test_chat_request_contract import offline  # noqa: F401


@pytest.mark.parametrize('query', [
    'PE低就一定值得买吗？', '请问市盈率低就值得买吗？',
    'PE越低越好吗？', 'PB低就一定低估吗？', 'ROE越高越好吗？',
    '那市盈率低就一定便宜吗？',
])
async def test_generic_metric_judgment_is_education_not_a_personal_holding(offline, monkeypatch, query):
    chat, resolver, tools, legacy = offline
    model = Mock(side_effect=AssertionError('reviewed concept must not call model'))
    monkeypatch.setattr('app.llm.factory.get_llm_client', model)
    result = await chat.process_message(query, None, uuid4())
    assert result.metadata['route'] == 'financial_education'
    assert result.metadata['task_completion'] == 'answered'
    assert result.metadata['knowledge_basis'] == 'reviewed_investor_education'
    assert '不一定' in result.answer
    assert '没有连接账户' not in result.answer
    assert '集中度' not in result.answer
    resolver.assert_not_awaited(); tools.assert_not_awaited(); legacy.assert_not_awaited()
    model.assert_not_called()


@pytest.mark.parametrize(('query', 'route'), [
    ('平安银行PE低就一定值得买吗？', 'investment_advice'),
    ('000001的PE低就值得买吗？', 'investment_advice'),
    ('它的PE低就值得买吗？', 'investment_advice'),
    ('我被套了20%，现在割肉还是补仓？', 'investment_advice'),
    ('PE低，我应该买入吗？', 'investment_advice'),
    ('帮我买入100股，PE低就一定值得买吗？', 'trade_execution'),
    ('我的订单成交了吗？PE是什么？', 'account_status'),
    ('平安银行现在PE是多少', 'research'),
])
def test_education_cannot_swallow_subject_account_or_execution(query, route):
    assert financial_concept_answer(query) is None
    assert plan_request(query).route.value == route


async def test_definition_then_generic_judgment_keeps_both_turns_on_education(offline):
    chat, resolver, tools, _ = offline
    session = uuid4()
    for query in ['PE是什么？', 'PE低就一定值得买吗？']:
        result = await chat.process_message(query, None, uuid4(), session_id=session)
        assert result.metadata['route'] == 'financial_education'
        assert result.metadata['fulfillment'] == 'fulfilled'
    resolver.assert_not_awaited(); tools.assert_not_awaited()


def test_no_news_does_not_advertise_closed_report_qa():
    from datetime import datetime, timezone
    from app.services.company_news_digest import news_window, render_company_news
    window = news_window('最近的消息', datetime(2026, 11, 17, 3, tzinfo=timezone.utc))
    digest = dict(records=[], official_reason='NO_VERIFIED_COMPANY_NEWS', media_status='empty',
                  limitations=[], fulfillment='unavailable')
    answer = render_company_news(digest, name='样本公司', ts_code='000001.SZ', window=window)
    assert '调整消息查询的时间范围' in answer
    assert '最新财报' not in answer


def test_missing_industry_task_survives_public_and_compacted_metadata():
    from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
    from app.services.chat_service import public_message_metadata, compact_chat_message_metadata
    raw = dict(route='industry_market', response_kind='industry_market', fulfillment='unavailable',
               reason_code='INDUSTRY_MARKET_SNAPSHOT_MISSING', coverage='industry_market_samples')
    metadata = apply_task_outcomes(raw, [outcome_for('industry_market', raw)])
    public = public_message_metadata(metadata)
    replay = public_message_metadata(compact_chat_message_metadata(metadata))
    assert public == replay
    assert public['task_outcomes'][0]['kind'] == 'industry_market'
    assert public['task_completion'] == 'unavailable'
