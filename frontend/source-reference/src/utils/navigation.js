/**
 * Shared navigation helpers.
 * Pass the vue-router `router` instance from `useRouter()`.
 */

export function goAnalyze(router, market, symbol) {
  router.push({ path: '/research', query: { market, symbol } })
}

export function safeReturnPath(router, path) {
  if (typeof path !== 'string' || !/^\/(?!\/)/.test(path) || /[\\\u0000-\u001f]/.test(path)) return '/'
  const resolved = router.resolve(path)
  return resolved.matched.length && !resolved.meta.public ? resolved.fullPath : '/'
}

export function goStockDetail(router, market, symbol) {
  router.push(`/stocks/${market}/${symbol}`)
}

export function goHistory(router, market, symbol) {
  router.push({ path: '/history', query: { market, symbol } })
}

export function goReportDetail(router, reportId) {
  router.push(`/history/${reportId}`)
}
