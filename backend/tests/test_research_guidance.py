from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.chat_skills.general_financial_answer_skill import GeneralFinancialAnswerSkill
from app.services.research_guidance import research_guidance


@pytest.mark.parametrize(('question', 'expected'), [
    ('这家公司估值怎么样', '股价日期和盈利口径'),
    ('帮我研究现金流和利润', '单季和累计'),
    ('为什么股价跌了', '不能单独证明因果关系'),
    ('有什么公司新闻', '官方公告、媒体报道和行业提及'),
    ('对比两家公司的偿债风险', '缺失值当成零'),
    ('还有哪些研究维度', '五个方面'),
])
def test_no_data_still_gets_useful_method_without_company_claims(question, expected):
    text = research_guidance(question)
    assert expected in text and '尚未用于该公司的实证分析' in text
    assert '事实结论' in text and '服务异常不代表公司没有' in text
    assert 'https://' not in text and '技术失败原因' not in text


def test_compound_question_keeps_all_requested_dimensions():
    text = research_guidance('对比估值、利润、现金流和风险')
    for dimension in ('估值：', '经营与财报：', '公司对比：', '风险：'):
        assert dimension in text


async def test_empty_rag_does_not_retry_a_model_just_to_produce_guidance(monkeypatch):
    from app.agents.chat_skills import general_financial_answer_skill as skill
    from app.llm import factory
    monkeypatch.setattr(skill, 'retrieve_context', AsyncMock(side_effect=OSError('private database detail')))
    model = Mock(side_effect=AssertionError('no extra model call without evidence'))
    monkeypatch.setattr(factory, 'get_llm_client', model)
    result = await GeneralFinancialAnswerSkill()._run_rag_fallback(
        '这家公司利润和现金流如何', SimpleNamespace(event_callback=None), [], failure_reason='private backend detail')
    assert '经营与财报' in result and '仅供研究参考' in result
    assert 'private' not in result and 'database' not in result and 'evidence' not in result
    model.assert_not_called()
