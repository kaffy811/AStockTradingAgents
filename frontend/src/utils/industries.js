// Repeated source records represent the same industry, not extra categories.
export function uniqueIndustries(rows = []) {
  const selected = new Map()
  for (const row of rows) {
    const code = String(row.industry_code || '').trim()
    if (!code) continue
    const key = `${row.market || 'CN'}:${code}`
    const current = selected.get(key)
    if (!current || row.source === 'sw_2021_swsresearch') selected.set(key, { ...row, industry_code: code })
  }
  return [...selected.values()]
}
