"""Transactional, append-only G1 reviews with fresh database authorization.

Role changes lock users in UUID order. Review writes lock actor -> build ->
report, always FOR NO KEY UPDATE so foreign-key checks cannot create the
key-share upgrade deadlock seen in earlier chat-turn acceptance.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision, ReportSection
from app.models.full_report_review import EvidenceReviewRecord, EvidenceReviewRoleEvent
from app.models.report_document import ReportDocument
from app.models.user import User
from app.services.full_report.contracts import PARSER_VERSION, PIPELINE_VERSION
from app.services.full_report.diagnostics import DIAGNOSTIC_VERSION
from app.services.full_report.financial_cells import FINANCIAL_CELL_VERSION
from app.services.full_report.layout_cells import LAYOUT_CELL_VERSION
from app.services.full_report.parser import digest
from app.services.full_report.preparation import key_field_coverage, read_page_artifact
from app.services.full_report.review_contracts import Binding, ReviewRequest, Role, RoleChange, TargetKind
from app.services.full_report.review_inventory import CURRENCY_REVIEW_VERSION
from app.services.full_report.templates import TEMPLATE_VERSION
from app.services.report_fact_publication import official_report_url
from app.services.report_pdf_storage import read_report_evidence_pdf
from app.services.report_period import canonical_report_type
from app.services.verified_report_revision import EXTRACTION_VERSION

log = logging.getLogger(__name__)


class ReviewError(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


@dataclass
class ReviewContext:
    build: ReportEvidenceBuild
    revision: ReportRevision
    pages: dict[int, ReportPageArtifact]
    binding: Binding
    sections: list[dict[str, Any]] = field(default_factory=list)


def _same_stream(record: EvidenceReviewRecord, build: str, kind: str, target: str) -> bool:
    return (record.build_id, record.target_kind, record.target_id) == (build, kind, target)


async def roles_for(db: AsyncSession, user_id: UUID) -> set[str]:
    active = set()
    for role in ("operator", "reviewer"):
        granted = await db.scalar(select(EvidenceReviewRoleEvent.granted).where(
            EvidenceReviewRoleEvent.subject_id == user_id, EvidenceReviewRoleEvent.role == role,
        ).order_by(EvidenceReviewRoleEvent.sequence.desc()).limit(1))
        if granted:
            active.add(role)
    return active


async def authorize(db: AsyncSession, actor: UUID, *, lock: bool = False) -> tuple[User, set[str]]:
    await _audit_guards(db)
    query = select(User).where(User.id == actor).execution_options(populate_existing=True)
    if lock:
        query = query.with_for_update(key_share=True)
    user = await db.scalar(query)
    if user is None or not user.is_active:
        raise ReviewError("REVIEW_ACCOUNT_UNAVAILABLE", 403)
    return user, await roles_for(db, actor)


async def change_role(db: AsyncSession, actor: UUID, subject: UUID, role: Role, request: RoleChange) -> dict[str, Any]:
    await _bounded_transaction(db)
    if role not in {"operator", "reviewer"}:
        raise ReviewError("REVIEW_ROLE_INVALID", 422)
    users = (await db.scalars(select(User).where(User.id.in_({actor, subject})).order_by(User.id)
                              .with_for_update(key_share=True).execution_options(populate_existing=True))).all()
    users_by_id = {user.id: user for user in users}
    administrator = users_by_id.get(actor)
    if administrator is None or not administrator.is_active or not administrator.is_admin:
        raise ReviewError("REVIEW_ADMIN_REQUIRED", 403)
    if subject not in users_by_id or (request.granted and not users_by_id[subject].is_active):
        raise ReviewError("REVIEW_SUBJECT_UNAVAILABLE", 404)
    request_hash = digest([str(subject), role, request.model_dump(mode="json")])
    existing = await db.scalar(select(EvidenceReviewRoleEvent).where(
        EvidenceReviewRoleEvent.actor_id == actor, EvidenceReviewRoleEvent.request_key == request.request_key,
    ))
    if existing:
        if existing.request_sha256 != request_hash:
            raise ReviewError("REVIEW_IDEMPOTENCY_CONFLICT")
        current = await db.scalar(select(EvidenceReviewRoleEvent).where(
            EvidenceReviewRoleEvent.subject_id == subject, EvidenceReviewRoleEvent.role == role,
        ).order_by(EvidenceReviewRoleEvent.sequence.desc()).limit(1))
        if current is None:
            raise ReviewError("REVIEW_RECORD_CHAIN_INVALID")
        return {**role_event_view(existing), "current_event_id": str(current.id),
                "event_is_current": existing.id == current.id, "current_granted": current.granted}
    head = await db.scalar(select(EvidenceReviewRoleEvent).where(
        EvidenceReviewRoleEvent.subject_id == subject, EvidenceReviewRoleEvent.role == role,
    ).order_by(EvidenceReviewRoleEvent.sequence.desc()).limit(1))
    if request.expected_previous_id != (head.id if head else None):
        raise ReviewError("REVIEW_ROLE_VERSION_CONFLICT")
    event = EvidenceReviewRoleEvent(
        id=uuid4(), subject_id=subject, actor_id=actor, role=role, granted=request.granted,
        sequence=head.sequence + 1 if head else 1, previous_id=head.id if head else None,
        request_key=request.request_key, request_sha256=request_hash, reason=request.reason,
    )
    db.add(event)
    await db.flush()
    log.info("G1 role event appended id=%s role=%s granted=%s", event.id, role, event.granted)
    return {**role_event_view(event), "current_event_id": str(event.id), "event_is_current": True,
            "current_granted": event.granted}


def role_event_view(event: EvidenceReviewRoleEvent) -> dict[str, Any]:
    return {"id": str(event.id), "subject_id": str(event.subject_id), "actor_id": str(event.actor_id),
            "role": event.role, "granted": event.granted, "sequence": event.sequence,
            "previous_id": str(event.previous_id) if event.previous_id else None,
            "request_key": str(event.request_key), "reason": event.reason,
            "created_at": event.created_at.isoformat()}


async def _bounded_transaction(db: AsyncSession) -> None:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise ReviewError("REVIEW_REQUIRES_POSTGRESQL", 503)
    await db.execute(text("SET LOCAL lock_timeout = '3s'"))
    await db.execute(text("SET LOCAL statement_timeout = '8s'"))
    await _audit_guards(db)


async def _audit_guards(db: AsyncSession) -> None:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise ReviewError("REVIEW_REQUIRES_POSTGRESQL", 503)
    count = await db.scalar(text("""SELECT count(*) FROM pg_trigger
        WHERE tgrelid IN (to_regclass('evidence_review_records'), to_regclass('evidence_review_role_events'))
          AND NOT tgisinternal AND tgenabled IN ('O','A')
          AND tgname IN ('immutable_review','immutable_review_truncate')"""))
    if count != 4:
        raise ReviewError("REVIEW_AUDIT_GUARDS_MISSING", 503)


async def _context(db: AsyncSession, build_id: str, *, lock: bool, allow_stale_withdrawal: bool = False) -> ReviewContext:
    query = select(ReportEvidenceBuild).where(ReportEvidenceBuild.build_id == build_id)
    build = await db.scalar(query.with_for_update(key_share=True) if lock else query)
    if build is None:
        raise ReviewError("REVIEW_BUILD_NOT_FOUND", 404)
    if digest(build.manifest) != build.payload_sha256:
        raise ReviewError("REVIEW_EVIDENCE_INTEGRITY_FAILURE")
    revision = await db.get(ReportRevision, build.revision_id)
    if (revision is None or revision.metadata_snapshot.get("sha256") != revision.sha256
            or revision.metadata_snapshot.get("report_id") != revision.report_id
            or revision.metadata_snapshot.get("ts_code") != revision.ts_code
            or revision.metadata_snapshot.get("revision_schema_version") != "full-report-revision-v2"
            or revision.stored_object_key != f".report-evidence/{revision.report_id}/{revision.sha256}.pdf"
            or official_report_url(revision.metadata_snapshot.get("pdf_url")) != revision.source_url):
        raise ReviewError("REVIEW_EVIDENCE_INTEGRITY_FAILURE")
    report_query = select(ReportDocument).where(ReportDocument.id == revision.report_id).execution_options(populate_existing=True)
    report = await db.scalar(report_query.with_for_update(key_share=True) if lock else report_query)
    snapshot = revision.metadata_snapshot
    if not allow_stale_withdrawal and (report is None or report.file_sha256 != revision.sha256 or any([
        report.ts_code != revision.ts_code, report.title != snapshot.get("title"),
        report.report_year != snapshot.get("report_year"), report.period_end != snapshot.get("period_end"),
        canonical_report_type(report.report_type) != snapshot.get("report_type"),
        report.disclosure_date != snapshot.get("disclosure_date"), report.pdf_url != snapshot.get("pdf_url"),
    ])):
        raise ReviewError("REVIEW_INPUT_CHANGED")
    manifest = build.manifest
    expected_template_version = TEMPLATE_VERSION
    if not allow_stale_withdrawal and manifest.get("template_release_id"):
        from app.services.full_report.template_releases import resolve
        release = await resolve(db, manifest["template_release_id"])
        if (release.payload["template"] != build.template or release.payload["report_type"] != snapshot["report_type"]
                or digest(release.payload["requirements"]) != digest(manifest["requirements"])):
            raise ReviewError("REVIEW_FORMAL_TEMPLATE_SCOPE_MISMATCH")
        expected_template_version = release.version
    if not allow_stale_withdrawal and (any(manifest.get(key) != current for key, current in {
        "pipeline_version": PIPELINE_VERSION, "parser_version": PARSER_VERSION,
        "financial_cell_version": FINANCIAL_CELL_VERSION, "layout_cell_version": LAYOUT_CELL_VERSION,
        "fact_extraction_version": EXTRACTION_VERSION, "field_diagnostic_version": DIAGNOSTIC_VERSION,
        "template_version": expected_template_version,
    }.items()) or (manifest.get("currency_review_inventory", {}).get("rule_version") != CURRENCY_REVIEW_VERSION
                 or build.template_version != manifest.get("template_version") or build.template != manifest.get("template"))):
        raise ReviewError("REVIEW_RULE_VERSION_CHANGED")
    if not allow_stale_withdrawal:
        try:
            original = await asyncio.to_thread(read_report_evidence_pdf, revision.report_id, revision.sha256, registered_path=None)
        except (OSError, ValueError, RuntimeError):
            raise ReviewError("REVIEW_ORIGINAL_UNAVAILABLE") from None
        if original is None:
            raise ReviewError("REVIEW_ORIGINAL_UNAVAILABLE")
    pages = (await db.scalars(select(ReportPageArtifact).where(
        ReportPageArtifact.build_id == build_id,
    ).order_by(ReportPageArtifact.physical_page))).all()
    if [page.physical_page for page in pages] != list(range(1, build.physical_pages + 1)):
        raise ReviewError("REVIEW_PAGE_INVENTORY_INCOMPLETE")
    binding = Binding(
        revision_id=revision.revision_id, pdf_sha256=revision.sha256,
        manifest_sha256=build.payload_sha256,
        evidence_sha256=digest([build.payload_sha256, [(p.page_id, p.payload_sha256) for p in pages]]),
    )
    sections = (await db.scalars(select(ReportSection).where(ReportSection.build_id==build_id)
                                .order_by(ReportSection.page_start,ReportSection.section_id))).all()
    return ReviewContext(build, revision, {p.physical_page: p for p in pages}, binding,
                         [{"section_id":s.section_id,"title":s.title,"page_start":s.page_start,
                           "page_end":s.page_end,"classification_status":s.classification_status} for s in sections])


def _target(context: ReviewContext, kind: TargetKind, target: str) -> dict[str, Any]:
    manifest = context.build.manifest
    if kind in {"section","alignment","publication"}:
        from app.services.full_report.adjudication import assessment_pack
        if target != "all":
            raise ReviewError("REVIEW_TARGET_NOT_FOUND",404)
        return assessment_pack(context,kind)
    if kind == "field":
        item = next((i for i in manifest["key_field_coverage"]["items"] if i["field"] == target), None)
        if item is None:
            raise ReviewError("REVIEW_TARGET_NOT_FOUND", 404)
        facts = [r for r in manifest["facts"] if r["fact"]["fact_id"] in item["fact_ids"]]
        ids = {e["evidence_id"] for row in facts for e in row["fact"]["evidence"] if "evidence_id" in e}
        return {"requirement": item, "diagnostics": [d for d in manifest["field_diagnostics"] if d["requirement_id"] == target],
                "facts": facts, "financial_cell_provenance": [p for p in manifest.get("financial_cell_provenance", []) if p["evidence_id"] in ids]}
    if kind == "page":
        if not target.isdecimal() or str(int(target)) != target or int(target) not in context.pages:
            raise ReviewError("REVIEW_TARGET_NOT_FOUND", 404)
        return {"page": next(p for p in manifest["page_inventory"] if p["physical_page"] == int(target))}
    if target != "template":
        raise ReviewError("REVIEW_TARGET_NOT_FOUND", 404)
    from app.services.full_report.template_releases import formal_version
    return {"template": context.build.template, "template_version": context.build.template_version,
            "formal_candidate_version": formal_version(context.build.template, context.revision.metadata_snapshot["report_type"], manifest["requirements"]),
            "report_type": context.revision.metadata_snapshot["report_type"], "requirements": manifest["requirements"]}


async def _page(context: ReviewContext, number: int) -> dict[str, Any]:
    artifact = context.pages.get(number)
    if artifact is None:
        raise ReviewError("REVIEW_EVIDENCE_OUTSIDE_BUILD")
    try:
        page = await asyncio.to_thread(read_page_artifact, artifact.storage_key, artifact.payload_sha256)
        if page.get("physical_page") != number:
            raise ReviewError("REVIEW_EVIDENCE_INTEGRITY_FAILURE")
        return page
    except (OSError, ValueError, TypeError):
        raise ReviewError("REVIEW_EVIDENCE_INTEGRITY_FAILURE") from None


async def _references(context: ReviewContext, references: list[str], checked_pages: list[int]) -> None:
    facts = {r["fact"]["fact_id"] for r in context.build.manifest["facts"]}
    for number in checked_pages:
        await _page(context, number)
    for reference in references:
        parts = reference.split(":")
        if len(parts) == 2 and parts[0] == "fact" and parts[1] in facts:
            record = next(r for r in context.build.manifest["facts"] if r["fact"]["fact_id"] == parts[1])
            for evidence in record["fact"]["evidence"]:
                await _page(context, evidence["page_start"])
        elif len(parts) == 2 and parts[0] == "page" and parts[1].isdecimal():
            await _page(context, int(parts[1]))
        elif len(parts) == 3 and parts[0] == "cell" and parts[1].isdecimal():
            page = await _page(context, int(parts[1]))
            if not any(c.get("cell_id") == parts[2] for row in page["table_rows"] for c in row["cells"]):
                raise ReviewError("REVIEW_EVIDENCE_OUTSIDE_BUILD")
        elif reference == f"template:{digest(context.build.manifest['requirements'])}":
            continue
        else:
            raise ReviewError("REVIEW_EVIDENCE_OUTSIDE_BUILD")


def _validate_proposal(context: ReviewContext, kind: TargetKind, target: str, request: ReviewRequest) -> None:
    item = _target(context, kind, target)
    if kind in {"section","alignment","publication"}:
        from app.services.full_report.adjudication import validate_assessment
        validate_assessment(context,kind,request)
        return
    if request.assessment_sha256 or request.publication_attestation:
        raise ReviewError("REVIEW_ASSESSMENT_TARGET_MISMATCH",422)
    allowed = {"field": {"verified", "mapping_candidate", "needs_review", "source_not_disclosed"},
               "page": {"manual_page_reviewed", "requires_ocr", "needs_review"},
               "template": {"template_candidate_reviewed", "needs_review"}}
    if request.disposition not in allowed[kind]:
        raise ReviewError("REVIEW_DISPOSITION_NOT_ALLOWED", 422)
    if request.disposition == "verified":
        coverage = key_field_coverage(context.revision.metadata_snapshot, context.build.manifest["facts"])
        current = next(row for row in coverage["items"] if row["field"] == target)
        accepted = {f"fact:{fid}" for fid in current["fact_ids"]}
        if item["requirement"]["status"] != "covered" or not accepted.intersection(request.evidence_refs):
            raise ReviewError("REVIEW_VERIFIED_CURRENT_FACT_REQUIRED", 422)
    if request.disposition == "mapping_candidate" and (not request.annotation or not request.rule_version):
        raise ReviewError("REVIEW_MAPPING_EVIDENCE_AND_RULE_REQUIRED", 422)
    if request.disposition in {"mapping_candidate", "source_not_disclosed"} and not any(
        ref.startswith(("page:", "cell:")) for ref in request.evidence_refs
    ):
        raise ReviewError("REVIEW_ORIGINAL_LOCATION_REQUIRED", 422)
    if request.disposition == "source_not_disclosed":
        if item["requirement"]["status"] == "covered":
            raise ReviewError("REVIEW_DISCLOSURE_CONTRADICTS_VERIFIED_FACT", 422)
        pages = context.build.manifest["page_inventory"]
        content = {p["physical_page"] for p in pages if p["classification"] != "blank"}
        from app.services.full_report.source_quality import machine_ready
        if not content or set(request.checked_pages) != content or any(not machine_ready(p, context.revision.sha256) for p in pages if p["physical_page"] in content):
            raise ReviewError("REVIEW_FULL_DISCLOSURE_CHECK_REQUIRED", 422)
    if kind == "page" and f"page:{target}" not in request.evidence_refs:
        raise ReviewError("REVIEW_TARGET_PAGE_REQUIRED", 422)
    if kind == "template" and f"template:{digest(context.build.manifest['requirements'])}" not in request.evidence_refs:
        raise ReviewError("REVIEW_TEMPLATE_CONTENT_REQUIRED", 422)


async def _head(db: AsyncSession, build: str, kind: str, target: str) -> EvidenceReviewRecord | None:
    return await db.scalar(select(EvidenceReviewRecord).where(
        EvidenceReviewRecord.build_id == build, EvidenceReviewRecord.target_kind == kind,
        EvidenceReviewRecord.target_id == target,
    ).order_by(EvidenceReviewRecord.sequence.desc()).limit(1))


def record_material(record: EvidenceReviewRecord) -> dict[str, Any]:
    return {"id": str(record.id), "build_id": record.build_id, "revision_id": record.revision_id,
            "pdf_sha256": record.pdf_sha256, "manifest_sha256": record.manifest_sha256,
            "evidence_sha256": record.evidence_sha256, "target_kind": record.target_kind,
            "target_id": record.target_id, "action": record.action, "actor_id": str(record.actor_id),
            "actor_role": record.actor_role, "sequence": record.sequence,
            "previous_id": str(record.previous_id) if record.previous_id else None,
            "reference_id": str(record.reference_id) if record.reference_id else None,
            "request_key": str(record.request_key), "request_sha256": record.request_sha256, "payload": record.payload}


def record_view(record: EvidenceReviewRecord) -> dict[str, Any]:
    material = record_material(record)
    if (digest(material) != record.record_sha256
            or digest([record.build_id, record.target_kind, record.target_id, record.payload]) != record.request_sha256
            or record.payload.get("action") != record.action
            or record.payload.get("request_key") != str(record.request_key)
            or record.payload.get("binding") != {key: getattr(record, key) for key in Binding.model_fields}):
        raise ReviewError("REVIEW_RECORD_INTEGRITY_FAILURE")
    return {**material, "record_sha256": record.record_sha256, "created_at": record.created_at.isoformat()}


def write_view(record: EvidenceReviewRecord, head: EvidenceReviewRecord, *, signing_input_checked: bool) -> dict[str, Any]:
    return {**record_view(record), "current_head_id": str(head.id), "record_is_current": record.id == head.id,
            "current_review_state": head.action, "signing_input_checked": signing_input_checked,
            "g1_accepted": False, "fact_publication_allowed": False}


async def append_review(
    db: AsyncSession, actor: UUID, build: str, kind: TargetKind, target: str, request: ReviewRequest,
) -> dict[str, Any]:
    await _bounded_transaction(db)
    _, roles = await authorize(db, actor, lock=True)
    required_role = "operator" if request.action == "propose" else "reviewer"
    if request.action == "withdraw":
        required_role = "reviewer" if "reviewer" in roles else "operator"
    if required_role not in roles:
        raise ReviewError("REVIEW_ROLE_REQUIRED", 403)
    context = await _context(db, build, lock=True, allow_stale_withdrawal=request.action == "withdraw")
    _target(context, kind, target)
    if request.binding != context.binding:
        raise ReviewError("REVIEW_INPUT_CHANGED")
    request_hash = digest([build, kind, target, request.review_payload()])
    existing = await db.scalar(select(EvidenceReviewRecord).where(
        EvidenceReviewRecord.actor_id == actor, EvidenceReviewRecord.request_key == request.request_key,
    ))
    if existing:
        if existing.request_sha256 != request_hash:
            raise ReviewError("REVIEW_IDEMPOTENCY_CONFLICT")
        if existing.action != "withdraw":
            proposal = existing if existing.action == "propose" else await db.get(EvidenceReviewRecord, existing.reference_id)
            if proposal is None or proposal.action != "propose" or not _same_stream(proposal, build, kind, target):
                raise ReviewError("REVIEW_RECORD_CHAIN_INVALID")
            record_view(proposal)
            replay = ReviewRequest.model_validate(proposal.payload)
            if replay.binding != context.binding:
                raise ReviewError("REVIEW_INPUT_CHANGED")
            _validate_proposal(context, kind, target, replay)
            await _references(context, replay.evidence_refs, replay.checked_pages)
        current = await _head(db, build, kind, target)
        if current is None:
            raise ReviewError("REVIEW_RECORD_CHAIN_INVALID")
        return write_view(existing, current, signing_input_checked=request.action != "withdraw")
    head = await _head(db, build, kind, target)
    if request.expected_previous_id != (head.id if head else None):
        raise ReviewError("REVIEW_VERSION_CONFLICT")
    if request.action == "propose":
        _validate_proposal(context, kind, target, request)
        await _references(context, request.evidence_refs, request.checked_pages)
    else:
        reference = await db.get(EvidenceReviewRecord, request.reference_id)
        if reference is None or not _same_stream(reference, build, kind, target) or reference.id != (head.id if head else None):
            raise ReviewError("REVIEW_REFERENCE_CONFLICT")
        record_view(reference)
        if request.action in {"approve", "reject"}:
            if reference.action != "propose":
                raise ReviewError("REVIEW_PROPOSAL_REQUIRED")
            if reference.actor_id == actor:
                raise ReviewError("REVIEW_INDEPENDENT_REVIEWER_REQUIRED", 403)
            proposal = ReviewRequest.model_validate(reference.payload)
            if proposal.binding != context.binding:
                raise ReviewError("REVIEW_INPUT_CHANGED")
            _validate_proposal(context, kind, target, proposal)
            await _references(context, proposal.evidence_refs, proposal.checked_pages)
        elif required_role == "operator" and (reference.action != "propose" or reference.actor_id != actor):
            raise ReviewError("REVIEW_WITHDRAW_NOT_ALLOWED", 403)
    record = EvidenceReviewRecord(
        id=uuid4(), build_id=build, revision_id=context.revision.revision_id,
        pdf_sha256=context.binding.pdf_sha256, manifest_sha256=context.binding.manifest_sha256,
        evidence_sha256=context.binding.evidence_sha256, target_kind=kind, target_id=target,
        action=request.action, actor_id=actor, actor_role=required_role,
        sequence=head.sequence + 1 if head else 1, previous_id=head.id if head else None,
        reference_id=request.reference_id, request_key=request.request_key, request_sha256=request_hash,
        payload=request.review_payload(), record_sha256="",
    )
    record.record_sha256 = digest(record_material(record))
    db.add(record)
    await db.flush()
    log.info("G1 review appended id=%s build=%s action=%s sequence=%s", record.id, build, request.action, record.sequence)
    return write_view(record, record, signing_input_checked=request.action != "withdraw")


async def review_pack(db: AsyncSession, actor: UUID, build: str, kind: TargetKind, target: str, pages: list[int]) -> dict[str, Any]:
    _, roles = await authorize(db, actor)
    if not roles.intersection({"operator", "reviewer"}):
        raise ReviewError("REVIEW_ROLE_REQUIRED", 403)
    context = await _context(db, build, lock=False)
    item = _target(context, kind, target)
    await _references(context, [f"fact:{row['fact']['fact_id']}" for row in item.get("facts", [])], [])
    head = await _head(db, build, kind, target)
    original_url = (f"/api/v1/stocks/CN/{context.revision.ts_code}/reports/{context.revision.report_id}"
                    f"/pdf/{context.revision.sha256}.pdf")
    return {"build_id": build, "binding": context.binding.model_dump(), "target_kind": kind, "target_id": target,
            "report_identity": {key: context.revision.metadata_snapshot[key] for key in (
                "report_id", "ts_code", "title", "report_year", "report_type", "period_end", "disclosure_date",
            )},
            "head_id": str(head.id) if head else None, "target": item,
            "original_archive_url": original_url,
            "template_ref": f"template:{digest(context.build.manifest['requirements'])}",
            "pages": [await _page(context, number) for number in pages],
            "data_trust": "untrusted_original_report_text", "g1_accepted": False, "fact_publication_allowed": False,
            "notice": "Reviewing a target does not grant G1-V or full-analysis completion."}


async def review_history(
    db: AsyncSession, actor: UUID, build: str, kind: TargetKind, target: str,
    *, after: int = 0, limit: int = 100,
) -> dict[str, Any]:
    if after < 0 or not 1 <= limit <= 100:
        raise ReviewError("REVIEW_PAGINATION_INVALID", 422)
    _, roles = await authorize(db, actor)
    if not roles.intersection({"operator", "reviewer"}):
        raise ReviewError("REVIEW_ROLE_REQUIRED", 403)
    build_row = await db.get(ReportEvidenceBuild, build)
    if build_row is None:
        raise ReviewError("REVIEW_BUILD_NOT_FOUND", 404)
    if digest(build_row.manifest) != build_row.payload_sha256:
        raise ReviewError("REVIEW_EVIDENCE_INTEGRITY_FAILURE")
    records = (await db.scalars(select(EvidenceReviewRecord).where(
        EvidenceReviewRecord.build_id == build, EvidenceReviewRecord.target_kind == kind,
        EvidenceReviewRecord.target_id == target, EvidenceReviewRecord.sequence > after,
    ).order_by(EvidenceReviewRecord.sequence).limit(limit + 1))).all()
    more = len(records) > limit
    records = records[:limit]
    views = [record_view(record) for record in records]
    previous = await db.scalar(select(EvidenceReviewRecord).where(
        EvidenceReviewRecord.build_id == build, EvidenceReviewRecord.target_kind == kind,
        EvidenceReviewRecord.target_id == target, EvidenceReviewRecord.sequence == after,
    )) if after else None
    if previous:
        record_view(previous)
    for i, record in enumerate(records, after + 1):
        if record.sequence != i or record.previous_id != (previous.id if previous else None):
            raise ReviewError("REVIEW_RECORD_CHAIN_INVALID")
        previous = record
    valid, error, context = True, None, None
    try:
        context = await _context(db, build, lock=False)
    except ReviewError as exc:
        valid, error = False, exc.code
    head = await _head(db, build, kind, target)
    disposition = None
    if head:
        record_view(head)
    if head and head.action == "approve":
        proposal = await db.get(EvidenceReviewRecord, head.reference_id)
        if proposal is None or proposal.action != "propose" or not _same_stream(proposal, build, kind, target):
            raise ReviewError("REVIEW_RECORD_CHAIN_INVALID")
        record_view(proposal)
        disposition = proposal.payload["disposition"] if valid else None
    if head and valid and head.action in {"propose", "approve"}:
        active_proposal = head if head.action == "propose" else proposal
        try:
            payload = ReviewRequest.model_validate(active_proposal.payload)
            if payload.binding != context.binding:
                raise ReviewError("REVIEW_INPUT_CHANGED")
            await _references(context, payload.evidence_refs, payload.checked_pages)
        except ReviewError as exc:
            valid, error, disposition = False, exc.code, None
    return {"records": views, "input_valid": valid, "input_error": error,
            "effective_review_state": head.action if head and (valid or head.action == "withdraw") else "pending",
            "effective_disposition": disposition, "head_id": str(head.id) if head else None,
            "next_after": records[-1].sequence if more else None,
            "g1_accepted": False, "fact_publication_allowed": False,
            "requires_new_build_for_mapping": True}
