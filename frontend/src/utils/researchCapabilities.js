// A new client release and explicit server approval are both required to reopen.
export const REPORT_QA_UI_ENABLED = false
export const FULL_REPORT_UI_ENABLED = false
export async function readResearchCapabilities() {
  try {
    const response = await fetch('/api/v1/research/capabilities', { cache: 'no-store', headers: { Accept: 'application/json' } })
    if (!response.ok) return { report_qa_enabled: false, full_report_analysis_enabled: false }
    const value = await response.json()
    return { report_qa_enabled: REPORT_QA_UI_ENABLED && value.report_qa_enabled === true,
      full_report_analysis_enabled: FULL_REPORT_UI_ENABLED && value.full_report_analysis_enabled === true }
  } catch {
    return { report_qa_enabled: false, full_report_analysis_enabled: false }
  }
}
