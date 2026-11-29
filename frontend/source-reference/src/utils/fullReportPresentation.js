// Presentation only: grouping never selects a canonical row or grants admission.
export const CONTENT_VERSION = 'full-analysis-content-v3-quarter-scope'

export function contentStatus(result) {
  if (result?.content_contract_version !== CONTENT_VERSION) return 'unassessed'
  return result.content_readiness === 'ready' ? 'ready' : 'partial'
}

export function calculationGroups(calculations = []) {
  const groups = new Map()
  for (const calculation of calculations) {
    const operands = (calculation.operands || []).map(f => ({
      ts_code: f.ts_code, metric: f.metric, scope: f.scope, currency: f.currency, unit: f.unit,
      period_start: f.period_start, period_end: f.period_end, basis: f.basis, value: String(f.value),
      revisions: [...new Set((f.evidence || []).map(e => `${e.report_id}:${e.pdf_sha256}`))].sort(),
    }))
    const key = JSON.stringify({ formula: calculation.formula_id, version: calculation.formula_version,
      ts_code: calculation.ts_code, scope: calculation.scope, period_start: calculation.period_start,
      period_end: calculation.period_end, basis: calculation.period_basis, unit: calculation.unit,
      value: calculation.value_decimal, operands })
    if (!groups.has(key)) groups.set(key, { key, calculation, candidates: [] })
    groups.get(key).candidates.push(calculation)
  }
  return [...groups.values()]
}

export const formulaLabels = {
  operating_cash_conversion: '经营现金流净额 / 归母净利润（口径不同）',
  parent_profit_margin: '归母净利润 / 营业收入',
  year_on_year_change: '同口径同比变化',
  cumulative_cashflow_difference: '累计经营现金流差额',
}

export const metricLabels = { operating_cashflow: '经营现金流净额', parent_net_profit: '归母净利润',
  net_profit: '净利润', revenue: '营业收入', total_revenue: '营业总收入' }
export const basisLabels = { cumulative: '累计', single_quarter: '单季', point_in_time: '时点' }
export const scopeLabels = { consolidated: '合并口径', issuer_disclosed: '公司披露口径' }
export const unitLabels = { CNY: '元', CNY_per_share: '元/股', percent: '%', ratio: '倍' }
