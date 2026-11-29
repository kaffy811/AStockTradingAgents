from collections import Counter
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.bilingual_query import routing_query
from app.agents.intent_decision_agent import classify_intent
from app.agents.chat_planner.rule_based_planner import RuleBasedPlanner
from app.agents.language_utils import build_output_language_instruction
from app.agents.reader_report import beginner_messages
from app.services.conversation_memory_service import MemoryContext, ResolvedEntity, resolve_coreferences
from app.services.english_translation_service import EnglishTranslationService
from app.services.industry_classification_service import IndustryClassificationService, deduplicate_industries

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("english", "chinese"), [
    ("Compare CATL and BYD", "对比宁德时代和比亚迪"),
    ("Generate a full report for 600519", "生成600519完整报告"),
    ("Save this report for 600519", "保存600519报告"),
    ("Explain my latest report", "解读最近报告"),
    ("Which sectors are hot?", "哪些行业热门"),
    ("Show my watchlist", "查看自选股"),
    ("What is the stock price of 600519?", "600519股价"),
    ("Latest news for CATL", "宁德时代最新新闻"),
    ("Technical analysis for 600519", "600519技术面"),
    ("Should I buy CATL?", "可以买入宁德时代吗"),
])
def test_english_and_chinese_share_intent_and_confirmation(english, chinese):
    actual, expected = classify_intent(english), classify_intent(chinese)
    assert (actual.intent, actual.need_confirmation) == (expected.intent, expected.need_confirmation)


@pytest.mark.parametrize(("english", "chinese"), [
    ("Why did 600519 rise, then explain the risks", "为什么600519涨，然后解释风险"),
    ("Explain my latest report and the risks", "解释最近报告并告诉我风险"),
    ("Scan my watchlist for volatile stocks", "巡检自选股中存在异常波动的股票"),
    ("Show hot sectors, then pick stocks", "查看热门行业然后挑股票"),
    ("Compare CATL and BYD then generate a report", "对比宁德时代和比亚迪然后生成报告"),
])
def test_compound_plan_retains_same_steps(english, chinese):
    planner = RuleBasedPlanner()
    left, right = planner.plan(english), planner.plan(chinese)
    assert left is not None and right is not None
    assert [(x.step_type, x.name, x.requires_confirmation) for x in left.steps] == [
        (x.step_type, x.name, x.requires_confirmation) for x in right.steps
    ]


def test_normalization_preserves_numbers_and_does_not_make_negation_an_action():
    query = "Do not add 600519 to my watchlist; explain 2024 revenue of 12.50%"
    normalized = routing_query(query)
    assert "加入自选" not in normalized
    for value in ("600519", "2024", "12.50%"):
        assert value in normalized
    assert "生成报告" not in routing_query("Explain my latest report")


def test_english_prompt_preserves_scope_and_prohibits_chinese_even_in_names():
    instruction = build_output_language_instruction("en-US")
    for phrase in ("English only", "no Chinese characters", "ticker codes exactly", "Do not invent", "Do not convert"):
        assert phrase in instruction
    messages = beginner_messages({"technical": "收盘价12.50，报告期2024-12-31。"}, "CN/600519", "en-US")
    assert instruction in messages[0]["content"]


@pytest.mark.parametrize("query", ["What about its revenue?", "Explain this company", "Compare it with BYD"])
def test_english_followup_resolves_the_same_active_stock(query):
    context = MemoryContext(active_entities=[ResolvedEntity(type="stock", name="贵州茅台", code="600519", market="CN")])
    resolved, needs_clarification, _ = resolve_coreferences(query, context)
    assert "600519" in resolved
    assert not needs_clarification


def test_english_synthesis_prompt_has_the_same_strict_language_contract():
    from app.agents.comprehensive_analysis_coordinator import ComprehensiveAnalysisCoordinator
    prompt = ComprehensiveAnalysisCoordinator._build_synthesis_prompt("CN", "600519", {"technical": "收盘价12.50，数据截至2024-12-31。"}, "CN/600519", "en-US")
    assert "[OUTPUT_LANGUAGE=en-US]" in prompt
    assert "no Chinese characters" in prompt


