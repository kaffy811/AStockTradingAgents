"""Independent completion-contract, full-page, and immutable-evidence regressions."""
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from pypdf import PdfReader

from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision, ReportSection
from app.models.report_document import ReportDocument
from app.models.stock_master import StockMaster
from app.services.full_report.contracts import ModuleResult, PageRecord, RequirementResult, assess_completion
from app.services.full_report.formulas import calculate
from app.services.full_report.financial_cells import statement_cells
from app.services.full_report.parser import extract_full_report
from app.services.full_report.preparation import prepare_report_evidence, read_page_artifact
from app.services.full_report.templates import module_requirements
from app.services.report_fact_publication import collect_report_facts
from app.services.verified_report_revision import VerifiedReportRevision
from tests.test_chat_review_r9 import _write_pdf
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def _complete_input() -> dict:
    pages = [PageRecord(physical_page=number, text_sha256="a" * 64, quality_status="native_text",
                        classification="substantive", classification_reason="reviewed native content",
                        section_id="business", processing_status="analyzed") for number in range(1, 22)]
    modules = [ModuleResult(module_id=module, requirements=[
        RequirementResult(requirement_id=requirement, status="analyzed", claim_ids=[f"{module}-{requirement}"])
        for requirement in requirements
    ]) for module, requirements in module_requirements("non_financial").items()]
    return dict(physical_pages=21, pages=pages, template="non_financial", modules=modules,
                validated_claim_ids={claim for module in modules for row in module.requirements for claim in row.claim_ids},
                validated_evidence_ids={"evidence"}, approved_applicability_rules=set(), critical_conflicts=[], blocking_gaps=[],
                identity_validated=True, independent_review_passed=True, artifact_persisted=True)


def test_completion_is_computed_from_all_pages_and_all_requirements():
    args = _complete_input()
    assert assess_completion(**args)["quality_status"] == "complete"
    args["pages"] = args["pages"][:16]
    result = assess_completion(**args)
    assert result["quality_status"] != "complete" and "PAGE_INVENTORY_INCOMPLETE" in result["gaps"]


@pytest.mark.parametrize("failure", ["duplicate_page", "ocr", "unclassified", "unfinished", "module", "claim", "review", "conflict", "persistence"])
def test_quality_gate_fails_closed_on_independent_missing_work(failure):
    args = _complete_input()
    if failure == "duplicate_page":
        args["pages"][-1] = args["pages"][0]
    elif failure in {"ocr", "unclassified", "unfinished"}:
        changes = {"ocr": {"quality_status": "ocr_required"}, "unclassified": {"section_id": "unclassified"},
                   "unfinished": {"processing_status": "awaiting_analysis"}}[failure]
        args["pages"][-1] = args["pages"][-1].model_copy(update=changes)
    elif failure == "module":
        args["modules"] = args["modules"][:-1]
    elif failure == "claim":
        args["validated_claim_ids"] = set()
    elif failure == "review":
        args["independent_review_passed"] = False
    elif failure == "conflict":
        args["critical_conflicts"] = ["conflicting_unit"]
    else:
        args["artifact_persisted"] = False
    assert assess_completion(**args)["quality_status"] != "complete"


def test_not_disclosed_requires_full_check_scope_and_cannot_hide_a_missing_statement():
    args = _complete_input()
    module = args["modules"][1]
    replacement = RequirementResult(requirement_id="income_statement", status="not_disclosed", reason="not found",
                                    checked_evidence_ids=["evidence"], checked_pages=list(range(1, 22)))
    args["modules"][1] = module.model_copy(update={"requirements": [replacement, *module.requirements[1:]]})
    assert assess_completion(**args)["quality_status"] != "complete"


def test_parser_registers_tail_pages_and_does_not_call_parsing_analysis(tmp_path):
    pdf = tmp_path / "long.pdf"
    _write_pdf(pdf, [["第十一节 财务附注", f"第{number}页应收账款与经营风险的原文依据。" * 8] for number in range(1, 24)])
    result = extract_full_report(pdf.read_bytes())
    assert result["physical_pages"] == 23
    assert [page["physical_page"] for page in result["pages"]] == list(range(1, 24))
    assert "第23页" in result["pages"][-1]["text"]
    assert all(page["processing_status"] == "awaiting_analysis" for page in result["pages"])


