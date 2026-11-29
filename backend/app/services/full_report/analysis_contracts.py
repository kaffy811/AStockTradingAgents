"""Versioned contracts for internal full-document analysis, never public completion."""
from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ANALYSIS_VERSION = "full-analysis-internal-v1"
BUNDLE_VERSION = "full-document-work-packages-v3-source-conservation"
PROMPT_VERSION = "chapter-and-synthesis-v16-source-roles-and-capital-tool-boundaries"
CONTENT_VERSION = "full-analysis-content-v8-original-interpretation-contracts"
APPLICABILITY_VERSION = "full-analysis-topics-v3-bounded-quarter"
MODULE_IDS = tuple(f"M{i:02}" for i in range(1, 10))
SYNTHESIS_GROUPS = ("operations", "profit_quality", "cash_capital", "material_risks")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TopicCoverage(StrictModel):
    topic_id: str
    module: str
    label: str
    status: Literal["supported", "evidence_gap", "not_applicable", "scope_limited"]
    claim_ids: list[str]
    fact_ids: list[str]
    evidence_refs: list[str]
    reason_code: str
    applicability_rule_version: str
    applicability_basis: str


class StartAnalysis(StrictModel):
    build_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_key: UUID


class Followup(StrictModel):
    question: str = Field(min_length=1, max_length=1000)
    request_key: UUID


class Citation(StrictModel):
    ref: str = Field(min_length=1, max_length=100)
    quote: str = Field(min_length=6, max_length=350)


class EvidenceBoundary(StrictModel):
    scope: Literal["cited_evidence_only"]
    target: Literal[
        "business_mix_not_profit", "comparison_not_cause", "cash_profit_not_cash_quality",
        "cash_net_not_cash_use", "carrying_value_not_recoverability", "expense_not_return",
        "debt_balance_not_intent", "event_not_outcome", "audit_not_assurance",
        "original_explanation_not_quantification", "cross_chapter_not_forecast",
    ]
    source_refs: list[str] = Field(min_length=1, max_length=6)


class DraftClaim(StrictModel):
    kind: Literal["reported", "issuer_explanation", "judgment", "hypothesis"]
    text: str = Field(min_length=4, max_length=800)
    reasoning: str = Field(max_length=600)
    limitations: str = Field(min_length=2, max_length=500)
    citations: list[Citation] = Field(min_length=1, max_length=6)
    fact_ids: list[str] = Field(default_factory=list, max_length=8)
    depends_on: list[str] = Field(default_factory=list, max_length=20)
    evidence_boundary: EvidenceBoundary | None = None


class UnitDraft(StrictModel):
    modules: list[Literal["M01", "M02", "M03", "M04", "M05", "M06", "M07", "M08", "M09"]] = Field(min_length=1, max_length=9)
    claims: list[DraftClaim] = Field(max_length=5)
    gaps: list[str] = Field(max_length=8)


class SynthesisDraft(StrictModel):
    operations: DraftClaim
    profit_quality: DraftClaim
    cash_capital: DraftClaim
    material_risks: DraftClaim


class TopicSupport(StrictModel):
    topic_id: str = Field(pattern=r"^M0[1-9]\.[a-z_]+$")
    supported: bool = Field(strict=True)
    reason: str = Field(min_length=2, max_length=200)


class SupportDecision(StrictModel):
    claim_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    supported: bool = Field(strict=True)
    reason: str = Field(min_length=2, max_length=400)
    topic_support: list[TopicSupport] = Field(default_factory=list, max_length=8)


class SupportReview(StrictModel):
    decisions: list[SupportDecision] = Field(max_length=16)


_TOKEN = re.compile(r"\{\{fact:([a-f0-9]{64})\}\}")


def fact_tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text))


def without_fact_tokens(text: str) -> str:
    return _TOKEN.sub("核验数值", text)
