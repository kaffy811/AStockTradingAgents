"""Read small, sealed publication payloads; never fetch or scan quote rows."""
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.industry_publication import IndustryPublication as Publication, IndustryPublicationEvent as Event
from app.services.chat_industry_ranking import MARKET_ZONE, MAX_AGE_DAYS
from app.services.industry_publication_quality import DATASET, L1, POLICY, CALCULATION, digest


def empty_result(cutoff: datetime, reason: str = 'INDUSTRY_MARKET_SNAPSHOT_MISSING') -> dict:
    return {'records': [], 'fulfillment': 'unavailable', 'reason_code': reason,
            'as_of': cutoff.isoformat(), 'coverage': 'industry_market_samples'}


def publication_projection(publication: Publication, available_at: datetime, cutoff: datetime) -> dict:
    from app.services.industry_market_brief import validate_publication
    today = cutoff.astimezone(MARKET_ZONE).date()
    if (publication.dataset_key != DATASET or publication.policy_version != POLICY
            or publication.calculation_version != CALCULATION
            or not publication.observed_at <= publication.validated_at <= publication.sealed_at <= available_at <= cutoff
            or publication.trade_date > today or digest(publication.payload) != publication.output_hash):
        raise ValueError('INDUSTRY_PUBLICATION_INTEGRITY_INVALID')
    metrics, quality = publication.payload['metrics'], publication.payload['quality']
    codes = {m['industry_code'] for m in metrics}
    if (quality['target_count'] != len(L1) or quality['verified_count'] != len(metrics)
            or codes | set(quality['failed_industries']) != set(L1)
            or codes & set(quality['failed_industries'])
            or any(m['sample_count'] * 10 < m['constituent_count'] * 9 for m in metrics)):
        raise ValueError('INDUSTRY_PUBLICATION_QUALITY_INVALID')
    scope = {'market': 'CN', 'industry_level': 1, 'trade_date': publication.trade_date.isoformat(),
        'query_market_date': today.isoformat(), 'query_as_of': cutoff.isoformat(),
        'fetched_at': publication.observed_at.isoformat(), 'published_at': available_at.isoformat(),
        'batch_id': str(publication.id), 'input_hash': publication.input_hash,
        'observed_industries': len(publication.payload['metrics']), 'tracked_industries': len(L1),
        'metric': 'equal_weight_observed_constituents_pct_chg', 'ranking_basis': 'sample_return_desc',
        'classification_source': 'sw_2021_swsresearch', 'is_official_industry_index': False}
    rows = []
    for rank, metric in enumerate(publication.payload['metrics'], 1):
        rows.append({**metric, 'avg_change_pct': float(Decimal(metric['avg_change_pct'])),
            'amount_cny': float(Decimal(metric['amount_cny'])), 'rank': rank, 'industry_level': 1,
            'evidence_id': sha256(f"{publication.id}:{metric['industry_code']}:{publication.input_hash}".encode()).hexdigest(),
            'trade_date': publication.trade_date.isoformat(), 'source': 'tushare_daily',
            'batch_id': str(publication.id), 'input_hash': publication.input_hash})
    validated = validate_publication({'scope': scope, 'records': rows})
    return {**validated, 'fulfillment': 'partial',
        'reason_code': 'INDUSTRY_MARKET_LIMITED' if publication.trade_date == today else 'INDUSTRY_MARKET_LATEST_ONLY',
        'as_of': publication.observed_at.isoformat(), 'coverage': 'industry_market_samples',
        '_publication': {'dataset_key': DATASET, 'publication_id': str(publication.id),
            'revision': publication.revision, 'quality': publication.payload['quality'],
            'policy_version': publication.policy_version, 'calculation_version': publication.calculation_version,
            'freshness_policy': 'legacy_four_calendar_days_compat_v2'}}


async def read_publication(db: AsyncSession, cutoff: datetime, *, environment: str = 'production') -> dict:
    if cutoff.utcoffset() is None or environment not in ('production', 'shadow'):
        raise ValueError('INDUSTRY_READ_SCOPE_INVALID')
    today = cutoff.astimezone(MARKET_ZONE).date()
    # DISTINCT ON reconstructs the head at the request's cutoff, including a
    # concurrent promotion after that cutoff. A revoke is a real null pointer,
    # not permission to resurrect an earlier revision of that same day.
    events = (await db.scalars(select(Event).where(Event.environment == environment,
        Event.dataset_key == DATASET, Event.trade_date <= today,
        Event.trade_date >= today - timedelta(days=MAX_AGE_DAYS), Event.occurred_at <= cutoff)
        .distinct(Event.trade_date).order_by(Event.trade_date.desc(), Event.generation.desc()))).all()
    for event in events:
        if event.to_publication_id is None:
            continue
        publication = await db.get(Publication, event.to_publication_id)
        if publication is None or (publication.dataset_key, publication.trade_date) != (DATASET, event.trade_date):
            continue
        try:
            return publication_projection(publication, event.occurred_at, cutoff)
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return empty_result(cutoff)
