// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { calculationGroups, contentStatus, CONTENT_VERSION } from '../utils/fullReportPresentation.js'

const calculation = (id, row, changes = {}) => ({ calculation_id: id, formula_id: 'parent_profit_margin',
  formula_version: 'v2', ts_code: '300750.SZ', scope: 'consolidated', period_start: '2025-01-01', period_end: '2025-12-31',
  period_basis: 'cumulative', unit: 'percent', value_decimal: '20', operands: [{
    fact_id: id, metric: 'parent_net_profit', ts_code: '300750.SZ', scope: 'consolidated', currency: 'CNY', unit: 'CNY',
    value: '100', basis: 'cumulative', period_start: '2025-01-01', period_end: '2025-12-31',
    evidence: [{ evidence_id: row, row_index: row, column_index: 1, raw_value: '100', raw_unit: '元', report_id: 1, pdf_sha256: 'a'.repeat(64) }],
  }], ...changes })

describe('full report content presentation', () => {
  it('old results and unknown contract versions never claim content readiness', () => {
    expect(contentStatus({ content_readiness: 'ready' })).toBe('unassessed')
    expect(contentStatus({ content_contract_version: 'unknown', content_readiness: 'ready' })).toBe('unassessed')
    expect(contentStatus({ content_contract_version: CONTENT_VERSION, content_readiness: 'partial' })).toBe('partial')
  })
  it('equal values retain every row candidate and fact ID without promoting a canonical row', () => {
    const rows = [calculation('one', 3), calculation('two', 7)]
    const original = JSON.stringify(rows), groups = calculationGroups(rows)
    expect(groups).toHaveLength(1); expect(groups[0].candidates).toHaveLength(2)
    expect(groups[0].candidates.map(c => c.operands[0].fact_id)).toEqual(['one', 'two'])
    expect(groups[0].candidates.map(c => c.operands[0].evidence[0].row_index)).toEqual([3, 7])
    expect(JSON.stringify(rows)).toBe(original)
    expect(groups[0].approved).toBeUndefined()
  })
  it.each([
    { ts_code: '600519.SH' }, { period_end: '2024-12-31' }, { scope: 'issuer_disclosed' },
    { formula_id: 'operating_cash_conversion' }, { unit: 'ratio' },
  ])('same numerical result with different meaning stays separate: %j', changes => {
    expect(calculationGroups([calculation('one', 3), calculation('two', 7, changes)])).toHaveLength(2)
  })
  it('same value in a revised PDF or different period operand never merges', () => {
    const first = calculation('one', 3), second = calculation('two', 7)
    second.operands[0].evidence[0].pdf_sha256 = 'b'.repeat(64)
    expect(calculationGroups([first, second])).toHaveLength(2)
    second.operands[0].evidence[0].pdf_sha256 = 'a'.repeat(64)
    second.operands[0].period_start = '2025-04-01'
    expect(calculationGroups([first, second])).toHaveLength(2)
  })
  it('equal revenue and total revenue retain separate identities', () => {
    const a=calculation('revenue',1), b=calculation('total',2)
    a.operands[0].metric='revenue'; b.operands[0].metric='total_revenue'
    expect(calculationGroups([a,b])).toHaveLength(2)
  })
})
