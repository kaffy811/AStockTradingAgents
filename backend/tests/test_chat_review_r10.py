"""R10 report subject, EPS and original PDF recovery regressions."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from tests.stream_turn_harness import stream_chat_message
from app.services import chat_turn_service
from app.models.report_document import ReportDocument
from app.services.chat_evidence import build_evidence_payload
from app.services.company_v2_report_pdf_service import CompanyV2ReportPdfService
from app.services.report_fact_publication import collect_report_facts, requested_metrics, select_report_facts
from app.services.report_pdf_download_service import ReportPdfDownloadService
from app.services.verified_report_revision import VerifiedReportRevision
from tests.test_chat_review_r2 import _stream_fixtures
from tests.test_chat_review_r4 import ReportRows, resolver  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_chat_review_r8 import _CUTOFF, _QUESTION
from tests.test_chat_review_r9 import _CASHFLOW, _chat, _write_pdf, original_pipeline  # noqa: F401

_COVER = ["公司代码：600519", "2025年半年度报告"]
_PERIOD = "2025年1—6月合并口径"
_FAKE_ROW = "| 经营活动现金流量净额 | 888.88 | 36621833812.63 |"


@pytest.mark.asyncio
@pytest.mark.parametrize("title", [
    "母公司现金流量表（续表1）", "母公司现金流量表 续", "（二）母公司现金流量表 续表第2页",
    "合并现金流量表及母公司", "单体现金流量表〔续〕", "现金流量表（主体待确认）", "合并财务报表附注",
])
@pytest.mark.parametrize("cross_page", [False, True])
async def test_r10_table_boundaries_revoke_inherited_consolidated_scope(original_pipeline, title, cross_page) -> None:
    fixture = original_pipeline
    rows = [title, _PERIOD, *_CASHFLOW[2:-1], _FAKE_ROW]
    if cross_page:
        _write_pdf(fixture.path, [_COVER, _CASHFLOW[:-1], rows])
        fixture.doc.file_sha256 = hashlib.sha256(fixture.path.read_bytes()).hexdigest()
    else:
        fixture.install([*_CASHFLOW[:-1], *rows])
    result = await _chat(fixture)
    assert not result["report_facts"] and not result["source_chunks"]
    assert "888.88" not in json.dumps(result, ensure_ascii=False)
    fixture.model.assert_not_awaited()


@pytest.mark.asyncio
async def test_r10_explicit_consolidated_continuation_requires_new_period_and_columns(original_pipeline) -> None:
    fixture = original_pipeline
    _write_pdf(fixture.path, [
        _COVER, _CASHFLOW[:-1],
        ["合并现金流量表（续表1）", _FAKE_ROW, *_CASHFLOW[1:]],
    ])
    fixture.doc.file_sha256 = hashlib.sha256(fixture.path.read_bytes()).hexdigest()
    result = await _chat(fixture)
    assert result["report_facts"][0]["value"] == "13119061031.33"
    assert result["report_facts"][0]["evidence"][0]["page_start"] == 3
    assert "888.88" not in json.dumps(result, ensure_ascii=False)


@pytest.mark.asyncio
async def test_r10_parent_amount_never_reaches_stream_or_evidence_snapshot(original_pipeline, resolver, monkeypatch) -> None:
    fixture = original_pipeline
    fixture.install([*_CASHFLOW[:-1], "母公司现金流量表（续表1）", _PERIOD, *_CASHFLOW[2:-1], _FAKE_ROW])
    save = _stream_fixtures(monkeypatch)
    monkeypatch.setattr(chat_turn_service, "_write_memory_from_result", AsyncMock())
    db = ReportRows(fixture.doc)
    db.commit, db.rollback = AsyncMock(), AsyncMock()
    wire = "".join([
        frame async for frame in stream_chat_message(
            uuid4(), uuid4(), f"600519 {_QUESTION}", "zh-CN", db=db,
        )
    ])
    assert "888.88" not in wire
    saved = [call.kwargs for call in save.await_args_list if "extra_metadata" in call.kwargs]
    assert len(saved) == 1
    snapshot = build_evidence_payload(saved[0]["extra_metadata"])
    assert not (snapshot or {}).get("facts")
    fixture.model.assert_not_awaited()


@pytest.mark.parametrize("question,metrics", [
    ("扣非基本 EPS", {"deducted_eps"}),
    ("扣除非经常性损益后的基本每股收益", {"deducted_eps"}),
    ("普通基本每股收益和扣非基本每股收益", {"eps", "deducted_eps"}),
    ("扣非基本EPS和稀释EPS", {"deducted_eps", "diluted_eps"}),
    ("扣非稀释每股收益", {"deducted_diluted_eps"}),
    ("基本每股收益（扣非后）", {"deducted_eps_unspecified"}),
    ("扣非净利润和基本EPS", {"deducted_parent_net_profit", "eps"}),
])
def test_r10_eps_request_keeps_each_qualification(question, metrics) -> None:
    assert requested_metrics(question) == metrics


@pytest.mark.asyncio
async def test_r10_deducted_eps_cannot_be_substituted_with_basic_or_diluted(original_pipeline) -> None:
    fixture = original_pipeline
    fixture.install([
        "合并利润表", "单位：元 币种：人民币", "| 项目 | 2025年半年度 |",
        "| 基本每股收益（元/股） | 36.18 |", "| 稀释每股收益（元/股） | 36.18 |",
    ])
    result = await _chat(fixture, "2025年半年报扣非基本 EPS 是多少？")
    assert result["status"] == "failed" and not result["report_facts"]
    fixture.model.assert_not_awaited()
    assert (await _chat(fixture, "2025年半年报基本 EPS"))["report_facts"][0]["metric"] == "eps"


@pytest.mark.parametrize("variant,expected", [
    ("official", "36.17"), ("unknown", None), ("period", None), ("label", None), ("parent", None),
])
def test_r10_disclosed_deducted_eps_requires_named_table_period_and_full_label(original_pipeline, variant, expected) -> None:
    fixture = original_pipeline
    content = "\n".join([
        "七、公司主要会计数据和财务指标" if variant != "unknown" else "财务报表附注",
        "单位：元    币种：人民币", "(二) 主要财务指标",
        "    主要财务指标           本报告期         上年同期        本报告期比上年",
        "                    （1－6月）                    同期增减(%)" if variant != "period" else "                    （1－3月）",
        *(["母公司"] if variant == "parent" else []),
        "扣除非经常性损益后的基本每股收       36.17         33.17         9.04",
        "益（元／股）" if variant != "label" else "益（万元）",
    ])
    context = {
        "report_id": fixture.doc.id, "ts_code": fixture.doc.ts_code, "report_year": 2025, "report_type": "semi",
        "period_end": "2025-06-30", "disclosure_date": fixture.doc.disclosure_date, "pdf_url": fixture.doc.pdf_url,
    }
    revision = VerifiedReportRevision(fixture.doc.id, fixture.doc.ts_code, fixture.doc.file_sha256, fixture.doc.pdf_url, ((5, content),))
    candidates = collect_report_facts(context, revision, _CUTOFF)
    facts = select_report_facts("2025年半年报扣非基本EPS", context, candidates)
    if expected is None:
        assert not facts
    else:
        assert str(facts[0].value) == expected
        assert facts[0].scope == "issuer_disclosed"
        assert facts[0].evidence[0].line_index == 6
        assert not select_report_facts("2025年半年报合并口径扣非基本EPS", context, candidates)


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["report", "company_v2"])
@pytest.mark.parametrize("scenario", ["tampered", "missing_hash", "unavailable", "new_revision", "invalid_pdf"])
async def test_r10_recover_registered_pdf_without_weakening_integrity(
    original_pipeline, monkeypatch, tmp_path, entry, scenario,
) -> None:
    fixture = original_pipeline
    original = fixture.path.read_bytes()
    digest = fixture.doc.file_sha256
    fixture.doc.download_status = "downloaded"
    fixture.path.write_bytes(b"%PDF- damaged")
    if scenario in {"missing_hash", "invalid_pdf"}:
        fixture.doc.file_sha256 = None
    body = original if scenario != "invalid_pdf" else b"%PDF- invalid provider content"
    if scenario == "new_revision":
        replacement = tmp_path / "provider.pdf"
        _write_pdf(replacement, [_COVER, [*_CASHFLOW[:-1], _FAKE_ROW]])
        body = replacement.read_bytes()
    http_requests = []

    def serve(request: httpx.Request) -> httpx.Response:
        http_requests.append(request)
        return httpx.Response(503 if scenario == "unavailable" else 200, content=body, headers={"content-type": "application/pdf"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(serve), **kwargs))
    db = ReportRows(fixture.doc)
    db.commit, db.rollback = AsyncMock(), AsyncMock()
    service = ReportPdfDownloadService(tmp_path) if entry == "report" else CompanyV2ReportPdfService(tmp_path)
    download = service.download if entry == "report" else service.download_report
    result = await download(fixture.doc.id, db)
    assert len(http_requests) == 1 and str(http_requests[0].url) == fixture.doc.pdf_url
    assert not list(tmp_path.glob(".report-*.tmp"))
    if scenario in {"tampered", "missing_hash"}:
        assert result["status"] == "downloaded"
        assert fixture.doc.file_sha256 == digest
        assert Path(fixture.doc.local_path).read_bytes() == original
        await download(fixture.doc.id, db)
        assert len(http_requests) == 1
        assert (await _chat(fixture))["status"] == "completed"
    else:
        assert result["status"] in {"failed", "download_failed"}
        assert fixture.doc.local_path == str(fixture.path)
        assert fixture.doc.file_sha256 == (None if scenario == "invalid_pdf" else digest)
        assert not (await _chat(fixture))["report_facts"]


@pytest.mark.asyncio
async def test_r10_two_download_entries_share_one_recovery_transaction(original_pipeline, isolated_pg, monkeypatch, tmp_path) -> None:
    sessions, sqlstates = isolated_pg
    fixture = original_pipeline
    original = fixture.path.read_bytes()
    fixture.doc.download_status = "downloaded"
    fixture.path.write_bytes(b"%PDF- damaged")
    async with sessions.begin() as db:
        connection = await db.connection()
        await connection.run_sync(ReportDocument.__table__.create)
        db.add(fixture.doc)

    calls = 0
    requested, release = asyncio.Event(), asyncio.Event()

    async def serve(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        requested.set()
        await asyncio.wait_for(release.wait(), 5)
        return httpx.Response(200, content=original, headers={"content-type": "application/pdf"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(serve), **kwargs))

    async def main_download() -> dict:
        async with sessions() as db:
            return await ReportPdfDownloadService(tmp_path).download(fixture.doc.id, db)

    async def company_download() -> dict:
        await requested.wait()
        async with sessions() as db:
            return await CompanyV2ReportPdfService(tmp_path).download_report(fixture.doc.id, db)

    async with asyncio.TaskGroup() as tasks:
        main = tasks.create_task(main_download())
        company = tasks.create_task(company_download())
        await asyncio.wait_for(requested.wait(), 5)
        await asyncio.sleep(0.05)
        assert not company.done() and calls == 1
        release.set()
    assert main.result()["status"] == "downloaded" and company.result()["ok"]
    assert calls == 1 and not sqlstates
    async with sessions() as db:
        recovered = await db.get(ReportDocument, fixture.doc.id)
        assert recovered.file_sha256 == fixture.doc.file_sha256
        assert Path(recovered.local_path).read_bytes() == original
