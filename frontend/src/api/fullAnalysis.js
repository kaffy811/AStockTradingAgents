import { baseFetch } from './http.js'

const ROOT = '/internal/full-analyses'
export const analysisCatalog = () => baseFetch(`${ROOT}/catalog`)
export const fullAnalysisBetaCatalog = () => baseFetch('/full-analysis-beta')
export const readFullAnalysisBeta = id => baseFetch(`/full-analysis-beta/${encodeURIComponent(id)}`)
const USER_ROOT = '/full-reports'
export const userReportCatalog = (options = {}) => baseFetch(USER_ROOT, options)
export const startUserReport = (buildId, key) => baseFetch(`${USER_ROOT}/jobs`, {
  method: 'POST', body: JSON.stringify({ build_id: buildId, request_key: key }),
})
export const readUserReport = (id, options = {}) => baseFetch(`${USER_ROOT}/jobs/${encodeURIComponent(id)}`, options)
export const cancelUserReport = id => baseFetch(`${USER_ROOT}/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' })
export const retryUserReport = (id, generation, key) => baseFetch(`${USER_ROOT}/jobs/${encodeURIComponent(id)}/retry`, {
  method: 'POST', body: JSON.stringify({ request_key: key, expected_generation: generation }),
})
export const askUserReport = (id, question, key, { publication = false, previousJobId = null } = {}) => baseFetch(
  `${USER_ROOT}/${publication ? 'publications' : 'jobs'}/${encodeURIComponent(id)}/questions`, {
    method: 'POST', body: JSON.stringify({ question, request_key: key, previous_job_id: previousJobId }),
  })
export const startFullAnalysis = (buildId, requestKey) => baseFetch(ROOT, {
  method: 'POST', body: JSON.stringify({ build_id: buildId, request_key: requestKey }),
})
export const readFullAnalysis = (id, after = 0) => baseFetch(`${ROOT}/${encodeURIComponent(id)}?after=${after}`)
export const cancelFullAnalysis = id => baseFetch(`${ROOT}/${encodeURIComponent(id)}/cancel`, { method: 'POST' })
export const retryFullAnalysis = id => baseFetch(`${ROOT}/${encodeURIComponent(id)}/retry`, { method: 'POST' })
export const askAnalysisFollowup = (id, question, requestKey) => baseFetch(`${ROOT}/${encodeURIComponent(id)}/followups`, {
  method: 'POST', body: JSON.stringify({ question, request_key: requestKey }),
})

export function fullAnalysisEvidenceUrl(identity, hash, page) {
  if (!/^\d{6}\.(SH|SZ|BJ)$/.test(identity?.ts_code || '') || !/^[a-f0-9]{64}$/.test(hash || '') ||
      !Number.isSafeInteger(identity?.report_id) || identity.report_id < 1 || !Number.isSafeInteger(page) || page < 1) return ''
  const base = (import.meta.env.VITE_API_BASE || 'http://localhost:8000/api/v1').replace(/\/$/, '')
  return `${base}/stocks/CN/${identity.ts_code}/reports/${identity.report_id}/pdf/${hash}.pdf#page=${page}`
}

export function analysisProgress(run) {
  const total = Number(run?.total_units) || 0
  const processed = Number(run?.processed_units) || 0
  return total ? Math.min(100, Math.floor(processed / total * 100)) : 0
}

export const analysisStateLabel = status => ({ queued: '等待处理', running: '正在分析', failed: '处理失败',
  cancelled: '已取消', partial: '部分分析草稿', draft_ready: '内部草稿已生成' }[status] || '尚未开始')
