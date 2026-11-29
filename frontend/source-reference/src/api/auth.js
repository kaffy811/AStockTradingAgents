import { readJsonResponse } from './response.js'
import { getLocale } from '../utils/i18n.js'

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000/api/v1'

async function authFetch(path, options = {}) {
  let res
  try {
    res = await fetch(`${API_BASE}/auth${path}`, { credentials: 'include', ...options })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    const err = new Error(getLocale() === 'en-US' ? 'Unable to connect to sign-in. Check your connection and try again.' : '无法连接登录服务，请检查网络后重试。')
    err.errorCode = 'AUTH_NETWORK_ERROR'
    throw err
  }
  const data = await readJsonResponse(res)
  if (!res.ok) {
    const detail = data?.detail
    const err = new Error((typeof detail === 'string' ? detail : detail?.message) || data?.message || '登录服务暂不可用，请稍后重试。')
    err.status = res.status
    err.errorCode = detail?.error_code || data?.error_code || null
    if (getLocale() === 'en-US' && /[\u3400-\u9fff]/u.test(err.message)) {
      const messages = {
        ACCOUNT_MIGRATION_REQUIRED: 'Contact the administrator to verify your identity and migrate your existing account.',
        AUTH_RATE_LIMITED: 'Too many sign-in attempts. Please wait and try again.',
        GOOGLE_TOKEN_INVALID: 'Google verification failed. Please try signing in again.',
        ACCOUNT_DISABLED: 'This account is disabled. Contact the administrator.',
        EMAIL_CODE_INVALID: 'The code is incorrect, expired or already used. Check it and try again.',
        EMAIL_USE_GOOGLE: 'Use Google quick sign-in for Gmail and Googlemail addresses.',
        EMAIL_BINDING_REAUTH_REQUIRED: 'Sign in with Google again and verify your email within 10 minutes.',
        EMAIL_BINDING_UNAVAILABLE: 'This account cannot change its sign-in email. Contact the administrator.',
        EMAIL_ACCOUNT_UNAVAILABLE: 'This account cannot use email sign-in. Contact the administrator.',
      }
      err.message = messages[err.errorCode] || 'Sign-in is temporarily unavailable. Please try again.'
    }
    throw err
  }
  return data
}

export function meApi(accessToken) {
  return authFetch('/me', { headers: { Authorization: `Bearer ${accessToken}` } })
}

export function googleConfigApi(options = {}) {
  return authFetch('/google/config', { cache: 'no-store', signal: options.signal })
}

export function googleLoginApi(credential, options = {}) {
  return authFetch('/google', {
    method: 'POST', signal: options.signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ credential }),
  })
}

export function emailLoginConfigApi(signal) {
  return authFetch('/email/config', { cache: 'no-store', signal })
}

export function emailBindingStatusApi(token, signal) {
  return authFetch('/email/binding', { cache: 'no-store', signal, headers: { Authorization: `Bearer ${token}` } })
}

function emailPost(path, body, { signal, token } = {}) {
  return authFetch(path, {
    method: 'POST', cache: 'no-store', signal,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify(body),
  })
}

export function requestEmailCodeApi(email, options = {}) {
  return emailPost(options.token ? '/email/binding/challenge' : '/email/challenge', { email }, options)
}

export function verifyEmailCodeApi(email, challengeId, code, options = {}) {
  return emailPost(options.token ? '/email/binding/verify' : '/email/verify', { email, challenge_id: challengeId, code }, options)
}

export function refreshApi(refreshToken, options = {}) {
  return authFetch('/refresh', {
    method: 'POST', signal: options.signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh_token: refreshToken }),
  })
}
