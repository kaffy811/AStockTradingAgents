"""No-provider batching, source sufficiency and immutable cost controls."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.full_report import analysis_engine as engine
from app.services.full_report.analysis_contracts import MODULE_IDS
from app.services.full_report.execution_limits import output_limit
from app.services.full_report.reviews import ReviewError


def test_stage_limit_is_frozen_and_cannot_expand_call_bound():
    bundle = {'execution_limits': {'output_tokens': {'support': 1024, 'chapter': 6144}}}
    assert output_limit(bundle, 'support:chapters-initial:0', 8192) == 1024
    assert output_limit(bundle, 'chapter:M02', 4000) == 4000
    with pytest.raises(ReviewError):
        output_limit({'execution_limits': {'output_tokens': {'support': True}}}, 'support:x', 8192)
    with pytest.raises(ReviewError):
        output_limit({}, 'unit:x', -1)


def test_batch_bytes_split_without_losing_source_or_claim_attribution():
    spans = [{'ref': f's{i}', 'page': i, 'text': '原'*30000, 'block_id': str(i)} for i in range(5)]
    bundle = {'facts': {}, 'units': [{'segments': spans}]}
    claims = [{'claim_id': str(i), 'fact_ids': [], 'modules': [f'M0{i+1}'],
               'citations': [{'ref': f's{i}', 'quote': '原'*6}]} for i in range(5)]
    batches = list(engine.support_batches(bundle, claims))
    assert [c['claim_id'] for _, b in batches for c in b] == [str(i) for i in range(5)]
    assert len(batches) == 5


def test_source_precheck_never_waives_topic_and_requires_comparable_periods():
    topic = {'topic_id': 'M02.revenue', 'label': '营业收入变化', 'numeric_requirement': 'revenue_comparison'}
    bundle = {'identity': {'period_end': '2025-09-30'}, 'facts': {}}
    source = [{'text': '营业收入发生变化。'}]
    assert engine.repair_admission(bundle, 'M02', [topic], source, []) == ([], [topic])
    # An unrelated amount and a single current amount cannot supply YoY evidence.
    fact = {'fact_id': 'one', 'metric': 'revenue', 'value': '100', 'scope': 'consolidated',
            'ts_code': '000333.SZ', 'currency': 'CNY', 'unit': 'yuan', 'basis': 'ytd',
            'period_start': '2025-01-01', 'period_end': '2025-09-30', 'evidence': []}
    old = {**fact, 'fact_id': 'two', 'period_start': '2024-01-01', 'period_end': '2024-09-30'}
    assert engine.repair_admission(bundle, 'M02', [topic], source, [fact]) == ([], [topic])
    assert engine.repair_admission(bundle, 'M02', [topic], source, [fact, old]) == ([topic], [])
    wrong = {**old, 'scope': 'parent'}
    assert engine.repair_admission(bundle, 'M02', [topic], source, [fact, wrong]) == ([], [topic])


async def test_initial_chapter_checks_are_batched_and_resume_reuses_checkpoint(monkeypatch):
    """Synthetic unit/module fixtures exercise batching, never financial quality."""
    bundle = {'identity': {'report_type': 'q3'}, 'page_ledger': [], 'template': 'non_financial',
              'facts': {}, 'units': []}
    run = SimpleNamespace(id='synthetic', generation=1, input_bundle=bundle)
    recorded, support_calls = {}, []
    async def saved(_, key, **kw): return recorded.get(key)
    async def checkpoint(_, generation, key, value, **kw):
        if key in recorded:
            assert recorded[key] == value
        recorded[key] = value
    async def review(_, key, claims, **kw):
        support_calls.append((key, [c['claim_id'] for c in claims]))
        return claims, []
    async def generate(_, key, *args, **kw):
        return {'modules': [key.split(':')[1]], 'claims': [], 'gaps': []}
    # Stage validated candidates with unique module IDs; validation is deliberately
    # outside this plumbing test and remains fully tested by financial suites.
    def parts(raw):
        m = raw['modules'][0]
        return SimpleNamespace(gaps=[]), [SimpleNamespace(depends_on=[], key=m)], []
    def validate(c, *args, **kw):
        return {'claim_id': c.key, 'fact_ids': [], 'citations': [], 'validation': {}}, []
    monkeypatch.setattr(engine.store, 'saved', saved)
    monkeypatch.setattr(engine.store, 'checkpoint', checkpoint)
    monkeypatch.setattr(engine, 'limitations', lambda b: {})
    monkeypatch.setattr(engine, '_chapter_evidence', lambda *a: ([{'ref': 'one', 'text': '合成测试原件'}], []))
    monkeypatch.setattr(engine, '_missing_topics', lambda *a: [])
    monkeypatch.setattr(engine, '_draft_parts', parts)
    monkeypatch.setattr(engine, 'validate_claim', validate)
    monkeypatch.setattr(engine, '_support_review', review)
    generated = AsyncMock(side_effect=generate)
    monkeypatch.setattr(engine, 'generate', generated)
    chapters = await engine._chapters(run, [], sessions=None)
    assert len(chapters) == len(MODULE_IDS)
    batch = next(ids for key, ids in support_calls if key == 'chapters-initial')
    assert batch == list(MODULE_IDS)
    assert all(c['claims'][0]['modules'] == [c['module']] for c in chapters)
    assert not any(key.startswith('chapter-M') for key, _ in support_calls)
    await engine._chapters(run, [], sessions=None)
    assert generated.await_count == len(MODULE_IDS)
    assert sum(k == 'chapters-initial' for k, _ in support_calls) == 1
