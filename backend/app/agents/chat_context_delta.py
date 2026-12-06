"""Canonical, versioned turn context. Never reconstruct subjects from prose."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.agents.chat_skills.security_context import ResearchSecurity


class ContextDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    expected_version: int | None = None
    subjects: list[ResearchSecurity] = Field(default_factory=list, max_length=5)
    mentioned_subjects: list[ResearchSecurity] = Field(default_factory=list, max_length=5)
    report_id: str | None = None
    period: str | None = None
    publishable: bool = False
    requires_clarification: bool = False
    issued_at: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def canonical_subject(data: object) -> ResearchSecurity | None:
    if not isinstance(data, dict) or not data.get("symbol") or not data.get("market"):
        return None
    try:
        return ResearchSecurity(
            market=str(data["market"]).upper(), symbol=str(data["symbol"]),
            name=str(data.get("name") or data.get("short_name") or data.get("stock_name") or data.get("company_name") or data["symbol"]),
            ts_code=str(data.get("ts_code") or ""),
        )
    except (ValidationError, ValueError):
        return None


def build_context_delta(metadata: dict, confirmation: dict | None, turn: dict) -> ContextDelta:
    skill = metadata.get("skill_data") or {}
    report = skill.get("report_context") or metadata.get("report_context") or {}
    state = str(metadata.get("status") or skill.get("status") or metadata.get("fulfillment") or "completed").lower()
    publishable = state in {"completed", "success", "partial_success", "partial", "fulfilled"} and not metadata.get("error_code")
    subject = canonical_subject(metadata.get("canonical_subject")) or canonical_subject(skill.get("resolved_entity")) or canonical_subject(report)
    subject = subject or canonical_subject(metadata) or canonical_subject((metadata.get("context") or {}).get("primary_entity"))
    subject = subject or canonical_subject(turn.get("resolved_subject")) or canonical_subject((confirmation or {}).get("params"))
    subjects = [subject] if subject else []
    comparison = (skill.get("comparison_input") or {}).get("entities") or []
    if comparison:
        subjects = [s for item in comparison if (s := canonical_subject(item)) is not None][:5]
    mentioned = metadata.get("mentioned_subjects") or subjects
    mentioned = [
        security for item in mentioned[:5]
        if (security := item if isinstance(item, ResearchSecurity) else canonical_subject(item)) is not None
    ]
    ambiguous = bool(turn.get("ambiguity") or (state == "clarification_required" and metadata.get("reason_code") != "UNKNOWN_REQUEST_INTENT") or metadata.get("reason_code") in {"AMBIGUOUS_COMPANY", "COMPANY_NOT_RESOLVED"} or len(subjects) > 1)
    publishable = publishable and not ambiguous and confirmation is None
    return ContextDelta(
        turn_id=turn["turn_id"], expected_version=turn.get("expected_version"),
        issued_at=turn["issued_at"],
        subjects=subjects if publishable else [], mentioned_subjects=mentioned,
        report_id=str(report["report_id"]) if report.get("report_id") is not None else None,
        period=str(report.get("period_end") or report.get("report_year") or metadata.get("report_period") or "") or None,
        publishable=publishable,
        requires_clarification=bool(ambiguous or (subjects and not publishable and confirmation is None)),
    )
