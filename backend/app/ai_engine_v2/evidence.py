"""Owner-scoped immutable reads and bounded symmetric evidence retrieval.

Repositories must implement source admission, archive digest verification and
publication membership. A HMAC alone is not independent completeness evidence.
No client factor JSON is accepted by EvidenceRequest (extra='forbid').
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import logging
from typing import Protocol
from uuid import UUID

from .claims import Conflict, EvidenceContext, EvidenceItem, RoutePlan
from .contracts import EvidenceRequest
from .point_in_time import FactTimeError, validate_fact_time

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishedBundle:
    snapshot_id: UUID
    entity_id: str
    context: EvidenceContext
    templates: dict[str, str]
    archive_verified: bool
    authorized_for_owner: UUID


@dataclass(frozen=True)
class SearchScope:
    owner_id: UUID
    entity_id: str
    snapshot_id: UUID
    as_of: datetime
    allowed_capabilities: frozenset[str]


class SnapshotRepository(Protocol):
    async def load_published(self, scope: SearchScope) -> PublishedBundle:
        """Verify owner/entitlement, immutable archive and publication before return."""
        ...


class DualRetriever(Protocol):
    async def search(self, scope: SearchScope, *, counter: bool,
                     limit: int) -> tuple[EvidenceItem, ...]:
        """Apply the SAME hard scope/PIT filters to support and counter searches."""
        ...


@dataclass(frozen=True)
class AssembledEvidence:
    bundle: PublishedBundle
    support: tuple[EvidenceItem, ...]
    counter: tuple[EvidenceItem, ...]
    conflicts: tuple[Conflict, ...]
    counter_search_status: str


def _valid_fact(fact: EvidenceItem, scope: SearchScope, context: EvidenceContext) -> bool:
    if fact.subject_id != scope.entity_id or fact.required_capability not in scope.allowed_capabilities:
        return False
    if fact.source_entitlement != 'admitted':
        return False
    if (fact.time.recording_basis == 'observed_close'
            and 'source_time_unknown' not in context.missing_reason_codes):
        return False
    input_times = {item.snapshot_id:item.available_at for item in context.input_snapshots}
    try:
        validate_fact_time(fact,scope.as_of,input_times=input_times)
        for task in context.plan.tasks:
            validate_fact_time(fact,scope.as_of,input_times=input_times,task=task)
    except (ValueError, TypeError):
        return False
    for field in ('event_time', 'source_published_at', 'fetched_at', 'available_at', 'published_at', 'validated_at'):
        raw = getattr(fact.time, field)
        if raw is None:
            continue
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if value > scope.as_of:
            return False
    return True


def detect_conflicts(facts: tuple[EvidenceItem, ...], *, as_of: datetime) -> tuple[Conflict, ...]:
    """One explicit cross-window tension rule, never an inferred causal claim.

    Other MACD/cash-quality rules require their own validated inputs; they are
    not approximated by a sign or an LLM opinion here.
    """
    indexed = {f.metric_id: f for f in facts if f.value is not None}
    price, profit = indexed.get('return_20d'), indexed.get('net_profit_parent')
    if not price or not profit or price.subject_id != profit.subject_id:
        return ()
    if price.unit != 'ratio' or profit.unit != 'CNY':
        return ()
    if Decimal(price.value) <= 0 or Decimal(profit.value) >= 0:
        return ()
    return (Conflict(conflict_id='price_profit_tension', rule_id='price_positive_profit_negative_v1',
                     relation='cross_dimension_tension', subject_id=price.subject_id,
                     support_refs=[price.evidence_id], counter_refs=[profit.evidence_id],
                     confirmed_at=as_of.isoformat().replace('+00:00', 'Z'),
                     limitation_code='different_horizons_not_causation'),)


async def assemble_evidence(request: EvidenceRequest, *, owner_id: UUID,
                            as_of: datetime, capabilities: frozenset[str],
                            repository: SnapshotRepository, retriever: DualRetriever) -> AssembledEvidence:
    if as_of.tzinfo is None:
        raise ValueError('AS_OF_TIMEZONE_REQUIRED')
    scope = SearchScope(owner_id, request.entity_id, request.snapshot_id, as_of, capabilities)
    bundle = await asyncio.wait_for(repository.load_published(scope), timeout=2)
    if bundle.authorized_for_owner != owner_id:
        raise PermissionError('EVIDENCE_OWNER_MISMATCH')
    if (not bundle.archive_verified or bundle.snapshot_id != request.snapshot_id or
            bundle.entity_id != request.entity_id or bundle.context.fixture_only):
        raise ValueError('EVIDENCE_NOT_ADMITTED')
    if datetime.fromisoformat(bundle.context.as_of.replace('Z', '+00:00')) != as_of:
        raise ValueError('CONTEXT_AS_OF_MISMATCH')
    if not set(bundle.context.enabled_capabilities) <= capabilities:
        raise PermissionError('CAPABILITY_NOT_ENABLED')
    for fact in bundle.context.evidence:
        if not _valid_fact(fact, scope, bundle.context):
            raise ValueError('EVIDENCE_SCOPE_OR_TIME_INVALID')
    results = await asyncio.gather(
        asyncio.wait_for(retriever.search(scope, counter=False, limit=8), timeout=2),
        asyncio.wait_for(retriever.search(scope, counter=True, limit=8), timeout=2),
        return_exceptions=True,
    )
    # Retrieved records can only select already admitted facts in this immutable
    # bundle. A synthetic text row never earns a new fact ID by being retrieved.
    admitted = {x.evidence_id: x for x in bundle.context.evidence}

    def selected(value: object) -> tuple[EvidenceItem, ...]:
        if isinstance(value, BaseException):
            log.warning('V2 evidence search unavailable type=%s', type(value).__name__)
            return ()
        if not isinstance(value, tuple) or len(value) > 8:
            raise ValueError('RETRIEVER_RESULT_LIMIT')
        return tuple({f.evidence_id: admitted[f.evidence_id] for f in value
                      if isinstance(f, EvidenceItem) and f.evidence_id in admitted
                      and f == admitted[f.evidence_id] and _valid_fact(f, scope, bundle.context)}.values())

    support, counter = selected(results[0]), selected(results[1])
    status = ('search_unavailable' if isinstance(results[1], BaseException) else
              'qualified_counter_found' if counter else 'searched_no_qualified_counter')
    conflicts = detect_conflicts(tuple(bundle.context.evidence), as_of=as_of)
    # Conflicts are inputs to a server claim-permit builder. They cannot be
    # published as a free sentence or silently inserted into an old context.
    return AssembledEvidence(bundle, support, counter, conflicts, status)
