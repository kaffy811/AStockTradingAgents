"""Bounded, owner-scoped replay of checked evidence; never calls a provider."""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import ValidationError

from app.models.chat import ChatEvidenceSnapshot, ChatMessage, ChatSession
from app.services.report_fact_publication import MAX_FACTS, ReportFact

_EOD_FIELDS = (
    "request_local_evidence_id", "metric", "canonical_value", "display_value",
    "display_unit", "unit", "as_of", "available_at", "report_period", "source",
    "batch_id", "input_hash", "fetched_at", "ts_code", "price_basis",
)
_GENERAL_FIELDS = (
    "fact_id", "entity", "metric", "period", "unit", "value", "source",
    "ts_code", "source_symbol", "provider", "available_at", "adjustment_requested",
    "interval_start", "start_close", "end_close", "quote_status",
)
_FORMAT_FIELDS = ("conversion", "decimal_places", "rounding")


def _scalars(row: dict, fields: tuple[str, ...]) -> dict:
    return {
        key: val for key in fields
        if (val := row.get(key)) is not None
        and (type(val) in (bool, int) or (isinstance(val, str) and len(val) <= 256))
    }


def answer_digest(answer: str) -> str:
    return hashlib.sha256(answer.encode("utf-8")).hexdigest()


def evidence_digest(payload: dict) -> str:
    return answer_digest(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))


def verify_evidence_snapshot(snapshot: ChatEvidenceSnapshot, answer: str) -> None:
    if not (
        hmac.compare_digest(evidence_digest(snapshot.payload), snapshot.payload_sha256)
        and hmac.compare_digest(answer_digest(answer), snapshot.answer_sha256)
    ):
        raise ValueError("CHAT_EVIDENCE_INTEGRITY_FAILURE")


def verify_message_evidence(message: ChatMessage, snapshot: ChatEvidenceSnapshot | None) -> None:
    expects_evidence = (message.msg_metadata or {}).get("evidence_available") is True
    if expects_evidence != (snapshot is not None):
        raise ValueError("CHAT_EVIDENCE_INTEGRITY_FAILURE")
    if snapshot is not None:
        verify_evidence_snapshot(snapshot, message.content)


