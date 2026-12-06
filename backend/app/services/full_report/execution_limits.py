"""Freeze output limits into each job; retries cannot silently change costs."""
from __future__ import annotations

from app.core.config import settings
from app.services.full_report.reviews import ReviewError

STAGES = ('unit', 'chapter', 'support', 'synthesis', 'followup')


def output_limits() -> dict[str, int]:
    return {stage: getattr(settings, f'full_analysis_{stage}_output_tokens') for stage in STAGES}


def output_limit(bundle: dict, key: str, requested: int) -> int:
    if type(requested) is not int or not 256 <= requested <= 8192:
        raise ReviewError('ANALYSIS_OUTPUT_LIMIT_INVALID', 503)
    stage = key.split(':')[0]
    limits = bundle.get('execution_limits', {}).get('output_tokens', {})
    selected = limits.get(stage, requested)
    if type(selected) is not int or not 256 <= selected <= 8192:
        raise ReviewError('ANALYSIS_OUTPUT_LIMIT_INVALID', 503)
    return min(requested, selected)
