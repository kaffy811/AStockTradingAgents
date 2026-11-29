"""Server-derived coverage and completion contract for a full-report analysis."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pdfminer import __version__ as pdfminer_version
from pypdf import __version__ as pypdf_version

from app.services.full_report.templates import module_requirements
from app.services.full_report.source_quality import machine_ready, registry_sha

PIPELINE_VERSION = "full-report-evidence-v1"
PARSER_VERSION = f"native-v7-bound-frontmatter-headings-hybrid-rotation-{registry_sha()[:12]}-pypdf{pypdf_version}-pdfminer{pdfminer_version}"


class PageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    physical_page: int = Field(ge=1)
    text_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    quality_status: Literal["native_text", "hybrid_text_verified", "native_layout_verified", "ocr_required", "layout_review_required", "parse_failed", "blank"]
    source_validation: dict | None = None
    classification: Literal["substantive", "blank", "unknown"]
    classification_reason: str
    section_id: str
    processing_status: Literal["awaiting_analysis", "analyzed", "failed"] = "awaiting_analysis"


class RequirementResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    requirement_id: str
    status: Literal["analyzed", "not_disclosed", "not_applicable", "insufficient_evidence", "conflicted"]
    claim_ids: list[str] = Field(default_factory=list)
    checked_evidence_ids: list[str] = Field(default_factory=list)
    checked_pages: list[int] = Field(default_factory=list)
    reason: str = ""
    applicability_rule: str | None = None


class ModuleResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    module_id: str
    requirements: list[RequirementResult]


def assess_completion(
    *, physical_pages: int, pages: list[PageRecord], template: str, modules: list[ModuleResult],
    validated_claim_ids: set[str], validated_evidence_ids: set[str],
    approved_applicability_rules: set[str], critical_conflicts: list[str], blocking_gaps: list[str],
    identity_validated: bool, independent_review_passed: bool, artifact_persisted: bool,
) -> dict:
    """All denominators come from the page ledger and the versioned requirement registry."""
    requirements = module_requirements(template)
    numbers = [page.physical_page for page in pages]
    inventory_valid = physical_pages > 0 and sorted(numbers) == list(range(1, physical_pages + 1))
    gaps = []
    if not inventory_valid:
        gaps.append("PAGE_INVENTORY_INCOMPLETE")
    content = [page for page in pages if page.classification != "blank"]
    processed = [page for page in content if (
        page.classification == "substantive" and machine_ready(page.model_dump())
        and page.processing_status == "analyzed" and page.section_id != "unclassified"
    )]
    if len(processed) != len(content) or not content:
        gaps.append("CONTENT_PROCESSING_INCOMPLETE")
    if any(page.classification == "blank" and page.quality_status != "blank" for page in pages):
        gaps.append("INVALID_PAGE_EXCLUSION")
    if any(page.quality_status in {"ocr_required", "layout_review_required", "parse_failed"} for page in pages):
        gaps.append("PAGE_REVIEW_REQUIRED")
    supplied = {module.module_id: module for module in modules}
    completed = 0
    applicable = len(requirements)
    if len(supplied) != len(modules) or set(supplied) - set(requirements):
        gaps.append("MODULE_CATALOG_INVALID")
    for module_id, expected in requirements.items():
        module = supplied.get(module_id)
        rows = {row.requirement_id: row for row in module.requirements} if module else {}
        valid = bool(module and len(rows) == len(module.requirements) and set(rows) == set(expected))
        for row in rows.values():
            if row.status == "analyzed":
                valid &= bool(row.claim_ids and set(row.claim_ids) <= validated_claim_ids)
            elif row.status == "not_disclosed":
                valid &= bool(
                    row.reason and row.checked_evidence_ids and set(row.checked_evidence_ids) <= validated_evidence_ids
                    and set(row.checked_pages) == {page.physical_page for page in content}
                    and row.requirement_id not in {"income_statement", "cashflow_statement", "balance_sheet"}
                )
            elif row.status == "not_applicable":
                valid &= bool(row.reason and row.applicability_rule in approved_applicability_rules
                              and row.requirement_id not in {"income_statement", "cashflow_statement", "balance_sheet"})
            else:
                valid = False
        # Synthesis must contain actual reviewed claims for all four required groups.
        if module_id == "M10":
            valid &= bool(rows and all(row.status == "analyzed" for row in rows.values()))
        if valid and all(row.status == "not_applicable" for row in rows.values()):
            applicable -= 1
        elif valid:
            completed += 1
        else:
            gaps.append(f"MODULE_INCOMPLETE:{module_id}")
    if not identity_validated:
        gaps.append("REVISION_IDENTITY_UNVERIFIED")
    if critical_conflicts:
        gaps.append("CRITICAL_CONFLICTS_UNRESOLVED")
    gaps.extend(blocking_gaps)
    if not independent_review_passed:
        gaps.append("INDEPENDENT_REVIEW_PENDING")
    if not artifact_persisted:
        gaps.append("ARTIFACT_NOT_PERSISTED")
    return {
        "quality_status": "complete" if not gaps else "partial" if validated_claim_ids else "insufficient",
        "physical_pages": physical_pages, "inventoried_pages": len(set(numbers)),
        "content_pages": len(content), "processed_content_pages": len(processed),
        "applicable_modules": applicable, "completed_modules": completed, "gaps": gaps,
    }
