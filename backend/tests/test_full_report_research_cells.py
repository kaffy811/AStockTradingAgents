"""Research expense admission is source-bound, never total R&D or a parent zero."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_evidence import make_bundle
from app.services.full_report.analysis_validation import render_claim, validate_claim
from app.services.full_report.financial_cells import statement_cells
from app.services.full_report.parser import extract_full_report
from app.services.full_report.preparation import _financial_inventory
from app.services.verified_report_revision import VerifiedReportRevision

IDENTITY = {'report_id': 22842, 'ts_code': '000333.SZ', 'report_year': 2025,
            'report_type': 'q3', 'period_end': '2025-09-30',
            'pdf_url': 'https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF'}
PDF_SHA = '9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90'


@pytest.mark.parametrize('label,expected', [('研发费用', 2), ('研究与开发费用', 2),
                                          ('研发投入', 0), ('资本化研发支出', 0)])
def test_only_explicit_expense_rows_are_registered(label: str, expected: int) -> None:
    source = ('合并利润表\n单位：人民币千元\n'
              '项目  2025年1-9月  2024年1-9月\n' + label + '  (100)  (90)')
    rev = VerifiedReportRevision(22842, '000333.SZ', 'b' * 64, IDENTITY['pdf_url'], ((1, source),))
    facts, _ = statement_cells(IDENTITY, rev)
    found = [f for f in facts if f.metric == 'research_expense']
    assert len(found) == expected
    if found:
        assert {f.value for f in found} == {-100000, -90000}
        assert all(f.scope == 'consolidated' and f.basis == 'cumulative' and f.unit == 'CNY' for f in found)


@pytest.fixture(scope='module')
def original_bundle():
    root = os.environ.get('FULL_REPORT_GOLDEN_DIR')
    if not root:
        pytest.skip('FULL_REPORT_GOLDEN_DIR required for the official original test')
    path = Path(root) / '000333.SZ-2025-q3.pdf'
    content = path.read_bytes()
    assert hashlib.sha256(content).hexdigest() == PDF_SHA
    parsed = extract_full_report(content)
    pages = parsed['pages']
    rev = VerifiedReportRevision(22842, '000333.SZ', PDF_SHA, IDENTITY['pdf_url'],
                                 tuple((p['physical_page'], p['text']) for p in pages))
    records, conflicts, provenance = _financial_inventory(IDENTITY, rev, datetime.now(timezone.utc), pages=pages)
    assert not conflicts
    manifest = {'template': 'non_financial', 'requirements': {}, 'facts': records,
                'financial_cell_provenance': provenance, 'gaps': [], 'conflicts': []}
    frozen = make_bundle(manifest, pages, IDENTITY, {'pdf_sha256': PDF_SHA}, [])
    assert not frozen['gaps']
    return frozen, provenance


def test_real_rd_columns_units_accounting_sign_and_geometry(original_bundle) -> None:
    b, origins = original_bundle
    research = [f for f in b['facts'].values() if f['metric'] == 'research_expense']
    assert len(research) == 4  # Two projections of two economic cells, not four independent facts.
    assert {(f['period_end'], f['value']) for f in research} == {
        ('2025-09-30', '-12944475000'), ('2024-09-30', '-11401492000')}
    assert all(f['basis'] == 'cumulative' and f['scope'] == 'consolidated' and f['currency'] == 'CNY'
               and f['unit'] == 'CNY' and f['value'] != '0' for f in research)
    proofs = {o['evidence_id']: o for o in origins}
    for f in research:
        for e in f['evidence']:
            assert e['page_start'] == 8 and e['column_index'] in (1, 2) and e['raw_unit'] == '千元'
            proof = proofs[e['evidence_id']]
            assert len(proof['header']['column_path']) == 4
            assert proof['header']['restatement_rows']
    assert sum(bool(proofs[e['evidence_id']].get('native_cell_locator')) for f in research for e in f['evidence']) == 2


def rd_claim(b: dict) -> DraftClaim:
    facts = {f['period_end']: f for f in b['facts'].values() if f['metric'] == 'research_expense'}
    current, prior = facts['2025-09-30'], facts['2024-09-30']
    segment = next(s for u in b['units'] for s in u['segments'] if s['page'] == 8 and s['source_channel'] == 'native')
    line = next(line for line in segment['text'].splitlines() if line.strip().startswith('研发费用'))
    return DraftClaim(kind='reported', text='累计研发费用本期{{fact:' + current['fact_id'] + '}}，上年同期{{fact:' + prior['fact_id'] + '}}。',
                      reasoning='该行列示两期合并研发费用。', limitations='不能将费用金额直接等同于资本化研发投入或现金流出。',
                      citations=[{'ref': segment['ref'], 'quote': line.strip()}],
                      fact_ids=[current['fact_id'], prior['fact_id']])


def test_real_rd_amounts_are_code_rendered_and_preserve_the_original_period(original_bundle) -> None:
    b, _ = original_bundle
    c, errors = validate_claim(rd_claim(b), b)
    assert not errors
    rendered = render_claim(c, b['facts'])
    assert '-12,944,475,000 元' in rendered['text'] and '-11,401,492,000 元' in rendered['text']
    assert '研发费用' in rendered['text'] and '累计；合并' in rendered['text']


@pytest.mark.parametrize('prefix,code', [('第三季度单季研发费用本期', 'NUMERIC_PERIOD_BASIS_MISMATCH'),
                                        ('母公司研发费用本期', 'NUMERIC_ENTITY_SCOPE_MISMATCH'),
                                        ('营业成本本期', 'NUMERIC_METRIC_LABEL_MISMATCH')])
def test_real_rd_cannot_replace_other_basis_entity_or_metric(original_bundle, prefix, code) -> None:
    b, _ = original_bundle
    d = rd_claim(b)
    bad = d.model_copy(update={'text': d.text.replace('累计研发费用本期', prefix)})
    c, errors = validate_claim(bad, b)
    assert c is None and code in errors
