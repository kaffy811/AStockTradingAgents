"""Deterministic AI-only assurance. No flags here grant professional approval."""
from __future__ import annotations

from typing import Any

from app.services.full_report.analysis_contracts import CONTENT_VERSION
from app.services.full_report.beta_contracts import (
    POLICY_VERSION, RUNTIME_CHECKS, SCORE_DIMENSIONS, Candidate, VerificationPackage,
)
from app.services.full_report.parser import digest


def automated_assurance(
    bundle: dict[str, Any], result: dict[str, Any] | None, *, status: str,
    data_blockers: list[str], content_verified: bool = False,
    verification: VerificationPackage | None = None, candidate: Candidate | None = None,
    real_generation_verified: bool = False, real_followups_verified: bool = False,
    current: bool = True,
) -> dict[str, Any]:
    """Inputs are supplied by the server store, never by the ordinary Beta API.

    AI/runtime observations are accountable admin attestations, not independent
    proofs of their own truth. Deterministic failures always veto those reports.
    """
    result = result or {}
    data = "not_verified" if not current else "partial" if data_blockers else "passed"
    content = "not_verified" if not result else "passed" if content_verified else "partial"
    reasons = list(data_blockers)
    if not current:
        reasons.append("CANDIDATE_OR_RULES_CHANGED")
    if not content_verified:
        reasons.append("AUTOMATED_CONTENT_NOT_PASSED")
    review_ok = runtime_ok = False
    if verification is not None:
        reviews = verification.reviews
        review_ok = len({r.context_sha256 for r in reviews}) == 2
        for review in reviews:
            required = {f"I{i:02}" for i in range(1, 9)} if review.discipline == "technical" else {f"F{i:02}" for i in range(1, 11)}
            checks = {c.check_id: c for c in review.issues}
            review_ok &= (review.execution == "actual_ai_review" and review.isolation != "same_context"
                          and review.input_sha256 == digest(bundle)
                          and review.result_sha256 == digest(result)
                          and review.source_pdf_sha256 == bundle.get("binding", {}).get("pdf_sha256")
                          and required <= checks.keys() and all(c.status == "passed" for c in checks.values()))
            if review.discipline == "financial":
                review_ok &= (set(review.scores) == SCORE_DIMENSIONS
                              and min(review.scores.values(), default=0) >= 4
                              and len(review.topic_checks) >= 23
                              and all(c.status == "passed" for c in review.topic_checks))
        runtime_checks = {c.check_id: c for c in verification.runtime_checks}
        runtime_ok = bool(candidate and verification.candidate == candidate and verification.environment == "target"
                          and RUNTIME_CHECKS == runtime_checks.keys()
                          and all(c.status == "passed" for c in runtime_checks.values())
                          and real_generation_verified and real_followups_verified)
    if not review_ok:
        reasons.append("INDEPENDENT_AI_RETEST_PENDING_OR_FAILED")
    if not runtime_ok:
        reasons.append("SAME_CANDIDATE_RUNTIME_NOT_VERIFIED")
    complete = (data == "passed" and content == "passed" and review_ok
                and status == "draft_ready" and not bundle.get("followup") and current)
    completion = "complete" if complete else "partial" if result else "not_started"
    if status in {"failed", "cancelled"}:
        completion = status
    elif status in {"queued", "running"}:
        completion = "processing"
    if not current:
        completion = "not_verified"
    return {
        "assurance_mode": "automated_only", "evaluation_policy_version": POLICY_VERSION,
        "human_review_status": "not_performed", "release_channel": "beta",
        "automated_data_status": data, "automated_content_status": content,
        "independent_ai_status": "passed" if review_ok else "not_verified" if verification is None else "failed",
        "runtime_verification_status": "passed" if runtime_ok else "not_verified" if verification is None else "failed",
        "analysis_completion_status": completion,
        "beta_release_eligible": bool(complete and runtime_ok),
        "blockers": sorted(set(reasons)),
        "notice": "AI 全文分析，未经人工复核；自动校验不保证财务判断绝对正确。",
    }


def draft_assurance(bundle: dict[str, Any], result: dict[str, Any] | None, status: str) -> dict[str, Any]:
    """A progress response is not an accepted Beta assessment or publishing API."""
    assessment = automated_assurance(bundle, result, status=status,
                                    data_blockers=["FROZEN_SOURCE_AND_DATA_RECHECK_REQUIRED"])
    assessment["automated_data_status"] = "not_verified"
    return assessment
