"""Accounting sign fidelity and bounded, auditable chapter repair."""
import pytest
from app.services.full_report.analysis_validation import reported_value_in_quote

@pytest.mark.parametrize('quote,raw,accepted',[
    ('融资现金流 (68,843,102) 19,961,078','-68843102',True),
    ('融资现金流 (68,843,102) 19,961,078','68843102',False),
    ('投资现金流 18,851,353 (90,564,488)','-90564488',True),
    ('投资现金流 18,851,353 (90,564,488)','90564488',False),
    ('营业成本 −269,119,449 235,907,649','-269119449',True),
    ('营业收入 100 90','10',False),
    ('营业收入 100 90','100',True),
    ('营业收入 100 90','-100',False),
])
def test_accounting_parentheses_preserve_exact_sign_and_number(quote,raw,accepted):
    assert reported_value_in_quote(quote,raw) is accepted


def test_quote_options_are_real_complete_lines_and_never_manufactured_numbers():
    from app.services.full_report.analysis_engine import _quote_options
    spans=[{'ref':'p1:native-text:0','text':'项目  本期  上期\n筹资现金流 (100) 90\n'+'长'*301}]
    opts=_quote_options(spans)
    assert all(6<=len(o['quote'])<=300 and o['quote'] in spans[0]['text'] for o in opts)
    assert any('(100)' in o['quote'] for o in opts)


def test_other_period_column_and_label_notes_do_not_supply_selected_amount():
    row='经营现金流（注1） 100 (100)'
    assert not reported_value_in_quote(row,'-100',column_index=1,row_label='经营现金流')
    assert reported_value_in_quote(row,'-100',column_index=2,row_label='经营现金流')
    assert reported_value_in_quote(row,'100',column_index=1,row_label='经营现金流')
    assert not reported_value_in_quote(row,'100',column_index=2,row_label='经营现金流')
    assert not reported_value_in_quote('经营现金流（注1） 100 90','-1')


def test_label_only_quote_has_no_amount_and_does_not_throw():
    assert not reported_value_in_quote('经营活动产生的现金流量净额','100',column_index=1,row_label='经营活动产生的现金流量净额')
