from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from tests.report_revision_fixtures import load_fixture_revision

from app.services.report_analysis_trace_service import (
    ReportAnalysisTraceRecorder,
    compaction_evidence_snapshot,
    numeric_token_contexts,
    numeric_token_provenance,
    redact,
    structured_financial_snapshot,
)


class MemoryTraceRepository:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.header = None
        self.stages = {}
        self.final = None

    async def create_trace(self, payload):
        if self.fail:
            raise RuntimeError("store unavailable")
        self.header = payload

    async def upsert_stage(self, trace_id, stage_name, payload):
        if self.fail:
            raise RuntimeError("store unavailable")
        if stage_name in self.stages and not payload.get("input_payload"):
            payload = {**payload, "input_payload": self.stages[stage_name].get("input_payload") or {}}
        self.stages[stage_name] = payload

    async def finalize_trace(self, trace_id, payload):
        if self.fail:
            raise RuntimeError("store unavailable")
        self.final = payload


def selection():
    from app.agent.report_context import ReportSelection
    return ReportSelection(
        report_id=17, symbol="600519", market="CN", ts_code="600519.SH",
        stock_name="贵州茅台", report_year=2024, report_type="annual",
        period_end="2024-12-31", title="贵州茅台2024年年度报告",
        disclosure_date="2025-04-02", selection_reason="explicit_report_id",
        source_url="https://static.cninfo.com.cn/example.pdf",
        parsed=True, rag_status="indexed",
    )


def chunk(content: str | None = None):
    return {
        "chunk_id": 3670, "report_id": 17, "ts_code": "600519.SH", "period": "2024-12-31",
        "report_type": "annual", "report_year": 2024, "section_title": "主要会计数据",
        "page_start": 12, "page_end": 12, "score": 0.9,
        "content": content or "2024年1—12月合并口径。单位：亿元 币种：人民币。营业收入1708.99亿元。",
    }


async def run_pipeline(*, llm_answer=None, fact_ids=None, selected=True, chunks=None,
                       llm_delay=0, repository=None, question="贵州茅台2024年年报营业收入是多少？",
                       llm_exception: BaseException | None = None):
    from app.agent.report_chat_copilot_agent import ReportChatCopilotAgent
    repo = repository or MemoryTraceRepository()
    recorder = ReportAnalysisTraceRecorder(request_id="req-trace-test", repository=repo)
    await recorder.initialize(question=question, session_id="private-session", market="CN",
                              symbol="600519", report_id=17, years=[2024])
    await recorder.start("S0", {"question": question})
    await recorder.finish("S0", payload={"request_accepted": True})
    rag_chunks = [chunk()] if chunks is None else chunks

    async def llm_call(messages, **kwargs):
        if llm_delay:
            await asyncio.sleep(llm_delay)
        if llm_exception is not None:
            raise llm_exception
        if llm_answer is not None:
            return json.dumps({"answer": llm_answer}, ensure_ascii=False)
        facts = json.loads(messages[-1]["content"])["facts"]
        return json.dumps({"fact_ids": fact_ids if fact_ids is not None else [f["fact_id"] for f in facts]})

    with (
        patch("app.agent.report_chat_copilot_agent.load_verified_report", side_effect=load_fixture_revision),
        patch("app.agent.report_chat_cache.read_cache", new_callable=AsyncMock, return_value=None),
        patch("app.agent.report_chat_cache.write_cache", new_callable=AsyncMock),
        patch("app.agent.report_chat_session_memory.load_memory", new_callable=AsyncMock, return_value=[]),
        patch("app.agent.report_chat_session_memory.append_turn", new_callable=AsyncMock),
        patch("app.agent.report_chat_copilot_agent.resolve_report_selection", new_callable=AsyncMock,
              return_value=selection() if selected else None),
        patch("app.agent.report_chat_copilot_agent._cache_get_json", new_callable=AsyncMock, return_value=None),
        patch("app.agent.report_chat_copilot_agent._cache_set_json", new_callable=AsyncMock),
        patch("app.agent.report_chat_copilot_agent._query_indexed_report_db_evidence", new_callable=AsyncMock,
              return_value={"chunks": rag_chunks, "partial": False, "errors": [],
                            "provider": "indexed_report_db", "search_mode": "indexed_db_lexical"}),
        patch("app.llm.deepseek_client.DeepSeekClient") as client,
    ):
        client.return_value.achat_flash = AsyncMock(side_effect=llm_call)
        result = await ReportChatCopilotAgent().chat(
            market="CN", symbol="600519", question=question, db=None,
            report_id=17, years=[2024], force_refresh=True, use_memory=False,
            trace_recorder=recorder,
        )
    await recorder.start("S8", result)
    await recorder.finish("S8", status="rejected" if result.get("status") == "failed" else "completed",
                          error_code=result.get("error_code"), output_data=result)
    await recorder.finalize(result)
    return result, recorder, repo


