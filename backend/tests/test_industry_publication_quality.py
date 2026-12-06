from datetime import datetime, timedelta
from decimal import Decimal
from copy import deepcopy

import pytest

from app.services.chat_industry_ranking import MARKET_ZONE
from app.services.industry_publication_quality import (
    RecordedInputs, QualityRejected, validate_and_aggregate, number,
)
from tests.industry_v2_fixtures import inputs_for


def validate(data):
    return validate_and_aggregate(data, datetime.now(MARKET_ZONE))


def changed(original, mutate):
    data = deepcopy(original.model_dump(mode='python'))
    mutate(data)
    return RecordedInputs.model_validate(data)


def test_industry_sample_includes_st_and_uses_same_denominator_and_statistics():
    data = inputs_for(sectors={'801780': ('银行', 10)}, prefix='*ST合成')
    result = validate(data)
    row = result['metrics'][0]
    assert row['sample_count'] == row['constituent_count'] == 10
    assert row['coverage_pct'] == 100.0 and row['avg_change_pct'] == '10'
    assert row['amount_cny'] == '10000000'
    assert result['quality']['verified_count'] == 1
    assert result['quality']['target_count'] == 9
    assert result['quality']['coverage_by_industry']['801780']['sample_count'] == row['sample_count']


def test_rounded_90_is_not_a_release_gate():
    data = inputs_for(sectors={'801780': ('银行', 249)}, missing=25)
    assert round(100 * 224 / 249, 1) == 90.0
    with pytest.raises(QualityRejected) as error:
        validate(data)
    assert error.value.code == 'NO_VERIFIED_L1'
    assert error.value.report['failed_industries']['801780'] == 'INDUSTRY_COVERAGE_INSUFFICIENT'
    assert Decimal(error.value.report['coverage_by_industry']['801780']['ratio']) < Decimal('0.9')


def test_all_membership_sources_failed_never_yield_a_candidate():
    data = changed(inputs_for(), lambda d: d.update(membership={}))
    with pytest.raises(QualityRejected, match='NO_VERIFIED_L1') as error:
        validate(data)
    assert len(error.value.report['failed_industries']) == 9


def test_second_level_sector_is_not_the_tenth_l1():
    data = inputs_for(sectors={'801081': ('半导体', 2)})
    with pytest.raises(QualityRejected, match='NO_VERIFIED_L1'):
        validate(data)


def test_bad_sector_does_not_swallow_a_valid_sector():
    data = changed(inputs_for(), lambda d: d['membership']['801780']['source'].update(completeness='unknown'))
    result = validate(data)
    assert [m['industry_code'] for m in result['metrics']] == ['801120']
    assert result['quality']['failed_industries']['801780'] == 'MEMBERSHIP_UNVERIFIED'


@pytest.mark.parametrize('field,value', [('close', -1), ('close', True), ('pct_chg', -110),
                                        ('pct_chg', '10.03000001'), ('change', '1.01000001'),
                                        ('close', '1e-1000000'), ('close', 'NaN')])
def test_invalid_prices_or_returns_are_excluded_without_llm_repair(field, value):
    data = changed(inputs_for(), lambda d: d['quote_rows'][0].update({field: value}))
    result = validate(data)
    assert [m['industry_code'] for m in result['metrics']] == ['801120']
    assert result['quality']['coverage_by_industry']['801780']['sample_count'] == 1


def test_pct_compatibility_boundary_is_exact_decimal():
    data = changed(inputs_for(), lambda d: d['quote_rows'][0].update(pct_chg='10.03'))
    assert validate(data)['quality']['verified_count'] == 2


def test_l1_overlap_is_quarantined_not_double_counted():
    data = inputs_for()
    shared = data.quote_rows[0]['ts_code']
    data = changed(data, lambda d: d['membership']['801120']['rows'][0].update(ts_code=shared))
    with pytest.raises(QualityRejected, match='NO_VERIFIED_L1') as error:
        validate(data)
    assert set(error.value.report['failed_industries'].values()) == {
        'MEMBERSHIP_L1_OVERLAP', 'MEMBERSHIP_SOURCE_UNAVAILABLE'}


@pytest.mark.parametrize('kind', ['future', 'unknown_completeness', 'missing_completeness_ref', 'intraday_quote', 'boolean_calendar'])
def test_future_unknown_or_intraday_inputs_never_gain_publication_ids(kind):
    def mutate(d):
        if kind == 'future': d['quote_source']['observed_at'] = datetime.now(MARKET_ZONE) + timedelta(days=1)
        if kind == 'unknown_completeness': d['quote_source']['completeness'] = 'unknown'
        if kind == 'missing_completeness_ref': d['quote_source']['verification_ref'] = None
        if kind == 'intraday_quote': d['quote_source']['observed_at'] = d['quote_source']['observed_at'].replace(hour=14)
        if kind == 'boolean_calendar': d['calendar_row']['is_open'] = True
    with pytest.raises(QualityRejected):
        validate(changed(inputs_for(), mutate))


def test_unknown_master_identity_is_not_guessed_from_prefix():
    data = changed(inputs_for(), lambda d: d['security_master_codes'].pop())
    with pytest.raises(QualityRejected, match='QUOTE_IDENTITY_DATE_OR_DUPLICATE'):
        validate(data)


def test_current_members_cannot_claim_a_historical_recording():
    data = changed(inputs_for(), lambda d: [entry['source'].update(observed_at=datetime.now(MARKET_ZONE))
                                           for entry in d['membership'].values()])
    with pytest.raises(QualityRejected, match='NO_VERIFIED_L1'):
        validate(data)


def test_excess_decimal_exponent_is_bounded_before_formatting():
    with pytest.raises(ValueError):
        number('1e-1000000000')
