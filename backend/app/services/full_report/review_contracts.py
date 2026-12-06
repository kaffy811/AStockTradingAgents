"""Authenticated review requests contain no caller-supplied approval identity."""
from __future__ import annotations

from typing import Annotated, Literal
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Digest = str
TargetKind = Literal["field", "page", "template", "section", "alignment", "publication"]
Role = Literal["operator", "reviewer"]
Reference = Annotated[str, Field(min_length=1, max_length=200)]
PhysicalPage = Annotated[int, Field(ge=1, le=1000)]


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    revision_id: Digest = Field(pattern=r"^[a-f0-9]{64}$")
    pdf_sha256: Digest = Field(pattern=r"^[a-f0-9]{64}$")
    manifest_sha256: Digest = Field(pattern=r"^[a-f0-9]{64}$")
    evidence_sha256: Digest = Field(pattern=r"^[a-f0-9]{64}$")


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    request_key: UUID
    expected_previous_id: UUID | None = Field(...)
    granted: bool
    reason: str = Field(min_length=10, max_length=2000)


class PublicationAttestation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    official_disclosure_id: str = Field(pattern=r"^[A-Za-z0-9_-]{3,100}$")
    original_url: str = Field(max_length=500)
    confirmed_available_at: datetime
    version_class: Literal["original_as_disclosed", "corrected_as_disclosed"]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    request_key: UUID
    expected_previous_id: UUID | None = Field(...)
    binding: Binding
    action: Literal["propose", "approve", "reject", "withdraw"]
    reference_id: UUID | None = None
    disposition: Literal[
        "verified", "mapping_candidate", "needs_review", "source_not_disclosed",
        "manual_page_reviewed", "requires_ocr", "template_candidate_reviewed",
        "section_mapping_reviewed", "financial_alignment_reviewed", "publication_version_reviewed",
    ] | None = None
    reason: str = Field(min_length=10, max_length=4000)
    evidence_refs: list[Reference] = Field(default_factory=list, max_length=64)
    checked_pages: list[PhysicalPage] = Field(default_factory=list, max_length=1000)
    annotation: str = Field(default="", max_length=8000)
    rule_version: str | None = Field(default=None, max_length=100)
    assessment_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    publication_attestation: PublicationAttestation | None = None

    def review_payload(self) -> dict:
        # Preserve the exact legacy request hash for old idempotency keys.
        return self.model_dump(mode="json", exclude={name for name in
            ("assessment_sha256", "publication_attestation") if getattr(self,name) is None})

    @model_validator(mode="after")
    def validate_action(self) -> "ReviewRequest":
        if len(set(self.evidence_refs)) != len(self.evidence_refs) or len(set(self.checked_pages)) != len(self.checked_pages):
            raise ValueError("duplicate review references")
        if self.action == "propose":
            if self.reference_id is not None or self.disposition is None or not self.evidence_refs:
                raise ValueError("proposal requires evidence and disposition, without reference_id")
        elif (self.reference_id is None or self.disposition is not None or self.evidence_refs
              or self.checked_pages or self.annotation or self.rule_version
              or self.assessment_sha256 or self.publication_attestation):
            raise ValueError("decision references an immutable proposal; it cannot replace its contents")
        return self
