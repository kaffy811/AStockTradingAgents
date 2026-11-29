"""Read-only data coverage, independent from process/schema readiness.

Never fetches a provider, starts a task, prepares a PDF or invokes a model.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services.industry_market_brief import read_industry_market

log = logging.getLogger(__name__)


async def chat_data_readiness(db: AsyncSession, *, cutoff: datetime | None = None) -> dict[str, Any]:
    cutoff = cutoff or datetime.now(timezone.utc)
    if cutoff.utcoffset() is None:
        raise ValueError("DATA_READINESS_AWARE_TIME_REQUIRED")
    sector: dict[str, Any] = {"status": "unavailable", "reason_code": "INDUSTRY_MARKET_SNAPSHOT_MISSING"}
    try:
        async with asyncio.timeout(4):
            result = await read_industry_market(db, cutoff)
        sector = {"status": result["fulfillment"], "reason_code": result["reason_code"],
                  "as_of": result["as_of"], "verified_sample_industries": len(result.get("records") or []),
                  "coverage_scope": "published_pilot_constituents_not_all_market"}
        if result.get("records"):
            scope = result["scope"]
            sector.update(trade_date=scope["trade_date"], batch_id=scope["batch_id"], input_hash=scope["input_hash"],
                          tracked_industries=scope["tracked_industries"],
                          is_official_industry_index=False)
            if result.get('_publication'):
                publication = result['_publication']
                sector.update(dataset_key=publication['dataset_key'], publication_id=publication['publication_id'],
                              revision=publication['revision'], quality_state='verified',
                              target_industries=publication['quality']['target_count'],
                              actual_trade_date=scope['trade_date'],
                              freshness_policy=publication['freshness_policy'])
    except Exception as exc:
        # Roll back a failed read before returning this session to its caller.
        try:
            async with asyncio.timeout(1):
                await db.rollback()
        except Exception:
            log.warning("chat_data_readiness_rollback_failed")
        log.warning("chat_data_readiness_failed error_class=%s", type(exc).__name__)
        sector = {"status": "unavailable", "reason_code": "DATA_READINESS_QUERY_FAILED"}
    return {
        "contract_version": "chat-data-readiness-v1", "queried_at": cutoff.isoformat(),
        "status": "partial" if sector.get("verified_sample_industries", 0) > 0 else "unavailable", "is_process_readiness": False,
        "capabilities": {
            "quote": {"status": "requires_request_validation", "coverage": "CN_SSE_SZSE_adapters",
                      "unverified_exchanges": ["BSE"], "observed_at": None,
                      "reason_code": "QUOTE_PROVIDER_NOT_PROBED"},
            "news": {"status": "requires_request_validation", "coverage_complete": False,
                     "reason_code": "NEWS_SCOPE_AND_WINDOW_REQUIRED"},
            "industry_market": sector,
            "broker_policy": {"status": "requires_corpus_validation" if settings.broker_policy_corpus_path else "unconfigured",
                              "reason_code": "CORPUS_NOT_INDEPENDENTLY_ACCEPTED" if settings.broker_policy_corpus_path else "BROKER_POLICY_NOT_CONFIGURED"},
            "report_qa": {"status": "requires_separate_acceptance" if settings.enable_report_qa else "disabled",
                          "reason_code": "REPORT_ACCEPTANCE_REQUIRED" if settings.enable_report_qa else "REPORT_QA_DISABLED"},
            "account_status": {"status": "not_connected", "reason_code": "ACCOUNT_CONNECTOR_REQUIRED"},
            "trade_execution": {"status": "not_connected", "reason_code": "TRADE_CONNECTOR_NOT_AVAILABLE"},
        },
        "provider_calls": 0, "model_calls": 0,
    }
