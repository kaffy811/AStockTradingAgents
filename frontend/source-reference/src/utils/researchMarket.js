/** Keep legacy non-A-share selections out of the A-share research workflow. */
export const isAshareMarket = market => String(market ?? 'CN').toUpperCase() === 'CN'
export const onlyAshares = items => (Array.isArray(items) ? items : [])
  .filter(item => item && isAshareMarket(item.market))

export function researchSelection(market, symbol = '') {
  return { market: 'CN', symbol: isAshareMarket(market) ? String(symbol ?? '').trim() : '' }
}
