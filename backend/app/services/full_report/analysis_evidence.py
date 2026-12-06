"""Freeze every page/block before generation; no retrieval/top-k or silent clipping."""
from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.full_report_evidence import ReportSection
from app.services.full_report import reviews
from app.services.full_report.analysis_contracts import ANALYSIS_VERSION, BUNDLE_VERSION, PROMPT_VERSION
from app.services.full_report.parser import digest
from app.services.full_report.preparation import read_page_artifact
from app.services.full_report.preparation import _financial_inventory
from app.services.full_report.analysis_validation import VALIDATOR_VERSION
from app.services.report_fact_publication import ReportFact
from app.services.full_report.formulas import FORMULA_VERSION, calculate
from app.services.full_report.source_coverage import SOURCE_COVERAGE_VERSION, page_sources, redacted, verify_source_coverage
from app.services.full_report.source_quality import machine_ready, financial_native
from app.services.verified_report_revision import VerifiedReportRevision
from datetime import datetime, timezone

MAX_UNIT_CHARS = 18000
MAX_SEGMENT_CHARS = 3500


def processor_fingerprint() -> str:
    root = Path(__file__).parent
    files = {f"full_report/{p.name}":p for p in root.glob('*.py')}
    files['full_report/beta_pilot_cases.json'] = root / 'beta_pilot_cases.json'
    files['full_report/page_recovery_registry.json'] = root / 'page_recovery_registry.json'
    for name in ('llm/gemini_client.py','llm/factory.py','models/full_report_analysis.py',
                 'routers/full_report_analysis.py','routers/full_report_beta.py','models/full_report_beta.py',
                 'routers/full_report_user.py','models/full_report_user_job.py',
                 'core/full_analysis_h2_schema.py',
                 'routers/report_discovery.py','core/config.py',
                 'services/security_entity_resolver.py','services/report_period.py','services/report_fact_publication.py',
                 'services/report_derived_fact_service.py','services/report_pdf_storage.py'):
        files[name] = root.parents[1] / name
    return digest({name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in files.items()})


PROCESSOR_AT_IMPORT = processor_fingerprint()


def _raw_cells_match(fact: ReportFact, provenance: dict[str, Any]) -> bool:
    scales = {'元':1,'千元':1000,'万元':10000,'百万元':1000000,'亿元':100000000,'元/股':1,'%':1}
    if fact.unit != 'percent' and fact.currency != 'CNY':
        return False
    for evidence in fact.evidence:
        origin = provenance.get(evidence.evidence_id, {})
        if origin.get('disclosure_location') != 'primary_statement' or origin.get('consolidation_scope') != fact.scope:
            return False
        column = evidence.column_index
        header = origin.get('header')
        headers = header.get('column_path') if isinstance(header, dict) else None
        if (not isinstance(headers, list) or not headers or not all(isinstance(h, str) and h.strip() for h in headers)
                or type(column) is not int or column < 1 or column > len(headers)
                or origin.get('selected_column_index') != column
                or origin.get('selected_period') != [str(evidence.period_start), str(evidence.period_end)]
                or evidence.period_end != fact.period_end
                or (fact.basis != 'point_in_time' and evidence.period_start != fact.period_start)
                or not origin.get('unit_evidence') or not origin.get('scope_evidence')
                or not origin.get('currency_evidence') or not origin.get('raw_label') or not origin.get('raw_row')):
            return False
        try:
            raw = Decimal(evidence.raw_value.replace(',', ''))
            if not raw.is_finite() or raw * scales[evidence.raw_unit] != fact.value:
                return False
        except (InvalidOperation, KeyError):
            return False
    return True


def redact_contacts(text: str) -> str:
    return redacted(text)[0]


