"""Shared explicit security references and snapshot follow-up scope checks."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

_BARE_CN_REFERENCE = re.compile(
    r"(?<![a-z0-9_.])([0-9]{6})(?![a-z0-9_]|\.[0-9]|,[0-9]{3}(?![0-9])"
    r"|\s*(?:[%％]|(?:万亿|万|亿)?(?:元|手|股(?!票|价|市|东|息|本|权))|[万亿](?![\u4e00-\u9fff])|CNY|USD|HKD))", re.I)


class QuestionScopeError(Exception):
    def __init__(self, code: str, status: int = 409) -> None:
        self.code, self.status = code, status
        super().__init__(code)


def question_cn_references(question: str) -> set[str]:
    from app.services.report_period import REPORT_ID_REFERENCE
    text = REPORT_ID_REFERENCE.sub(' ', unicodedata.normalize('NFKC', question))
    return set(_BARE_CN_REFERENCE.findall(text))


async def validate_snapshot_question(db: AsyncSession, question: str, identity: dict[str, Any],
                                     facts: dict[str, Any] | None = None) -> set[str] | None:
    from app.services.security_entity_resolver import qualified_cn_codes, security_entity_resolver
    from app.services.report_period import REPORT_ID_REFERENCE, parse_report_period
    normalized = unicodedata.normalize('NFKC', question)
    expected = identity['ts_code']
    if (question_cn_references(normalized) - {expected.split('.')[0]} or qualified_cn_codes(normalized) - {expected}):
        raise QuestionScopeError('REPORT_SECURITY_CONFLICT')
    ids = {int(m[1]) for m in REPORT_ID_REFERENCE.finditer(normalized)}
    if ids - {identity['report_id']}:
        raise QuestionScopeError('REPORT_SELECTION_CONFLICT')
    # An explicitly named different document must not silently reuse this snapshot.
    if re.search(r'年报|年度报告|半年报|中报|季报', normalized):
        period = parse_report_period(normalized)
        if not period.matches(identity['report_year'], identity['report_type'], identity['period_end'], report_id=identity['report_id']):
            raise QuestionScopeError('REPORT_SELECTION_CONFLICT')
    from app.services.full_report.followup_boundaries import FIXED_GENERIC_QUESTIONS
    generic_question = normalized.strip() in {unicodedata.normalize('NFKC', q) for q in FIXED_GENERIC_QUESTIONS}
    if generic_question:
        # These exact server-controlled questions contain no company/code name.
        # Named/modified questions still require the full security directory.
        names = set()
    else:
        try:
            names = await asyncio.wait_for(security_entity_resolver.resolve_cn_name_mentions(db, normalized), timeout=6)
        except Exception:
            raise QuestionScopeError('REPORT_SECURITY_DIRECTORY_UNAVAILABLE',503) from None
    if names is None:
        raise QuestionScopeError('REPORT_SECURITY_DIRECTORY_UNAVAILABLE',503)
    if names and names != {expected}:
        raise QuestionScopeError('REPORT_SECURITY_CONFLICT')
    if not names and re.search(r'股份有限公司|有限责任公司|有限公司', normalized):
        raise QuestionScopeError('REPORT_SECURITY_UNCONFIRMED')
    if facts is None:
        return None
    if generic_question:
        # These questions ask for the snapshot as a whole or a scope boundary,
        # not a specific numeric metric. Do not require a nonexistent forecast
        # fact before producing the controlled "no forecast evidence" answer.
        return set(facts)
    from app.services.report_fact_publication import ReportFact, conflicting_fact_periods, requested_metrics, select_report_facts
    metrics = requested_metrics(normalized)
    if not metrics:
        return set(facts)
    if conflicting_fact_periods(normalized):
        raise QuestionScopeError('REPORT_PERIOD_UNCONFIRMED')
    text = REPORT_ID_REFERENCE.sub(' ', normalized)
    years = {int(m) for m in re.findall(r'(?<![0-9.])(20[0-9]{2})(?![0-9.])',text)}
    explicit = parse_report_period(normalized)
    if explicit.period_end:
        years.add(int(explicit.period_end[:4]))
    if not years:
        years = {identity['report_year']} if re.search(r'多少|数值|金额|EPS|ROE',text,re.I) else {
            int(f['period_end'][:4]) for f in facts.values()}
    candidates = [ReportFact.model_validate(f) for f in facts.values()]
    from app.services.full_report.parser import digest
    # The legacy scoped selector regenerates IDs with its own serializer. Match
    # the complete typed record, including original evidence, then retain this
    # snapshot's canonical ID. Never join on metric/value alone.
    canonical_ids = {digest(f.model_dump(mode='json',exclude={'fact_id'})):f.fact_id for f in candidates}
    allowed = set()
    for year in sorted(years):
        selected = select_report_facts(normalized, {**identity,'report_year':year,
            'period_end':f"{year}{identity['period_end'][4:]}"}, candidates)
        selected = [f for f in selected if digest(f.model_dump(mode='json',exclude={'fact_id'})) in canonical_ids and
                    (not explicit.period_end or f.period_end.isoformat()==explicit.period_end)]
        if not selected:
            raise QuestionScopeError('ANALYSIS_METRIC_NOT_IN_SNAPSHOT')
        allowed.update(canonical_ids[digest(f.model_dump(mode='json',exclude={'fact_id'}))] for f in selected)
    if not allowed:
        raise QuestionScopeError('ANALYSIS_METRIC_NOT_IN_SNAPSHOT')
    return allowed