@pytest.mark.asyncio
async def test_normalized_provider_error_reaches_safe_s8_without_secondary_attribute_error():
    from app.llm.deepseek_client import NormalizedProviderError, ProviderErrorRecord

    normalized = NormalizedProviderError(ProviderErrorRecord(
        category="connection", retryable=True, http_status=None,
        provider_code=None, safe_reason_code="PROVIDER_CONNECTION_FAILED",
        original_exception_type="APIConnectionError",
    ))
    result, _, repo = await run_pipeline(llm_exception=normalized)

    assert repo.stages["S6"]["status"] == "failed"
    assert repo.stages["S6"]["error_code"] == "REPORT_LLM_SYNTHESIS_FAILED"
    assert repo.stages["S6"]["payload"]["provider_error_category"] == "connection"
    assert repo.stages["S6"]["payload"]["provider_error_retryable"] is True
    assert repo.stages["S6"]["payload"]["provider_error_http_status"] is None
    assert "PROVIDER_CONNECTION_FAILED" in repo.stages["S6"]["payload"]["error"]
    assert "status_code" not in repo.stages["S6"]["payload"]["error"]
    assert "AttributeError" not in repo.stages["S6"]["payload"]["error"]
    assert result["status"] == "partial_success"
    assert result["error_code"] == "REPORT_LLM_SYNTHESIS_FAILED"
    assert result["partial"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("category", "http_status", "retryable", "reason_code"),
    [
        ("http_status", 429, True, "PROVIDER_RATE_LIMITED"),
        ("http_status", 401, False, "PROVIDER_AUTHENTICATION_FAILED"),
        ("provider_payload", None, False, "PROVIDER_PAYLOAD_INVALID"),
        ("local_client", None, False, "PROVIDER_CLIENT_ERROR"),
    ],
)
async def test_normalized_provider_fields_are_preserved_in_s6(
    category, http_status, retryable, reason_code,
):
    from app.llm.deepseek_client import NormalizedProviderError, ProviderErrorRecord

    normalized = NormalizedProviderError(ProviderErrorRecord(
        category=category, retryable=retryable, http_status=http_status,
        provider_code="safe_code", safe_reason_code=reason_code,
        original_exception_type="SafeMockProviderError",
    ))
    result, _, repo = await run_pipeline(llm_exception=normalized)
    s6 = repo.stages["S6"]["payload"]

    assert s6["provider_error_category"] == category
    assert s6["provider_error_http_status"] == http_status
    assert s6["provider_error_retryable"] is retryable
    assert s6["provider_error_reason_code"] == reason_code
    assert s6["provider_error_code"] == "safe_code"
    assert s6["provider_error_exception_type"] == "SafeMockProviderError"
    assert result["status"] == "partial_success"


@pytest.mark.asyncio
async def test_legacy_provider_fallback_is_generic_and_does_not_persist_raw_error():
    secret = "sk-test-secret-never-persist"
    result, _, repo = await run_pipeline(
        llm_exception=RuntimeError(
            f"Authorization: Bearer {secret} https://provider.invalid/private body=secret"
        )
    )
    s6 = repo.stages["S6"]["payload"]
    serialized = json.dumps(s6)

    assert s6["provider_error_category"] == "provider_error"
    assert s6["error"] == "LLM 调用失败"
    assert secret not in serialized
    assert "Authorization" not in serialized
    assert "provider.invalid" not in serialized
    assert result["status"] == "partial_success"