def build_evidence_payload(metadata: dict) -> dict[str, Any] | None:
    if metadata.get('route') == 'market_news' and metadata.get('market_news_publication'):
        from app.services.chat_market_news import validate_market_news
        publication = validate_market_news(metadata['market_news_publication'])
        return _bounded_payload({'version': 7, 'kind': 'market_news', 'source_count': len(publication['records']), **publication})
    if metadata.get('market_evidence'):
        from app.services.chat_market_evidence import combine_market_evidence
        bundles = combine_market_evidence(metadata['market_evidence'])
        related = build_evidence_payload({key: value for key, value in metadata.items() if key != 'market_evidence'})
        return _bounded_payload({'version': 6, 'kind': 'market_bundle', 'market': bundles,
                                 'source_count': sum(len(row['facts']) for row in bundles), 'related_evidence': related})
    if metadata.get('route') == 'industry_market' and metadata.get('industry_market_publication'):
        from app.services.industry_market_brief import validate_publication
        publication = validate_publication(metadata['industry_market_publication'])
        return _bounded_payload({'version':5,'kind':'industry_market', 'source_count':len(publication['records']), **publication})
    if metadata.get('route') == 'broker_policy' and metadata.get('policy_evidence'):
        from app.services.broker_policy_retrieval import PolicyCitation, PolicyScope
        scope = PolicyScope.model_validate(metadata['policy_scope'])
        rows = [PolicyCitation.model_validate(row) for row in metadata['policy_evidence']]
        if not 1 <= len(rows) <= 8 or any(
                any(getattr(row, key) != getattr(scope, key) for key in ('institution', 'market', 'product', 'audience', 'language'))
                or row.available_at > scope.as_of or row.effective_from > scope.as_of
                or (row.effective_to is not None and scope.as_of >= row.effective_to) for row in rows):
            raise ValueError('POLICY_EVIDENCE_SCOPE_MISMATCH')
        return _bounded_payload({'version': 4, 'kind': 'broker_policy', 'scope': scope.model_dump(mode='json'),
                                 'source_count': len(rows), 'records': [row.model_dump(mode='json') for row in rows]})
    if publication := metadata.get("checked_publication"):
        records = publication["records"]
        if (
            (publication["kind"] != metadata.get("route") and not (
                metadata.get('route') == 'company_overview' and publication['kind'] == 'company_news'))
            or publication["kind"] not in {"company_news", "industry_hot_stocks"}
            or not 1 <= len(records) <= 20
            or publication["source_count"] != len(records)
        ):
            raise ValueError("CHAT_EVIDENCE_PUBLICATION_INVALID")
        # Legacy clients label all v2 company news as official disclosures.
        # They must reject, rather than mislabel, newly introduced media rows.
        has_media = publication["kind"] == "company_news" and any(
            isinstance(row, dict) and row.get("source_type") == "media_report" for row in records
        )
        return _bounded_payload({**publication, "version": 3 if has_media else 2})
    validation = metadata.get("numeric_validation") or {}
    skill = metadata.get("skill_data") or {}
    if metadata.get("route") == "stock_eod_research" and validation.get("valid") is True:
        rows = []
        for row in (validation.get("evidence_basis") or [])[:50]:
            if isinstance(row, dict):
                item = _scalars(row, _EOD_FIELDS)
                if isinstance(row.get("format_rule"), dict):
                    item["format_rule"] = _scalars(row["format_rule"], _FORMAT_FIELDS)
                rows.append(item)
        kind = "stock_eod"
    elif skill.get("report_facts"):
        rows = []
        for row in skill["report_facts"][:MAX_FACTS]:
            try:
                rows.append(ReportFact.model_validate(row).model_dump(mode="json"))
            except ValidationError:
                continue
        kind = "report_fact_catalog"
    else:
        rows = [
            _scalars(row, _GENERAL_FIELDS) for row in (skill.get("verified_facts") or [])[:30]
            if isinstance(row, dict)
        ]
        kind = "financial_fact_catalog"
    if not rows:
        return None
    payload = {
        "version": 1, "kind": kind, "facts": rows,
        "scope": _scalars(metadata, ("market", "symbol", "ts_code", "as_of", "analysis_as_of")),
    }
    if kind == "stock_eod":
        payload["validation"] = {
            "valid": True,
            "claims": [
                _scalars(row, _EOD_FIELDS)
                for row in (validation.get("checked_claims") or [])[:50]
                if isinstance(row, dict)
            ],
        }
    return _bounded_payload(payload)


def _bounded_payload(payload: dict) -> dict:
    if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 48 * 1024:
        raise ValueError("CHAT_EVIDENCE_SIZE_EXCEEDED")
    return payload


async def replay_evidence(
    db: AsyncSession, session_id: uuid.UUID, message_id: uuid.UUID, user_id: uuid.UUID,
) -> dict[str, Any] | None:
    statement = (
        select(ChatMessage, ChatEvidenceSnapshot)
        .outerjoin(ChatEvidenceSnapshot, ChatEvidenceSnapshot.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatMessage.id == message_id, ChatMessage.session_id == session_id,
            ChatMessage.user_id == user_id, ChatSession.user_id == user_id,
            ChatSession.status != "deleted", ChatMessage.role == "assistant",
        )
    )
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        return None
    message, snapshot = row
    verify_message_evidence(message, snapshot)
    if snapshot is None:
        return None
    return {
        "message_id": str(message_id), "payload": snapshot.payload,
        "payload_sha256": snapshot.payload_sha256, "answer_sha256": snapshot.answer_sha256,
        "captured_at": snapshot.created_at.isoformat(),
    }
