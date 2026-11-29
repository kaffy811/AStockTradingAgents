"""G1-V aggregation reuses N05 records; a draft template is never activated."""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.full_report_review import EvidenceReviewRecord
from app.services.full_report import reviews
from app.services.full_report.review_contracts import ReviewRequest
from app.services.full_report.source_quality import machine_ready


async def g1_readiness(db: AsyncSession, build_id: str) -> dict[str, Any]:
    context = await reviews._context(db, build_id, lock=False)
    manifest = context.build.manifest
    targets = [("field", item["field"]) for item in manifest["key_field_coverage"]["items"]]
    targets += [("page", str(p.physical_page)) for p in context.pages.values()
                if p.quality_status not in {"native_text", "blank"}]
    targets += [("template", "template")]
    targets += [(kind,"all") for kind in ("section","alignment","publication")]
    target_states = []
    for kind, target in targets:
        head = await reviews._head(db, build_id, kind, target)
        valid, disposition, reason = False, None, "REVIEW_MISSING"
        if head:
            reviews.record_view(head)
            reason = f"REVIEW_{head.action.upper()}"
            if head.action == "approve":
                proposal = await db.get(EvidenceReviewRecord, head.reference_id)
                if proposal and proposal.action == "propose" and reviews._same_stream(proposal, build_id, kind, target):
                    reviews.record_view(proposal)
                    payload = ReviewRequest.model_validate(proposal.payload)
                    if payload.binding == context.binding and proposal.actor_id != head.actor_id:
                        try:
                            await reviews._references(context, payload.evidence_refs, payload.checked_pages)
                            if kind in {"section","alignment","publication"}:
                                reviews._validate_proposal(context,kind,target,payload)
                            disposition = payload.disposition
                            valid = disposition in {"verified", "manual_page_reviewed", "template_candidate_reviewed",
                                                    "section_mapping_reviewed","financial_alignment_reviewed","publication_version_reviewed"}
                            reason = "APPROVED" if valid else "DISPOSITION_REQUIRES_REBUILD_OR_ADJUDICATION"
                        except reviews.ReviewError as exc:
                            reason = exc.code
        target_states.append({"kind": kind, "target": target, "approved": valid,
                              "disposition": disposition, "reason": reason,
                              "head_id": str(head.id) if head else None})
    blockers = [f"{s['kind']}:{s['target']}:{s['reason']}" for s in target_states if not s["approved"]]
    for item in manifest["key_field_coverage"]["items"]:
        if item["status"] != "covered":
            blockers.append(f"MACHINE_FIELD_MISSING:{item['field']}")
    if manifest.get("conflicts"):
        blockers.append("UNRESOLVED_FACT_CONFLICTS")
    # Independent professional streams can close these gates, never an LLM flag.
    if not manifest.get("template_release_id"):
        blockers.append("FORMAL_TEMPLATE_NOT_ACTIVATED")
    approved_kinds = {s['kind'] for s in target_states if s['approved']}
    if not {'section','alignment'} <= approved_kinds:
        blockers.append("SECTION_AND_ALIGNMENT_REVIEW_PENDING")
    blockers.extend(f"PAGE_MACHINE_QUALITY_UNRESOLVED:{p['physical_page']}:{p['quality_status']}"
                    for p in manifest['page_inventory'] if not machine_ready(p, context.revision.sha256))
    if 'publication' not in approved_kinds:
        blockers.append("HISTORICAL_DISCLOSURE_VERSION_REVIEW_PENDING")
    return {"build_id": build_id, "binding": context.binding.model_dump(mode="json"),
            "g1_accepted": not blockers, "public_analysis_allowed": not blockers,
            "template": {"version": context.build.template_version,
                         "activation": "formal_rebuilt" if manifest.get("template_release_id") else "draft_inactive",
                         "release_id": manifest.get("template_release_id")},
            "targets": target_states, "blockers": blockers,
            "internal_development_allowed": True, "release_eligible": False}