@pytest.mark.asyncio
async def test_derived_fact_provenance_is_visible_in_s5_and_s7():
    financial_chunk = chunk(
        "2024年1—12月合并口径。单位：元 币种：人民币。营业收入170,899,152,276.34元。"
        "归属于上市公司股东的净利润86,228,146,421.62元。"
    )
    result, _, repo = await run_pipeline(
        question="2024年贵州茅台年报归母净利率是多少？", chunks=[financial_chunk],
    )
    fact = repo.stages["S5"]["payload"]["verified_facts"][0]
    assert fact["operation"] == "ratio" and fact["value"] == "50.46"
    assert {source["metric"] for source in fact["evidence"]} == {"parent_net_profit", "revenue"}
    assert result["numeric_validation"]["valid"] is True
    assert repo.stages["S7"]["payload"]["claim_ids"] == [fact["fact_id"]]


@pytest.mark.asyncio
async def test_formula_prose_is_not_published_even_when_computed_value_is_valid():
    financial_chunk = chunk(
        "2024年1—12月合并口径。单位：元 币种：人民币。营业收入170,899,152,276.34元。"
        "归属于上市公司股东的净利润86,228,146,421.62元。"
    )
    result, _, repo = await run_pipeline(
        question="请根据贵州茅台2024年年报营业收入和归母净利润计算净利率。",
        chunks=[financial_chunk], llm_answer="净利率=归母净利润÷营业收入×100%。每实现100元营业收入对应50.46元。",
    )
    assert repo.stages["S7"]["status"] == "failed"
    assert result["numeric_validation"]["valid"] is False
    assert any(f["metric"] == "net_margin" and f["value"] == "50.46" for f in result["report_facts"])
    assert "每实现100元" not in result["answer"]


@pytest.mark.asyncio
async def test_completed_pipeline_persists_s0_through_s8_in_order():
    result, recorder, repo = await run_pipeline()
    assert result["status"] == "completed"
    assert list(repo.stages) == [f"S{i}" for i in range(9)]
    assert all(repo.stages[f"S{i}"]["status"] == "completed" for i in range(9))
    assert repo.final["final_status"] == "completed"
    assert "trace_id" not in result


@pytest.mark.asyncio
async def test_report_selection_failure_preserves_s0_s1_and_s8():
    result, _, repo = await run_pipeline(selected=False)
    assert repo.stages["S1"]["status"] == "failed"
    assert repo.stages["S1"]["error_code"] == "REPORT_SELECTION_FAILED"
    assert set(repo.stages) == {"S0", "S1", "S8"}
    assert result["partial"] is True


@pytest.mark.asyncio
async def test_retrieval_failure_preserves_s2_and_raw_empty_evidence_stages():
    result, _, repo = await run_pipeline(chunks=[])
    assert repo.stages["S2"]["status"] == "completed"
    assert repo.stages["S3"]["payload"]["retrieved_evidence_ids"] == []
    assert repo.stages["S4"]["payload"]["evidence_chars"] == 0
    assert result["error_code"] == "NO_REPORT_EVIDENCE"


@pytest.mark.asyncio
async def test_llm_timeout_leaves_s6_failed(monkeypatch):
    monkeypatch.setattr("app.agent.report_chat_copilot_agent._LLM_SYNTHESIS_TIMEOUT_SECONDS", 0.001)
    result, _, repo = await run_pipeline(llm_delay=0.05)
    assert repo.stages["S6"]["status"] == "failed"
    assert repo.stages["S6"]["error_code"] == "REPORT_LLM_TIMEOUT"
    assert result["status"] == "partial_success"


