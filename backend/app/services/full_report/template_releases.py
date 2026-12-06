"""Explicit admin activation of an independently signed, exact template config.

An approval of a generic draft is insufficient. The N05 proposal must explicitly
name the server-derived formal version. Activation never edits the old build;
preparation with release_id produces a new evidence build and fresh reviews.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.full_report_analysis import FullReportTemplateRelease
from app.models.full_report_review import EvidenceReviewRecord
from app.services.full_report import reviews
from app.services.full_report.analysis_contracts import StrictModel
from app.services.full_report.parser import digest
from app.services.full_report.review_contracts import ReviewRequest
from app.services.full_report.templates import TEMPLATE_VERSION, module_requirements


class ActivateTemplate(StrictModel):
    source_build_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    approved_review_id: UUID
    request_key: UUID
    formal_version: str = Field(min_length=10, max_length=100)


def formal_version(template: str, report_type: str, requirements: dict[str, Any]) -> str:
    return f"{template}-{report_type}-{digest(requirements)[:16]}-formal-v1"


async def _approved_config(db: AsyncSession, build_id: str, approved_id: UUID, version: str) -> dict[str, Any]:
    context = await reviews._context(db, build_id, lock=False)
    manifest = context.build.manifest
    if context.build.template_version != TEMPLATE_VERSION or manifest.get("template_release_id"):
        raise reviews.ReviewError("TEMPLATE_ACTIVATION_REQUIRES_DRAFT_SOURCE")
    expected = formal_version(context.build.template, context.revision.metadata_snapshot["report_type"], manifest["requirements"])
    if version != expected or digest(manifest["requirements"]) != digest(module_requirements(context.build.template)):
        raise reviews.ReviewError("TEMPLATE_FORMAL_CONFIG_MISMATCH")
    head = await reviews._head(db, build_id, "template", "template")
    if head is None or head.id != approved_id or head.action != "approve":
        raise reviews.ReviewError("TEMPLATE_CURRENT_INDEPENDENT_APPROVAL_REQUIRED")
    reviews.record_view(head)
    proposal = await db.get(EvidenceReviewRecord, head.reference_id)
    if (proposal is None or proposal.action != "propose" or proposal.actor_id == head.actor_id
            or not reviews._same_stream(proposal, build_id, "template", "template")):
        raise reviews.ReviewError("TEMPLATE_CURRENT_INDEPENDENT_APPROVAL_REQUIRED")
    reviews.record_view(proposal)
    payload = ReviewRequest.model_validate(proposal.payload)
    if (payload.binding != context.binding or payload.rule_version != version
            or payload.disposition != "template_candidate_reviewed"):
        raise reviews.ReviewError("TEMPLATE_EXPLICIT_FORMAL_VERSION_SIGNATURE_REQUIRED")
    await reviews._references(context, payload.evidence_refs, payload.checked_pages)
    return {"template": context.build.template, "report_type": context.revision.metadata_snapshot["report_type"],
            "requirements": manifest["requirements"], "formal_version": version,
            "source_build_id": build_id, "binding": context.binding.model_dump(mode="json"),
            "approved_review_id": str(head.id), "proposal_id": str(proposal.id),
            "operator_id": str(proposal.actor_id), "reviewer_id": str(head.actor_id)}


async def activate(db: AsyncSession, actor: UUID, request: ActivateTemplate) -> dict[str, Any]:
    await reviews._bounded_transaction(db)
    account, _ = await reviews.authorize(db, actor, lock=True)
    if not account.is_admin:
        raise reviews.ReviewError("TEMPLATE_ADMIN_REQUIRED", 403)
    # Build lock serializes with N05 withdrawals; follow its actor->build->report order.
    await reviews._context(db, request.source_build_id, lock=True)
    payload = await _approved_config(db, request.source_build_id, request.approved_review_id, request.formal_version)
    old = await db.scalar(select(FullReportTemplateRelease).where(
        FullReportTemplateRelease.actor_id == actor, FullReportTemplateRelease.request_key == request.request_key))
    if old:
        if old.payload != payload:
            raise reviews.ReviewError("TEMPLATE_IDEMPOTENCY_CONFLICT")
        return {"release_id": old.release_id, "version": old.version, "requires_new_build": True}
    prior = await db.scalar(select(FullReportTemplateRelease).where(
        FullReportTemplateRelease.approved_review_id == request.approved_review_id))
    if prior:
        return {"release_id": prior.release_id, "version": prior.version, "requires_new_build": True}
    release_id = digest(payload)
    row = FullReportTemplateRelease(release_id=release_id, source_build_id=request.source_build_id,
        approved_review_id=request.approved_review_id, actor_id=actor, request_key=request.request_key,
        version=request.formal_version, payload=payload, payload_sha256=digest(payload))
    db.add(row)
    await db.flush()
    return {"release_id": release_id, "version": row.version, "requires_new_build": True}


async def resolve(db: AsyncSession, release_id: str) -> FullReportTemplateRelease:
    await reviews._audit_guards(db)
    row = await db.get(FullReportTemplateRelease, release_id)
    if row is None or digest(row.payload) != row.payload_sha256 or row.release_id != digest(row.payload):
        raise reviews.ReviewError("TEMPLATE_RELEASE_UNAVAILABLE")
    current = await _approved_config(db, row.source_build_id, row.approved_review_id, row.version)
    if current != row.payload:
        raise reviews.ReviewError("TEMPLATE_RELEASE_INPUT_CHANGED")
    return row