def test_translation_endpoint_enforces_auth_and_original_only_contract():
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from app.dependencies import get_current_user
    from app.routers import localization

    app = FastAPI()
    app.include_router(localization.router)

    async def rejected():
        raise HTTPException(401, "Sign in required")

    app.dependency_overrides[get_current_user] = rejected
    with TestClient(app) as client:
        capabilities = client.get("/localization/capabilities")
        assert capabilities.json() == {"dynamic_english_mode": "off", "presentation_policy_version": "en-original-v1"}
        assert capabilities.headers["Cache-Control"] == "no-store"
        assert client.post("/localization/english", json={"texts": ["营业收入12.50"]}).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="unit")
        response = client.post("/localization/english", json={"texts": ["营业收入12.50", "English", "营业收入12.50"],
                                                            "retry": True})
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        payload = response.json()
        assert payload["translations"] == [None, "English", None]
        assert payload["results"][0] == payload["results"][2] == {
            "status": "failed", "text": None, "error_code": "TRANSLATION_DISABLED", "retryable": False,
        }
        assert client.post("/localization/english", json={"texts": ["x"] * 33}).status_code == 422
        assert client.post("/localization/english", json={"texts": ["汉" * 4001]}).status_code == 422


@pytest.mark.parametrize(("english", "chinese"), [
    ("What was revenue in 2024?", "2024年营业收入是多少"),
    ("What was net profit?", "净利润是多少"),
    ("Explain operating cash flow", "解释经营现金流"),
    ("What are the risks?", "有哪些风险"),
    ("Describe its business segments", "描述业务"),
    ("Should I buy this stock?", "可以买入这只股票吗"),
])
def test_report_qa_uses_the_same_financial_categories_and_guardrails(english, chinese):
    from app.services.company_v2_report_rag_prompt_builder import classify_question
    left, right = classify_question(english), classify_question(chinese)
    assert (left.category, left.refused) == (right.category, right.refused)


def test_english_report_query_matches_chinese_evidence():
    from app.services.company_v2_report_rag_retriever import _keyword_score
    assert _keyword_score("What was revenue?", "营业收入为12.50亿元。") > 0
    assert _keyword_score("What was revenue?", "Revenue was 12.50 CNY.") > 0


def test_translation_preserves_facts_is_cached_and_never_mutates_source():
    service = EnglishTranslationService(max_entries=2)
    source = ["营业收入12.50亿元，同比-2.4%", "CN/600519", "营业收入12.50亿元，同比-2.4%"]
    original = source.copy()
    llm = Mock()
    llm.chat.return_value = json.dumps(["Revenue: 12.50 hundred million CNY; YoY -2.4%"])
    result = service.translate(source, llm)
    assert source == original
    assert result[0] == result[2]
    assert result[1] == "CN/600519"
    assert service.translate(source, llm) == result
    assert llm.chat.call_count == 1
    assert json.loads(llm.chat.call_args.args[0][1]["content"]) == [source[0]]


@pytest.mark.parametrize("response", [
    '["Revenue 99"]', '["营业收入12.50"]', '[]', '{"answer":"Revenue 12.50"}',
    '["Revenue 12.50", "extra"]', 'not json',
])
def test_translation_rejects_changed_facts_chinese_and_invalid_shape(response):
    service = EnglishTranslationService()
    llm = Mock()
    llm.chat.return_value = response
    with pytest.raises((ValueError, TypeError)):
        service.translate(["营业收入12.50"], llm)


def test_industry_sources_merge_by_code_without_dropping_other_industries():
    rows = [
        {"market": "CN", "industry_code": "801120", "industry_name": "食品饮料", "source": "sample"},
        {"market": "CN", "industry_code": "801120", "industry_name": "食品饮料", "source": "sw_2021_swsresearch"},
        {"market": "CN", "industry_code": "801780", "industry_name": "银行", "source": "sample"},
        {"market": "CN", "industry_code": "801780", "industry_name": "银行", "source": "sw_2021_swsresearch"},
        {"market": "CN", "industry_code": "801730", "industry_name": "电力设备", "source": "sw_2021_swsresearch"},
    ]
    result = deduplicate_industries(rows)
    assert Counter(row["industry_code"] for row in result) == Counter({"801120": 1, "801780": 1, "801730": 1})
    assert all(row["source"] == "sw_2021_swsresearch" for row in result)
    assert len(rows) == 5


async def test_list_service_deduplicates_but_constituents_remain_distinct():
    service = IndustryClassificationService()
    rows = [SimpleNamespace(market="CN", industry_code="801120", industry_name="食品饮料", industry_level=1,
                            source=source, symbol=symbol, stock_name=name)
            for source, symbol, name in [("sample", "600519", "茅台"), ("sw_2021_swsresearch", "000858", "五粮液")]]
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))))
    assert len(await service.list_industries(db)) == 1
    assert len(await service.get_industry_constituents(db, "CN", "801120")) == 2
