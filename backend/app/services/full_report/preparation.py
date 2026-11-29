"""Operator-run G1 evidence preparation with short database transactions."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.database import AsyncSessionLocal
from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision, ReportSection
from app.models.report_document import ReportDocument
from app.models.stock_master import StockMaster
from app.services.full_report.contracts import PARSER_VERSION, PIPELINE_VERSION, PageRecord, assess_completion
from app.services.full_report.source_quality import financial_native
from app.services.full_report.parser import digest
from app.services.full_report.financial_cells import FINANCIAL_CELL_VERSION, statement_cells
from app.services.full_report.layout_cells import LAYOUT_CELL_VERSION, layout_statement_cells
from app.services.full_report.review_inventory import CURRENCY_REVIEW_VERSION, currency_review_inventory
from app.services.full_report.diagnostics import DIAGNOSTIC_VERSION, KEY_FIELD_REQUIREMENTS, field_diagnostics
from app.services.full_report.templates import TEMPLATE_VERSION, module_requirements
from app.services.report_document_classifier import formal_report_title
from app.services.report_fact_publication import official_report_url
from app.services.report_pdf_storage import read_report_evidence_pdf, report_pdf_roots
from app.services.report_period import canonical_report_type
from app.services.research_availability import document_available_at
from app.services.verified_report_revision import EXTRACTION_VERSION, VerifiedReportRevision

log = logging.getLogger(__name__)


async def _parse_original(report_id: int, fingerprint: str, path: str, context: dict) -> dict:
    environment = {key: value for key, value in os.environ.items() if key in {
        "PATH", "PYTHONPATH", "PYTHONHOME", "LANG", "LC_ALL", "SYSTEMROOT",
        "REPORT_PDF_DIR", "COMPANY_V2_REPORT_PDF_DIR",
    }}
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.services.full_report.parser", env=environment,
            stdin=asyncio.subprocess.PIPE, stdout=output, stderr=errors,
        )
        try:
            async with asyncio.timeout(300):
                await process.communicate(json.dumps({"report_id": report_id, "sha256": fingerprint,
                                                      "registered_path": path, "context": context}).encode())
            if output.tell() > 80 * 1024 * 1024:
                raise ValueError("RESOURCE_LIMIT")
            output.seek(0)
            try:
                result = json.load(output)
            except (ValueError, UnicodeError):
                raise ValueError("FULL_REPORT_PARSER_FAILED") from None
            if process.returncode or "error_code" in result:
                raise ValueError(result.get("error_code", "FULL_REPORT_PARSER_FAILED"))
            return result
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


def _store_page(build_id: str, page: dict) -> tuple[str, str]:
    root = report_pdf_roots()[0] / ".full-report"
    fingerprint = digest(page)
    key = f"{build_id}/{page['physical_page']}-{fingerprint}.json"
    path = root / key
    if path.parent.resolve() != path.parent:
        raise ValueError("ARTIFACT_STORAGE_INVALID")
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(page, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(content) > 4 * 1024 * 1024:
        raise ValueError("RESOURCE_LIMIT")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    return key, fingerprint


def read_page_artifact(storage_key: str, fingerprint: str) -> dict:
    root = report_pdf_roots()[0] / ".full-report"
    path = root / storage_key
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("ARTIFACT_STORAGE_INVALID")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("ARTIFACT_STORAGE_INVALID")
        content = source.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise ValueError("RESOURCE_LIMIT")
    page = json.loads(content)
    if digest(page) != fingerprint:
        raise ValueError("EVIDENCE_INTEGRITY_FAILURE")
    return page


def _financial_inventory(
    context: dict, revision: VerifiedReportRevision, as_of: datetime, *, observations: list[dict] | None = None,
    pages: list[dict] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    # The short-Q&A extractor can interpret a multi-year summary under one
    # request period. Its legacy facts must not bypass G1's explicit column,
    # currency and scope evidence. The original summary pages remain retained
    # as candidate evidence, while G1 verifies cells with its own contract.
    facts, provenance = statement_cells(context, revision, diagnostics=observations)
    if pages is not None:
        native_facts, native_provenance = layout_statement_cells(context, revision, pages, diagnostics=observations)
        facts.extend(native_facts)
        provenance.extend(native_provenance)
    facts = [fact.model_copy(update={"fact_id": digest(fact.model_dump(mode="json", exclude={"fact_id"}))}) for fact in facts]
    facts = list({fact.fact_id: fact for fact in facts}.values())
    values: dict[tuple, set] = defaultdict(set)
    for fact in facts:
        key = (fact.metric, fact.period_start, fact.period_end, fact.basis, fact.scope, fact.unit)
        values[key].add(fact.value)
    conflicted = {key for key, found in values.items() if len(found) > 1}
    records, conflicts = [], []
    for fact in facts:
        key = (fact.metric, fact.period_start, fact.period_end, fact.basis, fact.scope, fact.unit)
        record = {"fact": fact.model_dump(mode="json"), "verification_status": "conflicted" if key in conflicted else "verified"}
        records.append(record)
        if key in conflicted:
            conflicts.append({"code": "FINANCIAL_CELL_CONFLICT", "fact_id": fact.fact_id})
    return records, conflicts, provenance


def key_field_coverage(context: dict, records: list[dict]) -> dict:
    """A nonempty catalog is not proof that the key statements are covered."""
    required = KEY_FIELD_REQUIREMENTS
    usable = [row["fact"] for row in records if row["verification_status"] == "verified"
              and row["fact"]["scope"] == "consolidated" and row["fact"]["period_end"] == context["period_end"]
              and (row["fact"]["basis"] == "point_in_time" or
                   (row["fact"]["basis"] == "cumulative" and row["fact"]["period_start"] == f"{context['report_year']}-01-01"))]
    items = [{"field": name, "accepted_metrics": sorted(metrics),
              "fact_ids": [fact["fact_id"] for fact in usable if fact["metric"] in metrics]}
             for name, metrics in required.items()]
    for item in items:
        item["status"] = "covered" if item["fact_ids"] else "review_required"
    return {"rule_version": "g1-key-current-consolidated-v2-separate-income", "items": items,
            "covered": sum(item["status"] == "covered" for item in items), "required": len(items),
            "complete": all(item["status"] == "covered" for item in items)}


async def prepare_report_evidence(
    report_id: int, ts_code: str, *, as_of: datetime, template: str, sessions: Any = AsyncSessionLocal,
    template_release_id: str | None = None,
) -> dict:
    requirements = module_requirements(template)
    template_version = TEMPLATE_VERSION
    if not re.fullmatch(r"\d{6}\.(?:SH|SZ|BJ)", ts_code):
        raise ValueError("UNSUPPORTED_MARKET")
    if as_of.tzinfo is None or as_of > datetime.now(timezone.utc):
        raise ValueError("REPORT_NOT_AVAILABLE_AS_OF")
    async with sessions() as db:
        document = await db.get(ReportDocument, report_id)
        if document is None:
            raise ValueError("REPORT_NOT_FOUND")
        if document.ts_code != ts_code:
            raise ValueError("REPORT_SYMBOL_MISMATCH")
        title_period = formal_report_title(document.title)
        if title_period != (document.report_year, "semi_annual" if canonical_report_type(document.report_type) == "semi" else document.report_type):
            raise ValueError("FORMAL_REPORT_REQUIRED")
        context = {"report_id": document.id, "ts_code": document.ts_code, "market": "CN",
                   "report_year": document.report_year, "report_type": canonical_report_type(document.report_type),
                   "period_end": document.period_end, "disclosure_date": document.disclosure_date,
                   "pdf_url": document.pdf_url, "title": document.title}
        if template_release_id is not None:
            from app.services.full_report.template_releases import resolve
            release = await resolve(db, template_release_id)
            if (release.payload["template"] != template or release.payload["report_type"] != context["report_type"]
                    or digest(release.payload["requirements"]) != digest(requirements)):
                raise ValueError("TEMPLATE_RELEASE_SCOPE_MISMATCH")
            template_version = release.version
        issuer = (await db.scalars(select(StockMaster).where(
            StockMaster.market == "CN", StockMaster.symbol == ts_code.split(".")[0], StockMaster.status == "active",
        ))).first()
        if issuer and await db.scalar(select(func.count()).select_from(StockMaster).where(
            StockMaster.market == "CN", StockMaster.name == issuer.name, StockMaster.status == "active",
        )) == 1:
            context["issuer_name"] = issuer.name
            context["issuer_name_source"] = issuer.source
        available = document_available_at(context, document.disclosure_date, "CN")
        if available is None or available > as_of:
            raise ValueError("REPORT_NOT_AVAILABLE_AS_OF")
        pdf_sha256, original_path = document.file_sha256, document.local_path
        source_url = official_report_url(document.pdf_url)
        if not (
            pdf_sha256 and re.fullmatch(r"[a-f0-9]{64}", pdf_sha256) and original_path
            and source_url and source_url.startswith("https://")
        ):
            raise ValueError("SOURCE_UNAVAILABLE")
    # The long parser runs after releasing the document query's connection.
    # A new revision contract leaves historical immutable rows untouched, including
    # early builds whose page digest was accidentally saved as the PDF digest.
    snapshot = {**context, "sha256": pdf_sha256, "available_at": available.isoformat(),
                "revision_schema_version": "full-report-revision-v2"}
    snapshot["revision_publication_verification"] = "pending_historical_version_review"
    revision_id = digest(snapshot)
    build_id = digest([revision_id, PARSER_VERSION, EXTRACTION_VERSION, FINANCIAL_CELL_VERSION, LAYOUT_CELL_VERSION, DIAGNOSTIC_VERSION, CURRENCY_REVIEW_VERSION,
                       PIPELINE_VERSION, template, template_version] + ([template_release_id] if template_release_id else []))
    async with sessions() as db:
        existing = await db.get(ReportEvidenceBuild, build_id)
        if existing:
            if digest(existing.manifest) != existing.payload_sha256:
                raise ValueError("EVIDENCE_INTEGRITY_FAILURE")
            stored_revision = await db.get(ReportRevision, revision_id)
            if (stored_revision is None or stored_revision.sha256 != pdf_sha256
                    or stored_revision.metadata_snapshot != snapshot
                    or stored_revision.stored_object_key != f".report-evidence/{report_id}/{pdf_sha256}.pdf"):
                raise ValueError("EVIDENCE_INTEGRITY_FAILURE")
            stored_pages = (await db.scalars(select(ReportPageArtifact).where(ReportPageArtifact.build_id == build_id))).all()
            if len(stored_pages) != existing.physical_pages:
                raise ValueError("PAGE_INVENTORY_INCOMPLETE")
            file_checks = [(page.storage_key, page.payload_sha256) for page in stored_pages]
            # Release the read transaction before checking persistent files.
            await db.rollback()
            if await asyncio.to_thread(read_report_evidence_pdf, report_id, pdf_sha256, registered_path=None) is None:
                raise ValueError("EVIDENCE_INTEGRITY_FAILURE")
            for storage_key, page_sha256 in file_checks:
                await asyncio.to_thread(read_page_artifact, storage_key, page_sha256)
            return {"build_id": build_id, "revision_id": revision_id, "reused": True,
                    "physical_pages": len(stored_pages), "quality_status": "pending"}
    parsed = await _parse_original(report_id, pdf_sha256, original_path, context)
    pages = parsed["pages"]
    if [page["physical_page"] for page in pages] != list(range(1, parsed["physical_pages"] + 1)):
        raise ValueError("PAGE_INVENTORY_INCOMPLETE")
    section_ids = {row["section_id"]: digest([build_id, row["section_id"]]) for row in parsed["sections"]}
    for page in pages:
        page["section_id"] = section_ids.get(page["section_id"], "unclassified")
        for block in page["blocks"]:
            block["section_id"] = section_ids.get(block["section_id"], "unclassified")
    ledger = [PageRecord.model_validate({key: page[key] for key in PageRecord.model_fields if key in page}) for page in pages]
    native_revision = VerifiedReportRevision(
        report_id, ts_code, pdf_sha256, source_url,
        tuple((page["physical_page"], page["text"]) for page in pages if financial_native(page)),
    )
    observations: list[dict] = []
    facts, conflicts, provenance = _financial_inventory(context, native_revision, as_of, observations=observations, pages=pages)
    coverage = key_field_coverage(context, facts)
    diagnostics = field_diagnostics(
        build_id=build_id, revision_id=revision_id, pdf_sha256=pdf_sha256,
        coverage=coverage, observations=observations, pages=pages, records=facts,
    )
    for item in coverage["items"]:
        if item["status"] != "covered":
            parsed["gaps"].append({"code": "KEY_FINANCIAL_FIELDS_REVIEW_REQUIRED", "field": item["field"],
                                   "reason": "NO_VERIFIED_CURRENT_CONSOLIDATED_CELL"})
    quality = assess_completion(
        physical_pages=parsed["physical_pages"], pages=ledger, template=template, modules=[],
        validated_claim_ids=set(), validated_evidence_ids=set(), approved_applicability_rules=set(),
        critical_conflicts=[row["fact_id"] for row in conflicts], identity_validated=True,
        blocking_gaps=[row["code"] for row in parsed["gaps"]],
        independent_review_passed=False, artifact_persisted=False,
    )
    manifest = {"pipeline_version": PIPELINE_VERSION, "parser_version": PARSER_VERSION,
                "fact_extraction_version": EXTRACTION_VERSION,
                "financial_cell_version": FINANCIAL_CELL_VERSION, "financial_cell_provenance": provenance,
                "layout_cell_version": LAYOUT_CELL_VERSION,
                "currency_review_inventory": currency_review_inventory(native_revision),
                "key_field_coverage": coverage,
                "field_diagnostic_version": DIAGNOSTIC_VERSION, "field_diagnostics": diagnostics,
                "template_version": template_version, "template": template, "requirements": requirements,
                "page_inventory": [page.model_dump() for page in ledger], "facts": facts,
                "gaps": parsed["gaps"], "conflicts": conflicts, "analysis_quality": "pending",
                "identity_evidence_pages": parsed["identity_evidence_pages"],
                "identity_method": parsed["identity_method"],
                "completion_assessment": quality, "data_trust": "untrusted_report_text"}
    if template_release_id:
        manifest["template_release_id"] = template_release_id
    section_rows = [{**row, "section_id": digest([build_id, row["section_id"]]), "build_id": build_id,
                     "parent_section_id": section_ids.get(row["parent_section_id"])}
                    for row in parsed["sections"]]
    page_rows = []
    for page in pages:
        storage_key, page_sha256 = await asyncio.to_thread(_store_page, build_id, page)
        page_rows.append({"page_id": digest([build_id, page["physical_page"]]), "build_id": build_id,
                          "physical_page": page["physical_page"], "section_id": page["section_id"],
                          "quality_status": page["quality_status"], "storage_key": storage_key, "payload_sha256": page_sha256})
    revision_row = {"revision_id": revision_id, "report_id": report_id, "ts_code": ts_code,
                    "sha256": pdf_sha256, "source_url": source_url, "metadata_snapshot": snapshot,
                    "stored_object_key": f".report-evidence/{report_id}/{pdf_sha256}.pdf",
                    "created_at": datetime.now(timezone.utc)}
    build_row = {"build_id": build_id, "revision_id": revision_id, "parser_version": PARSER_VERSION,
                 "template": template, "template_version": template_version,
                 "physical_pages": parsed["physical_pages"], "manifest": manifest, "payload_sha256": digest(manifest)}
    async with sessions.begin() as db:
        insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
        for model, rows in ((ReportRevision, [revision_row]), (ReportEvidenceBuild, [build_row]),
                            (ReportSection, section_rows), (ReportPageArtifact, page_rows)):
            if rows:
                await db.execute(insert(model).values(rows).on_conflict_do_nothing())
        saved = await db.get(ReportEvidenceBuild, build_id)
        if saved.payload_sha256 != build_row["payload_sha256"]:
            raise ValueError("EVIDENCE_BUILD_CONFLICT")
    log.info("Full report evidence persisted build_id=%s pages=%s gaps=%s", build_id, len(pages), len(parsed["gaps"]))
    return {"build_id": build_id, "revision_id": revision_id, "physical_pages": len(pages),
            "native_pages": sum(page.quality_status == "native_text" for page in ledger),
            "gaps": parsed["gaps"], "conflicts": conflicts, "reused": False, "quality_status": "pending"}