def make_bundle(manifest: dict[str, Any], pages: list[dict[str, Any]], identity: dict[str, Any],
                binding: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, Any]:
    if processor_fingerprint() != PROCESSOR_AT_IMPORT:
        raise reviews.ReviewError("ANALYSIS_PROCESS_RESTART_REQUIRED", 503)
    if [p["physical_page"] for p in pages] != list(range(1, len(pages) + 1)):
        raise reviews.ReviewError("ANALYSIS_PAGE_INVENTORY_INCOMPLETE")
    segments: list[dict[str, Any]] = []
    page_ledger = []
    gaps = []
    for page in pages:
        number = page["physical_page"]
        quality = page["quality_status"]
        block_text = []
        blocks = page.get("blocks", [])
        page_segments, source_ledger = page_sources(page, MAX_SEGMENT_CHARS)
        segments.extend(page_segments)
        block_text = [segment["ref"] for segment in page_segments]
        page_ledger.append({"physical_page": number, "quality_status": quality, "refs": block_text,
                            "text_sha256": page.get('text_sha256'), 'source_validation': page.get('source_validation'),
                            "printed_page": page.get("printed_page"), "source_coverage": source_ledger,
                            "source_sha256": digest(page),
                            "block_ids": [b["block_id"] for b in blocks]})
        if not machine_ready(page, binding.get('pdf_sha256')):
            gaps.append({"code": "PAGE_QUALITY_REVIEW_REQUIRED", "page": number, "quality": quality})
        if not block_text and quality != "blank":
            gaps.append({"code": "PAGE_HAS_NO_MODEL_READABLE_TEXT", "page": number})
    units = []
    current: list[dict[str, Any]] = []
    size = 0
    for segment in segments:
        if current and size + len(segment["text"]) > MAX_UNIT_CHARS:
            units.append({"unit_id": digest(current), "segments": current})
            current, size = [], 0
        current.append(segment)
        size += len(segment["text"])
    if current:
        units.append({"unit_id": digest(current), "segments": current})
    provenance = {row["evidence_id"]: row for row in manifest.get("financial_cell_provenance", [])}
    # Re-read table headers/selected cells from hash-checked original page
    # artifacts. Candidate metadata is never its own independent confirmation.
    expected_facts, expected_provenance = {}, {}
    if all(identity.get(k) is not None for k in ('report_year', 'report_type', 'period_end', 'report_id', 'ts_code')):
        original_revision = VerifiedReportRevision(identity['report_id'], identity['ts_code'], binding['pdf_sha256'],
            identity.get('pdf_url', ''), tuple((p['physical_page'], p.get('text', ''))
                                             for p in pages if financial_native(p)))
        expected, _, origins = _financial_inventory(identity, original_revision, datetime.now(timezone.utc), pages=pages)
        expected_facts = {r['fact']['fact_id']: r['fact'] for r in expected if r['verification_status'] == 'verified'}
        expected_provenance = {o['evidence_id']: o for o in origins}
    facts = {}
    for item in manifest["facts"]:
        if item["verification_status"] != "verified":
            continue
        try:
            fact = ReportFact.model_validate(item["fact"])
            if (digest(fact.model_dump(mode='json')) != digest(expected_facts.get(fact.fact_id))
                    or any(digest(provenance.get(e.evidence_id)) != digest(expected_provenance.get(e.evidence_id))
                           for e in fact.evidence)):
                raise ValueError('ORIGINAL_PAGE_CELL_BINDING_MISMATCH')
            if (not fact.value.is_finite() or not _raw_cells_match(fact, provenance)
                    or fact.ts_code != identity.get("ts_code") or not fact.evidence
                    or fact.operation != "reported" or any(
                        e.pdf_sha256 != binding.get("pdf_sha256") or e.report_id != identity.get("report_id")
                        or e.metric != fact.metric or not e.page_start or e.page_start > len(pages)
                        or e.evidence_id not in provenance for e in fact.evidence)):
                raise ValueError("FACT_SOURCE_BINDING_INVALID")
            facts[fact.fact_id] = fact.model_dump(mode="json")
        except (ValidationError, ValueError) as exc:
            gaps.append({"code": "MACHINE_FACT_ADMISSION_REJECTED", "fact_id": item["fact"].get("fact_id"),
                         "reason_code": 'ORIGINAL_PAGE_CELL_BINDING_MISMATCH'
                         if str(exc) == 'ORIGINAL_PAGE_CELL_BINDING_MISMATCH' else 'FACT_SOURCE_BINDING_INVALID'})
    calculations = []
    parsed_facts = [ReportFact.model_validate(f) for f in facts.values()]
    for formula, left_metric, right_metric in (("parent_profit_margin", "parent_net_profit", "revenue"),
                                               ("operating_cash_conversion", "operating_cashflow", "parent_net_profit"),
                                               ("consolidated_operating_cash_conversion", "operating_cashflow", "net_profit")):
        for left in (f for f in parsed_facts if f.metric == left_metric):
            for right in (f for f in parsed_facts if f.metric == right_metric):
                try:
                    calculation = calculate(formula, (left, right), template=manifest["template"])
                    calculations.append({**calculation, "operands": [facts[left.fact_id], facts[right.fact_id]]})
                except ValueError:
                    continue
    for current in parsed_facts:
        if str(current.period_end) != identity.get("period_end"):
            continue
        for previous in parsed_facts:
            try:
                calculation = calculate("year_on_year_change", (current, previous), template=manifest["template"])
                calculations.append({**calculation, "operands": [facts[current.fact_id], facts[previous.fact_id]]})
            except ValueError:
                continue
    return {"analysis_version": ANALYSIS_VERSION, "bundle_version": BUNDLE_VERSION,
            "processor_sha256": PROCESSOR_AT_IMPORT, "formula_version": FORMULA_VERSION,
            "calculations": list({c["calculation_id"]: c for c in calculations}.values()),
            "validator_version": VALIDATOR_VERSION,
            "prompt_version": PROMPT_VERSION, "audience": "internal", "release_eligible": False,
            "identity": identity, "binding": binding, "template": manifest["template"],
            "template_release_id": manifest.get("template_release_id"),
            "requirements": manifest["requirements"], "sections": sections,
            "page_ledger": page_ledger, "units": units, "facts": facts, "fact_provenance": provenance,
            "gaps": gaps + manifest.get("gaps", []), "conflicts": manifest.get("conflicts", []),
            "source_coverage_version": SOURCE_COVERAGE_VERSION,
            "review_status": "machine_verified_only_not_professionally_reviewed"}


