"""Versioned server-side Beta scope. Not mounted in the production application."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, Field, model_validator

from .contracts import StrictModel

HASH = r"^[a-f0-9]{64}$"
SCOPE_VERSION = "panxiao_ai_beta_scope.r1.v1"
CAPABILITIES = (
    "versioned_knowledge", "clarification_and_safety", "verified_close_records",
    "real_gemini_evidence_explanation", "authenticated_history_evidence_and_sse",
)
CLOSED = (
    "screening", "position_simulation", "industry_ranking", "news_attribution",
    "backtest", "orders", "report_qa", "full_report_analysis",
)


def fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class EquityIdentity(StrictModel):
    entity_id: str = Field(pattern=r"^CN/(SSE|SZSE)/[0-9]{6}$")
    symbol: str = Field(pattern=r"^[0-9]{6}$")
    exchange: Literal["SSE", "SZSE"]
    ts_code: str = Field(pattern=r"^[0-9]{6}[.](SH|SZ)$")
    name: str = Field(min_length=2, max_length=60)
    asset_type: Literal["A_share"]
    identity_status: Literal["verified_public_identity"]
    verified_at: AwareDatetime
    independent_url: str
    locator: str = Field(min_length=1, max_length=160)
    identity_extract_sha256: str = Field(pattern=HASH)
    candidate_master_sha256: str = Field(pattern=HASH)
    quote_admission: Literal["pending_real_source"] = "pending_real_source"

    @model_validator(mode="after")
    def identities_agree(self) -> EquityIdentity:
        suffix = {"SSE": "SH", "SZSE": "SZ"}[self.exchange]
        url = urlsplit(self.independent_url)
        if (self.entity_id != f"CN/{self.exchange}/{self.symbol}"
                or self.ts_code != f"{self.symbol}.{suffix}"
                or url.scheme != "https" or url.username or url.password
                or url.hostname not in {"www.sse.com.cn", "disc.static.szse.cn",
                                        "static.cninfo.com.cn", "www.catl.com"}):
            raise ValueError("BETA_IDENTITY_CONFLICT_OR_SOURCE_INVALID")
        return self


class BetaScope(StrictModel):
    version: Literal["panxiao_ai_beta_scope.r1.v1"] = SCOPE_VERSION
    equities: tuple[EquityIdentity, ...] = Field(min_length=5, max_length=5)
    capabilities: tuple[str, ...] = CAPABILITIES
    closed_capabilities: tuple[str, ...] = CLOSED
    # Scope membership is not a switch, a model grant, or a source permit.
    production_enabled: Literal[False] = False

    @model_validator(mode="after")
    def exact_scope(self) -> BetaScope:
        if (len({x.entity_id for x in self.equities}) != 5
                or {x.exchange for x in self.equities} != {"SSE", "SZSE"}
                or self.capabilities != CAPABILITIES or self.closed_capabilities != CLOSED):
            raise ValueError("BETA_FIXED_SCOPE_REQUIRED")
        return self

    def identity(self, entity_id: str, now: datetime) -> EquityIdentity:
        if now.utcoffset() is None:
            raise ValueError("AWARE_IDENTITY_CUTOFF_REQUIRED")
        for row in self.equities:
            if row.entity_id == entity_id and row.verified_at <= now:
                return row
        raise ValueError("BETA_IDENTITY_NOT_VERIFIED_OR_OUTSIDE_SCOPE")

    @property
    def roster_sha256(self) -> str:
        return fingerprint([x.model_dump(mode="json") for x in self.equities])

    def capability_document(self) -> dict:
        """One immutable payload for future backend gates, UI and suggestions."""
        body = {"version": self.version, "roster_sha256": self.roster_sha256,
                "supported": list(self.capabilities), "closed": list(self.closed_capabilities),
                "entities": [x.entity_id for x in self.equities],
                "recommendations": ["PE是什么", "PB是什么", "ROE是什么意思"],
                "conditional_recommendations": [
                    {"text": "解释这份收盘记录", "requires": ["admitted_close_snapshot", "model_execution_grant"]},
                    {"text": "这些数据不能说明什么", "requires": ["admitted_close_snapshot"]},
                ],
                "availability": {"versioned_knowledge": "implemented_isolation",
                    "clarification_and_safety": "implemented_isolation",
                    "verified_close_records": "pending_R2_real_admission",
                    "real_gemini_evidence_explanation": "pending_R3_real_source_chain",
                    "authenticated_history_evidence_and_sse": "fixture_verified_pending_R6_auth"},
                "production_enabled": False, "source_admitted": False,
                "model_execution_authorized": False}
        return {**body, "sha256": fingerprint(body)}
