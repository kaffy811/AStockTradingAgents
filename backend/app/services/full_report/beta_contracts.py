"""AI-only assurance contracts, separate from professional G1 approval.

Verification documents are untrusted administrative input. They are parsed,
hash-bound, stored privately, and never executed or sent to a model here.
"""
from __future__ import annotations

import hashlib
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.services.full_report.analysis_contracts import StrictModel

POLICY_VERSION = "ai_only_beta_v1"
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Status = Literal["passed", "partial", "failed", "not_verified"]
RUNTIME_CHECKS = frozenset({
    "real_login", "object_isolation", "cross_report_isolation", "idempotency",
    "cancel_late_worker", "audit_guards", "old_result_isolation", "archived_pdf",
    "failure_stop", "quota_control", "rollback", "load",
})
SCORE_DIMENSIONS = frozenset({"coverage", "accuracy", "reasoning", "traceability"})


class Candidate(StrictModel):
    processor_sha256: Hash
    image_digest: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    release_manifest_sha256: Hash


class CheckEvidence(StrictModel):
    check_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    status: Status
    observation: str = Field(min_length=10, max_length=16000)
    artifact_sha256: Hash
    scope: Literal["report_and_candidate", "system_and_candidate"] = "report_and_candidate"

    @model_validator(mode="after")
    def checked_bytes(self) -> "CheckEvidence":
        if hashlib.sha256(self.observation.encode("utf-8")).hexdigest() != self.artifact_sha256:
            raise ValueError("verification observation hash mismatch")
        return self


class AIReview(StrictModel):
    discipline: Literal["technical", "financial"]
    model: str = Field(min_length=3, max_length=100)
    context_sha256: Hash
    input_sha256: Hash
    result_sha256: Hash
    source_pdf_sha256: Hash
    execution: Literal["actual_ai_review", "substitute", "not_executed"]
    isolation: Literal["separate_context", "different_model", "same_context"]
    issues: list[CheckEvidence] = Field(min_length=1, max_length=32)
    topic_checks: list[CheckEvidence] = Field(default_factory=list, max_length=50)
    scores: dict[str, Annotated[int, Field(strict=True, ge=1, le=5)]] = Field(default_factory=dict)


class VerificationPackage(StrictModel):
    policy_version: Literal["ai_only_beta_v1"] = POLICY_VERSION
    candidate: Candidate
    reviews: list[AIReview] = Field(min_length=2, max_length=2)
    environment: Literal["target", "local_substitute", "not_verified"]
    runtime_checks: list[CheckEvidence] = Field(min_length=1, max_length=32)
    followup_run_ids: list[UUID] = Field(min_length=7, max_length=7)
    failure_run_id: UUID
    global_open_issues: list[Annotated[str, Field(pattern=r"^[IF][0-9]{2}$")]] = Field(default_factory=list, max_length=18)

    @model_validator(mode="after")
    def unique_sources(self) -> "VerificationPackage":
        if {r.discipline for r in self.reviews} != {"technical", "financial"}:
            raise ValueError("separate technical and financial reviews required")
        for checks in [self.runtime_checks] + [r.issues for r in self.reviews] + [r.topic_checks for r in self.reviews]:
            if len({c.check_id for c in checks}) != len(checks):
                raise ValueError("duplicate verification check")
        if len(set(self.followup_run_ids)) != 7:
            raise ValueError("seven distinct fixed followup runs required")
        return self


class RegisterAssessment(StrictModel):
    request_key: UUID
    run_id: UUID
    verification: VerificationPackage


class ReleaseChange(StrictModel):
    request_key: UUID
    expected_previous_id: UUID | None = Field(...)
    action: Literal["publish", "withdraw"]
    reason: str = Field(min_length=10, max_length=1000)