@pytest.mark.asyncio
async def test_unknown_fact_id_failure_is_persisted_at_s7():
    result, _, repo = await run_pipeline(fact_ids=["f" * 64])
    assert repo.stages["S7"]["status"] == "failed"
    assert repo.stages["S7"]["error_code"] == "REPORT_CLAIMS_UNVERIFIED"
    assert "REPORT_CLAIMS_UNVERIFIED" in result["errors"]
    assert "f" * 64 not in repo.stages["S7"]["payload"]["claim_ids"]


@pytest.mark.asyncio
async def test_unbound_draft_records_hash_and_safe_validation_failure():
    answer = "营业收入1708.99亿元。模型另称门店达到99999家，但证据没有该数字。"
    result, _, repo = await run_pipeline(llm_answer=answer)
    assert result["numeric_validation"]["valid"] is False
    assert repo.stages["S6"]["payload"]["output_hash"]
    assert repo.stages["S7"]["error_code"] == "REPORT_CLAIMS_UNVERIFIED"
    assert "99999" not in json.dumps(repo.stages["S7"], ensure_ascii=False, default=str)
    assert "99999" not in result["answer"]


@pytest.mark.asyncio
async def test_finalizer_rejection_is_durable():
    repo = MemoryTraceRepository()
    recorder = ReportAnalysisTraceRecorder(request_id="rejected", repository=repo)
    await recorder.initialize(question="q", session_id=None, market="CN", symbol="600519", report_id=17, years=[2024])
    await recorder.start("S8", {"status": "rejected"})
    await recorder.finish("S8", status="rejected", error_code="FINALIZER_REJECTED", output_data={"partial": True})
    await recorder.finalize({"status": "rejected", "partial": True})
    assert repo.stages["S8"]["status"] == "rejected"
    assert repo.final["partial"] is True


@pytest.mark.asyncio
async def test_trace_store_failure_does_not_break_safe_business_result(caplog):
    result, recorder, _ = await run_pipeline(repository=MemoryTraceRepository(fail=True))
    assert "answer" in result
    assert recorder.persistence_failed is True
    assert "trace_id" not in result
    assert "trace persistence failed" in caplog.text


def test_secret_redaction_and_text_bounding():
    cleaned = redact({
        "Authorization": "Bearer super-secret", "cookie": "sid=secret",
        "nested": "postgresql+asyncpg://user:pass@host/db", "answer": "x" * 13000,
        "contact": "alice@example.com 13800138000",
    })
    serialized = json.dumps(cleaned)
    assert "super-secret" not in serialized
    assert "sid=secret" not in serialized
    assert "user:pass" not in serialized
    assert "alice@example.com" not in serialized
    assert "13800138000" not in serialized
    assert len(cleaned["answer"]) == 12000


def test_numeric_context_sentence_keeps_full_sentence():
    contexts = numeric_token_contexts("第一句。营业收入为1708.99亿元，同比增长15.38%。下一句。", ["15.38%"])
    assert contexts == [{
        "token": "15.38%", "token_context_sentence": "营业收入为1708.99亿元，同比增长15.38%。",
        "first_observed_stage": "S6",
    }]


def test_compactor_inventory_records_kept_and_removed_tokens():
    from app.agent.report_chat_copilot_agent import financial_evidence_compactor
    pre = [{
        "chunk_id": 1,
        "content": "营业收入1708.99亿元。" + ("普通说明文字" * 200) + "期末补充数字99999元。",
    }]
    post = financial_evidence_compactor(pre, max_chars_per_chunk=80, max_total_chars=80)
    audit = compaction_evidence_snapshot(pre, post)
    assert "1708.99" in audit["pre_compaction_numeric_inventory"]
    assert audit["pre_compaction_evidence_hash"] != audit["post_compaction_evidence_hash"]
    assert "99999" in audit["removed_numeric_tokens"]
    assert any("99999" in ref["removed_tokens"] for ref in audit["removed_sentence_refs"])


