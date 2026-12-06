"""Versioned G1 engineering diagnostics, never financial approval or completion."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DIAGNOSTIC_VERSION = "g1-field-diagnostics-v2-revenue-identity"
KEY_FIELD_REQUIREMENTS = {
    "revenue": {"revenue"},
    "net_profit": {"net_profit"},
    "parent_net_profit": {"parent_net_profit"},
    "operating_cashflow": {"operating_cashflow"},
    "total_assets": {"total_assets"},
    "parent_equity": {"parent_equity"},
}
FailureStage = Literal[
    "locate", "label", "header", "period", "currency", "unit", "scope", "alignment", "verification",
]


class FieldDiagnostic(BaseModel):
    """A missing requirement remains open until separately evidenced disposition."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    build_id: str
    revision_id: str
    pdf_sha256: str
    requirement_id: str
    rule_version: str = DIAGNOSTIC_VERSION
    candidate_locations: list[dict[str, Any]]
    checked_pages: list[int]
    excluded_pages: list[dict[str, Any]]
    failure_stage: FailureStage
    reason_code: str
    disposition: Literal["open"] = "open"
    processing_owner: str | None = None
    resolution_evidence_ids: list[str] = Field(default_factory=list)
    review_record_id: str | None = None


def field_diagnostics(
    *, build_id: str, revision_id: str, pdf_sha256: str, coverage: dict[str, Any],
    observations: list[dict[str, Any]], pages: list[dict[str, Any]], records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep all candidate rejection reasons; do not infer non-disclosure from absence."""
    checked = [page["physical_page"] for page in pages if page["quality_status"] == "native_text"]
    excluded = [{"physical_page": page["physical_page"], "quality_status": page["quality_status"]}
                for page in pages if page["quality_status"] != "native_text"]
    results = []
    for item in coverage["items"]:
        if item["status"] == "covered":
            continue
        candidates = [dict(row) for row in observations if row["metric"] in item["accepted_metrics"]]
        conflicting_ids = {evidence["evidence_id"]
                           for row in records if row["verification_status"] == "conflicted"
                           and row["fact"]["metric"] in item["accepted_metrics"]
                           for evidence in row["fact"]["evidence"]}
        # A successfully extracted comparative/single-quarter cell still cannot
        # satisfy the requested current cumulative/point-in-time requirement.
        for row in candidates:
            if conflicting_ids.intersection(row["evidence_ids"]):
                row.update(failure_stage="verification", reason_code="VALUE_CONFLICT")
            elif row["reason_code"] == "VERIFIED_CELLS_REQUIRE_CURRENT_PERIOD_CHECK":
                row.update(failure_stage="period", reason_code="NO_VERIFIED_CURRENT_CONSOLIDATED_CELL")
        # Prefer the most advanced observed rejection, while retaining every
        # earlier candidate, including parent statements and unknown scopes.
        priority = {stage: index for index, stage in enumerate(
            ["locate", "scope", "label", "header", "unit", "currency", "alignment", "period", "verification"],
        )}
        best = max(candidates, key=lambda row: priority[row["failure_stage"]]) if candidates else {
            "failure_stage": "locate", "reason_code": "LABEL_NOT_LOCATED_IN_VERIFIED_PAGES",
        }
        results.append(FieldDiagnostic(
            build_id=build_id, revision_id=revision_id, pdf_sha256=pdf_sha256,
            requirement_id=item["field"], candidate_locations=candidates,
            checked_pages=checked, excluded_pages=excluded,
            failure_stage=best["failure_stage"], reason_code=best["reason_code"],
        ).model_dump(mode="json"))
    return results
