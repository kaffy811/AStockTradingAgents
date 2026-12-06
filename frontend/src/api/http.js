import { readJsonResponse } from './response.js'
import { useAuthStore } from '../stores/auth.js'

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000/api/v1'

/**
 * Base fetch wrapper.
 * - Automatically injects Authorization: Bearer <token> header.
 * - On 401: calls authStore.logout() and throws with a user-facing message.
 * - On non-2xx: throws Error with data.detail or HTTP status.
 */
export async function baseFetch(path, options = {}) {
  const authStore = useAuthStore()

  const headers = {
    'Content-Type': 'application/json',
    ...options.headers,
  }

  if (authStore.token) {
    headers['Authorization'] = `Bearer ${authStore.token}`
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  })

  if (res.status === 401) {
    // Phase 6N-8A: session expired — mark it so LoginCard can explain why.
    authStore.logout({ expired: true })
    const err = new Error('登录已过期，请重新登录')
    err.status = 401
    err.errorCode = 'AUTH_REQUIRED'
    throw err
  }

  if (res.status === 503) {
    const data = await readJsonResponse(res)
    const err = new Error(
      data?.detail?.message || data?.message ||
      (typeof data?.detail === 'string' && data.detail) || '连接暂时不稳定，请重试'
    )
    err.status = 503
    err.errorCode = data?.detail?.error_code || data?.error_code || 'SERVICE_UNAVAILABLE'
    err.retryAfter = res.headers.get('Retry-After')
    err.retryable = data?.detail?.retryable ?? data?.retryable ?? true
    throw err
  }

  if (res.status === 204) {
    return null
  }

  const data = await readJsonResponse(res)

  if (!res.ok) {
    const err = new Error(
      (typeof data.detail === 'string' && data.detail) || data.message || `HTTP ${res.status}`
    )
    err.status = res.status
    // Phase 6N-8A: propagate stable backend error_code (AUTH_REQUIRED /
    // DATA_SOURCE_EMPTY / DATA_SOURCE_UNAVAILABLE / ...) for classification.
    err.errorCode = data.error_code || null
    throw err
  }

  return data
}