def test_structured_snapshot_persists_public_field_provenance_and_cache_freshness():
    data = {
        "cache_key": "report_financial_fields:17:v1",
        "fields": {"revenue": {
            "raw_value": "170,899,152,276.34", "normalized_value": 170899152276.34,
            "unit": "元", "period_end": "2024-12-31", "source_chunk_id": 82,
            "source_document_id": 1,
        }},
    }
    current = structured_financial_snapshot(
        data, report_id=17, report_year=2024, source="regex_table_text",
        as_of="2025-04-02", cache_status="hit", expected_cache_version="v1",
        evidence_hash="evidence-hash",
    )
    stale = structured_financial_snapshot(
        data, report_id=17, report_year=2024, source="regex_table_text",
        as_of="2025-04-02", cache_status="hit", expected_cache_version="v2",
        evidence_hash="evidence-hash",
    )
    miss = structured_financial_snapshot(
        data, report_id=17, report_year=2024, source="regex_table_text",
        as_of="2025-04-02", cache_status="written", expected_cache_version="v1",
        evidence_hash="evidence-hash",
    )
    assert current["structured_fields_present"] is True
    assert current["freshness"] == "current"
    assert stale["freshness"] == "stale_version"
    assert miss["freshness"] == "fresh"
    assert current["fields"][0]["linked_evidence_ids"] == [82, 1]
    assert current["structured_data_hash"]


@pytest.mark.asyncio
async def test_stage_input_payload_survives_finish_for_structured_snapshot():
    repo = MemoryTraceRepository()
    recorder = ReportAnalysisTraceRecorder(request_id="input-retained", repository=repo)
    await recorder.start("S6", {"structured_financial_fields_snapshot": {"schema_version": "v1"}})
    await recorder.finish("S6", payload={"raw_output_absent": True})
    assert repo.stages["S6"]["input_payload"]["structured_financial_fields_snapshot"]["schema_version"] == "v1"
    assert repo.stages["S6"]["payload"]["raw_output_absent"] is True


@pytest.mark.asyncio
async def test_verified_fact_catalog_is_persisted_end_to_end():
    result, _, repo = await run_pipeline()
    stage = repo.stages["S5"]["payload"]
    fact = stage["verified_facts"][0]
    assert fact["metric"] == "revenue"
    assert fact["value"] == "170899000000.00"
    assert fact["period_end"] == "2024-12-31"
    assert fact["evidence"][0]["chunk_id"] == "pdf-p12"
    assert repo.stages["S6"]["input_payload"]["fact_catalog_hash"] == stage["fact_catalog_hash"]
    assert result["report_facts"][0]["fact_id"] == fact["fact_id"]


@pytest.mark.asyncio
async def test_s1_metadata_tokens_and_s6_timeout_context_are_durable(monkeypatch):
    monkeypatch.setattr("app.agent.report_chat_copilot_agent._LLM_SYNTHESIS_TIMEOUT_SECONDS", 0.001)
    result, _, repo = await run_pipeline(llm_delay=0.05)
    s1 = repo.stages["S1"]["payload"]
    assert s1["selected_period"] == "2024-12-31"
    assert s1["disclosure_date"] == "2025-04-02"
    assert "2024" in s1["report_context_numeric_date_tokens"]
    s6 = repo.stages["S6"]
    assert s6["status"] == "failed"
    assert s6["payload"]["provider_error_category"] == "timeout"
    assert s6["payload"]["timeout_layer"] == "llm_synthesis"
    assert s6["payload"]["raw_output_absent"] is True
    assert s6["payload"]["duration_ms"] is not None
    assert result["status"] == "partial_success"


def test_numeric_provenance_has_exact_source_hit_matrix_without_substring_collision():
    contexts = numeric_token_provenance(
        "已接入6条证据。", ["6"],
        {"S1": {"report_id": 600519}, "S4": "", "S5": "", "structured_facts": {}, "S6": "已接入6条证据。"},
    )
    assert contexts[0]["first_observed_stage"] == "S6"
    assert contexts[0]["source_hits"] == {
        "S1": False, "S4": False, "S5": False, "structured_facts": False, "S6": True,
    }
