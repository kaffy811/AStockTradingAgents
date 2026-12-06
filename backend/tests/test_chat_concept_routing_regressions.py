"""The PE screenshot must stay independent of security resolution and live data."""
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.services.financial_concept_service import financial_concept_answer, is_financial_education_question


DEFINITIONS = [
    'PE是什么？', 'pe是什么?', 'ＰＥ是什么？', 'P/E是什么？', '什么是P/E？',
    'PE（TTM）是什么意思？', 'pe ttm是什么意思？', 'PE-TTM是什么？',
    '股票PE值怎么算？', '市盈率是怎么计算的？', 'PE和PB有什么区别？',
    'P/B是什么？', 'PB 怎么理解？', 'ROE怎么算？', 'EPS是什么意思？', 'Explain EPS',
]


@pytest.mark.parametrize('question', DEFINITIONS)
def test_known_definition_spellings_have_a_local_answer(question):
    assert is_financial_education_question(question)
    result = financial_concept_answer(question)
    assert result and result['sources']
    assert '证券主数据' not in result['answer']


@pytest.mark.parametrize('question', [
    '茅台PE是什么意思？', '贵州茅台的PE是什么？', '宁德时代ROE怎么算？',
    '600519的PE是多少？', '它的PE是什么？', '这家公司PE是什么？',
    '今天PE是多少？', 'PE目前是多少？', 'OpenAI是什么？', 'JPEG是什么意思？',
])
def test_company_live_and_unrelated_questions_do_not_use_education(question):
    assert not is_financial_education_question(question)
    assert financial_concept_answer(question) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('question', DEFINITIONS)
async def test_definition_route_precedes_memory_entity_data_and_model(monkeypatch, question):
    from app.agents import chat_orchestrator as orch
    from app.llm import factory

    forbidden = AsyncMock(side_effect=AssertionError('definition must not need issuer data'))
    monkeypatch.setattr(orch.security_entity_resolver, 'resolve', forbidden)
    monkeypatch.setattr(orch.tushare_eod_gateway, 'get_company_snapshot', forbidden)
    from app.services import conversation_memory_service
    monkeypatch.setattr(conversation_memory_service, 'build_memory_context', forbidden)
    monkeypatch.setattr(orch, '_write_memory_from_result', AsyncMock())
    get_model = Mock(side_effect=AssertionError('known definitions must work without an LLM'))
    monkeypatch.setattr(factory, 'get_llm_client', get_model)
    events = []

    async def emit(kind, payload):
        events.append((kind, payload))

    result = await orch.process_message(question, None, uuid4(), session_id=uuid4(), event_callback=emit)
    assert result.metadata['route'] == 'financial_education'
    assert result.metadata['response_kind'] == 'education'
    assert result.metadata['requires_symbol'] is False
    assert result.metadata['fulfillment'] == 'fulfilled'
    assert result.metadata['knowledge_basis'] == 'reviewed_investor_education'
    assert result.tool_events == []
    assert any(kind == 'intent_detected' and payload['route'] == 'financial_education' for kind, payload in events)
    forbidden.assert_not_awaited()
    get_model.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('question', [
    '600519 当前 PE 是多少？', '600519 当前 pe 是多少？',
    '茅台当前P/E是多少？', '600519 pb是多少？',
])
async def test_stock_pe_query_still_uses_verified_data_path(monkeypatch, question):
    from app.agents import chat_orchestrator as orch

    handler = AsyncMock(return_value=orch.OrchestratorResult(
        answer='verified stock data', metadata={'route': 'stock_eod_research', 'fulfillment': 'fulfilled'},
    ))
    monkeypatch.setattr(orch, '_handle_stock_eod_research', handler)
    result = await orch.process_message(question, None, uuid4())
    assert result.metadata['route'] == 'stock_eod_research'
    handler.assert_awaited_once()


@pytest.mark.asyncio
async def test_unresolved_stock_asks_for_identity_instead_of_claiming_missing_facts(monkeypatch):
    from app.agents import chat_orchestrator as orch

    result = await orch._handle_stock_eod_research('某公司当前PE', None, uuid4(), resolved_result={'entities': []})
    assert result.metadata['reason_code'] == 'COMPANY_NOT_RESOLVED'
    assert '公司名称' in result.answer and '代码' in result.answer
    assert '证券主数据' not in result.answer and '盘后事实' not in result.answer
