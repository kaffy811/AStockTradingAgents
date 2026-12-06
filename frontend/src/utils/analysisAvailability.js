// Availability is advisory UI state; the server independently gates every POST.
export async function readAnalysisAvailability({ signal } = {}) {
  const controller = new AbortController()
  const abort = () => controller.abort()
  if (signal?.aborted) abort()
  signal?.addEventListener('abort', abort, { once: true })
  const timeout = setTimeout(abort, 5000)
  try {
    const response = await fetch('/api/v1/research/capabilities', {
      cache: 'no-store', headers: { Accept: 'application/json' }, signal: controller.signal,
    })
    if (!response.ok) return null
    const value = await response.json()
    const enabled = value?.analysis_generation?.enabled
    return typeof enabled === 'boolean' ? enabled : null
  } catch {
    return null
  } finally {
    clearTimeout(timeout)
    signal?.removeEventListener('abort', abort)
  }
}