def test_bank_requirements_are_distinct_and_unknown_templates_are_rejected():
    bank = module_requirements("bank")
    assert "capital_adequacy" in bank["M06"] and "bank_funding_flows" in bank["M04"]
    assert "profit_reconciliation" not in bank["M04"]
    with pytest.raises(ValueError, match="TEMPLATE_UNSUPPORTED"):
        module_requirements("insurance")


@pytest.mark.asyncio
async def test_registered_real_bank_report_persists_all_pages_and_detects_missing_artifact(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_PDF_DIR", str(tmp_path))
    source = Path(__file__).parent / "fixtures/cmb_2026q1.pdf"
    original = tmp_path / "bank.pdf"
    original.write_bytes(source.read_bytes())
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            for model in (ReportDocument, StockMaster, ReportRevision, ReportEvidenceBuild, ReportSection, ReportPageArtifact):
                await conn.run_sync(model.__table__.create)
        async with sessions.begin() as db:
            db.add(ReportDocument(id=1, ts_code="600036.SH", report_year=2026, report_type="q1", period_end="2026-03-31",
                                  title="招商银行2026年第一季度报告", disclosure_date="2026-04-29",
                                  pdf_url="https://static.cninfo.com.cn/finalpage/2026-04-29/1225231394.PDF",
                                  local_path=str(original), file_sha256=hashlib.sha256(original.read_bytes()).hexdigest()))
        cutoff = datetime(2026, 11, 1, tzinfo=timezone.utc)
        result = await prepare_report_evidence(1, "600036.SH", as_of=cutoff, template="bank", sessions=sessions)
        assert result["physical_pages"] > 16 and result["quality_status"] == "pending"
        async with sessions() as db:
            build = await db.get(ReportEvidenceBuild, result["build_id"])
            revision = await db.get(ReportRevision, result["revision_id"])
            original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            assert revision.sha256 == original_hash == revision.metadata_snapshot["sha256"]
            archive = tmp_path / revision.stored_object_key
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == original_hash
            rows = (await db.scalars(select(ReportPageArtifact).order_by(ReportPageArtifact.physical_page))).all()
            assert len(rows) == result["physical_pages"] and rows[-1].physical_page == len(rows)
            assert build.manifest["analysis_quality"] == "pending"
            assert build.manifest["completion_assessment"]["quality_status"] != "complete"
            assert read_page_artifact(rows[-1].storage_key, rows[-1].payload_sha256)["physical_page"] == len(rows)
            missing = tmp_path / ".full-report" / rows[-1].storage_key
        replay = await prepare_report_evidence(1, "600036.SH", as_of=cutoff, template="bank", sessions=sessions)
        assert replay["reused"] and replay["build_id"] == result["build_id"]
        archive.write_bytes(b"%PDF-corrupted-archive")
        with pytest.raises(ValueError, match="EVIDENCE_INTEGRITY_FAILURE"):
            await prepare_report_evidence(1, "600036.SH", as_of=cutoff, template="bank", sessions=sessions)
        archive.write_bytes(source.read_bytes())
        missing.unlink()
        with pytest.raises(OSError):
            await prepare_report_evidence(1, "600036.SH", as_of=cutoff, template="bank", sessions=sessions)
    finally:
        await engine.dispose()


def test_registered_formulas_enforce_scope_period_and_positive_denominator():
    from app.services.report_fact_publication import EvidenceRow, ReportFact
    from datetime import date

    evidence = EvidenceRow(
        evidence_id="a" * 64, report_id=1, report_type="q3", metric="revenue", chunk_id="page2",
        row_index=1, line_index=1, pdf_sha256="b" * 64, extraction_version="test", column_index=1,
        page_start=2, raw_value="100", raw_unit="元", period_start=date(2025, 1, 1), period_end=date(2025, 9, 30),
    )
    revenue = ReportFact(fact_id="a" * 64, ts_code="600519.SH", metric="revenue", period_start=date(2025, 1, 1),
                         period_end=date(2025, 9, 30), basis="cumulative", scope="consolidated", currency="CNY",
                         unit="CNY", value=Decimal("100"), evidence=(evidence,))
    profit = revenue.model_copy(update={"metric": "parent_net_profit", "value": Decimal("25"), "fact_id": "c" * 64})
    result = calculate("parent_profit_margin", (profit, revenue), template="non_financial")
    assert result["value_decimal"] == "25.000000" and result["unit"] == "percent"
    assert result["operand_fact_ids"] == [profit.fact_id, revenue.fact_id]
    for template, right, expected in (
        ("bank", revenue, "FORMULA_NOT_APPLICABLE"),
        ("non_financial", revenue.model_copy(update={"value": Decimal("0")}), "FORMULA_NONPOSITIVE_DENOMINATOR"),
        ("non_financial", revenue.model_copy(update={"value": Decimal("-1")}), "FORMULA_NONPOSITIVE_DENOMINATOR"),
        ("non_financial", revenue.model_copy(update={"scope": "issuer_disclosed"}), "FORMULA_SCOPE_OR_UNIT_MISMATCH"),
        ("non_financial", revenue.model_copy(update={"period_end": date(2025, 6, 30)}), "FORMULA_PERIOD_MISMATCH"),
    ):
        with pytest.raises(ValueError, match=expected):
            calculate("parent_profit_margin", (profit, right), template=template)


def test_full_statement_preserves_comparatives_revenue_definitions_and_currency_note():
    context = {"report_year": 2024, "period_end": "2024-12-31", "report_type": "annual"}
    pages = (
        (119, "合并利润表\n单位:千元\n项目  2024年度  2023年度\n一、营业总收入  100  90\n其中:营业收入  80  70\n五、净利润  25  20\n1.归属于母公司股东的净利润  22  18"),
        (137, "本公司编制本财务报表时所采用的货币为人民币。"),
    )
    revision = VerifiedReportRevision(1, "300750.SZ", "a" * 64, "https://static.cninfo.com.cn/report.pdf", pages)
    facts, provenance = statement_cells(context, revision)
    assert {(fact.metric, fact.period_end.year, fact.value) for fact in facts} == {
        ("total_revenue", 2024, Decimal("100000")), ("total_revenue", 2023, Decimal("90000")),
        ("revenue", 2024, Decimal("80000")), ("revenue", 2023, Decimal("70000")),
        ("net_profit", 2024, Decimal("25000")), ("net_profit", 2023, Decimal("20000")),
        ("parent_net_profit", 2024, Decimal("22000")), ("parent_net_profit", 2023, Decimal("18000")),
    }
    assert all(row["currency_evidence"][0]["physical_page"] == 137 for row in provenance)
    assert all(row["header"]["physical_page"] == 119 and row["unit_evidence"] and row["scope_evidence"] for row in provenance)
    assert not statement_cells(context, revision.__class__(1, "300750.SZ", "a" * 64, revision.source_url, pages[:1]))[0]


def test_real_long_annual_statement_matches_original_comparable_cells():
    directory = os.environ.get("FULL_REPORT_GOLDEN_DIR")
    if not directory:
        pytest.skip("set FULL_REPORT_GOLDEN_DIR to the hash-pinned official corpus")
    path = Path(directory) / "300750.SZ-2024-annual.pdf"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == "b4f1713d7b821eb076c102711d177fe942ccc2bc8dd171ae5d7a95799a65b0ad"
    reader = PdfReader(path)
    revision = VerifiedReportRevision(
        1, "300750.SZ", hashlib.sha256(path.read_bytes()).hexdigest(),
        "https://static.cninfo.com.cn/finalpage/2025-03-15/1222806982.PDF",
        tuple((number, reader.pages[number - 1].extract_text(extraction_mode="layout") or "")
              for number in (119, 120, 121, 122, 123, 124, 137)),
    )
    facts, provenance = statement_cells({"report_year": 2024, "period_end": "2024-12-31", "report_type": "annual"}, revision)
    for metric, page, current, previous in (
        ("revenue", 119, "362012554000", "400917045000"),
        ("total_revenue", 119, "362012554000", "400917045000"),
        ("parent_net_profit", 120, "50744682000", "44121248000"),
        ("net_profit", 120, "54006794000", "46761034000"),
        ("operating_cashflow", 123, "96990345000", "92826124000"),
    ):
        matched = [fact for fact in facts if fact.metric == metric]
        assert {(fact.period_end.year, str(fact.value)) for fact in matched} == {(2024, current), (2023, previous)}
        assert all(fact.evidence[0].page_start == page and fact.evidence[0].raw_unit == "千元" for fact in matched)
    assert all(row["currency_evidence"][0]["physical_page"] == 137 for row in provenance)


@pytest.mark.asyncio
@pytest.mark.parametrize("directory_name", ["平安银行", "错误公司", "ambiguous"])
async def test_report_without_printed_code_requires_exact_unique_registered_issuer(tmp_path, monkeypatch, directory_name):
    directory = os.environ.get("FULL_REPORT_GOLDEN_DIR")
    if not directory:
        pytest.skip("set FULL_REPORT_GOLDEN_DIR to the hash-pinned official corpus")
    monkeypatch.setenv("REPORT_PDF_DIR", str(tmp_path))
    original = tmp_path / "bank.pdf"
    original.write_bytes((Path(directory) / "000001.SZ-2024-q1.pdf").read_bytes())
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            for model in (ReportDocument, StockMaster, ReportRevision, ReportEvidenceBuild, ReportSection, ReportPageArtifact):
                await conn.run_sync(model.__table__.create)
        async with sessions.begin() as db:
            db.add(StockMaster(market="CN", symbol="000001", name="平安银行" if directory_name == "ambiguous" else directory_name,
                               exchange="SZSE", source="official-test-directory"))
            if directory_name == "ambiguous":
                db.add(StockMaster(market="CN", symbol="000002", name="平安银行", source="official-test-directory"))
            db.add(ReportDocument(id=8, ts_code="000001.SZ", report_year=2024, report_type="q1", period_end="2024-03-31",
                                  title="平安银行2024年第一季度报告", disclosure_date="2024-04-20",
                                  pdf_url="https://static.cninfo.com.cn/finalpage/2024-04-20/1219698844.PDF",
                                  local_path=str(original), file_sha256=hashlib.sha256(original.read_bytes()).hexdigest()))
        request = prepare_report_evidence(8, "000001.SZ", as_of=datetime.now(timezone.utc), template="bank", sessions=sessions)
        if directory_name == "平安银行":
            result = await request
            async with sessions() as db:
                assert (await db.get(ReportEvidenceBuild, result["build_id"])).manifest["identity_method"] == "exact_unique_registered_issuer"
        else:
            with pytest.raises(ValueError, match="REPORT_IDENTITY_MISMATCH"):
                await request
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_revision_is_immutable_and_migration_can_reverse(isolated_pg):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory
    from sqlalchemy import text, update
    from sqlalchemy.exc import IntegrityError

    sessions, _ = isolated_pg
    engine = sessions.kw["bind"]
    script = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic")).get_revision("z4a5b6c7d8e9").module

    def install(connection):
        ReportDocument.__table__.create(connection)
        with Operations.context(MigrationContext.configure(connection)):
            script.upgrade()

    async with engine.begin() as conn:
        await conn.run_sync(install)
    async with sessions.begin() as db:
        db.add(ReportDocument(id=901, ts_code="600519.SH", report_year=2024, report_type="annual"))
        await db.flush()
        db.add(ReportRevision(revision_id="a" * 64, report_id=901, ts_code="600519.SH", sha256="b" * 64,
                              source_url="https://static.cninfo.com.cn/report.pdf", stored_object_key="fixture.pdf", metadata_snapshot={}))
        await db.flush()
        # A rule or financial-cell extractor change creates a distinct immutable build.
        for build_id, rule in (("c" * 64, "v1"), ("d" * 64, "v2")):
            db.add(ReportEvidenceBuild(build_id=build_id, revision_id="a" * 64, parser_version="native-v1",
                                       template="bank", template_version="draft-v1", physical_pages=1,
                                       payload_sha256="e" * 64, manifest={"financial_rule": rule}))
    async with sessions() as db:
        with pytest.raises(IntegrityError, match="FULL_REPORT_EVIDENCE_IMMUTABLE"):
            await db.execute(update(ReportRevision).values(sha256="c" * 64))
        await db.rollback()
        assert (await db.get(ReportRevision, "a" * 64)).sha256 == "b" * 64
        assert (await db.get(ReportEvidenceBuild, "c" * 64)).manifest != (await db.get(ReportEvidenceBuild, "d" * 64)).manifest
        assert await db.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'immutable_evidence' AND tgrelid IN "
                                    "('report_revisions'::regclass,'report_evidence_builds'::regclass,'report_page_artifacts'::regclass,'report_sections'::regclass)")) == 4

    def reverse(connection):
        with Operations.context(MigrationContext.configure(connection)):
            script.downgrade()
            script.upgrade()

    async with engine.begin() as conn:
        await conn.run_sync(reverse)