async def freeze_bundle(db: AsyncSession, build_id: str) -> dict[str, Any]:
    context = await reviews._context(db, build_id, lock=False)
    sections = (await db.scalars(select(ReportSection).where(ReportSection.build_id == build_id)
                                .order_by(ReportSection.page_start, ReportSection.section_id))).all()
    # No model/network call here. Actual immutable page bytes are re-read before freezing.
    pages = []
    for artifact in context.pages.values():
        try:
            pages.append(await asyncio.to_thread(read_page_artifact, artifact.storage_key, artifact.payload_sha256))
        except (ValueError, OSError, RuntimeError):
            raise reviews.ReviewError("ANALYSIS_PAGE_INTEGRITY_FAILURE") from None
    return make_bundle(context.build.manifest, pages, context.revision.metadata_snapshot,
                       context.binding.model_dump(mode="json"),
                       [{"section_id": s.section_id, "title": s.title, "page_start": s.page_start,
                         "page_end": s.page_end, "classification_status": s.classification_status} for s in sections])


async def check_archived_sources(bundle: dict[str, Any], context: reviews.ReviewContext) -> None:
    pages = [await asyncio.to_thread(read_page_artifact, p.storage_key, p.payload_sha256)
             for p in context.pages.values()]
    if not verify_source_coverage(bundle, pages):
        raise reviews.ReviewError("ANALYSIS_SOURCE_DENOMINATOR_MISMATCH")
