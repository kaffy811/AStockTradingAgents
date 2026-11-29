// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import FullReportBetaView from '../views/FullReportBetaView.vue'
import { betaReady, assuranceStatusLabel, BETA_POLICY_VERSION } from '../utils/fullReportAssurance.js'
import { fullAnalysisBetaCatalog, readFullAnalysisBeta } from '../api/fullAnalysis.js'

vi.mock('../api/fullAnalysis.js', async original => ({ ...await original(),
  fullAnalysisBetaCatalog: vi.fn(), readFullAnalysisBeta: vi.fn(),
}))
const assurance = () => ({ evaluation_policy_version: BETA_POLICY_VERSION, assurance_mode: 'automated_only',
  human_review_status: 'not_performed', beta_release_eligible: true, analysis_completion_status: 'complete',
  automated_data_status: 'passed', automated_content_status: 'passed', independent_ai_status: 'passed', runtime_verification_status: 'passed' })
const identity = { ts_code: '300750.SZ', report_id: 101, title: '固定年报', period_end: '2023-12-31' }
const item = () => ({ publication_id: 'publication', identity, assurance: assurance() })
let app, root
const flush = async () => { await new Promise(r => setTimeout(r, 0)); await nextTick() }
async function mount() {
  root = document.createElement('div'); document.body.append(root)
  app = createApp(FullReportBetaView); app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(root); await flush()
}
beforeEach(() => { vi.clearAllMocks(); fullAnalysisBetaCatalog.mockResolvedValue({ enabled: false, items: [] }) })
afterEach(() => { app?.unmount(); root?.remove(); app = null })

describe('AI-only research Beta', () => {
  it('unknown versions or incomplete statuses cannot appear complete', () => {
    expect(betaReady(assurance())).toBe(true)
    for (const change of [{ evaluation_policy_version: 'old' }, { beta_release_eligible: false },
      { human_review_status: 'approved' }, { automated_data_status: 'partial' },
      { independent_ai_status: 'not_verified' }, { runtime_verification_status: 'failed' }]) {
      expect(betaReady({ ...assurance(), ...change })).toBe(false)
    }
    expect(betaReady(null)).toBe(false); expect(assuranceStatusLabel('unexpected')).toBe('尚未验收')
  })
  it('default off is empty without a generation or polling action', async () => {
    await mount()
    expect(root.textContent).toContain('全文分析尚未开放')
    expect(root.textContent).toContain('未经人工复核')
    expect(root.textContent).toContain('没有完成全部验收的报告')
    expect(readFullAnalysisBeta).not.toHaveBeenCalled()
    expect(root.querySelector('button')).toBeNull()
  })
  it('only displays eligible reports and renders text with hash-bound originals', async () => {
    fullAnalysisBetaCatalog.mockResolvedValue({ enabled: true, items: [item(), { ...item(), identity: { title: '未验收' }, assurance: {} }] })
    const claim = { claim_id: 'one', kind: 'judgment', text: '<img src=x onerror=alert(1)>', reasoning: '原件依据', limitations: '仍有不确定性',
      evidence: [{ page: 2, pdf_sha256: 'a'.repeat(64), quote: '<script>untrusted</script>' },
        { page: 3, pdf_sha256: 'b'.repeat(64), quote: '另一版本应无链接' }] }
    readFullAnalysisBeta.mockResolvedValue({ ...item(), pdf_sha256: 'a'.repeat(64), result: { synthesis: { groups: { operations: claim } }, chapters: [] } })
    await mount()
    expect(root.textContent).not.toContain('未验收')
    root.querySelector('button').click(); await flush()
    expect(root.textContent).toContain('自动分析完成 · 未经人工复核')
    expect(root.querySelector('img')).toBeNull(); expect(root.querySelector('script')).toBeNull()
    const links = [...root.querySelectorAll('figure a')]
    expect(links).toHaveLength(1)
    expect(links[0].href).toContain(`${'a'.repeat(64)}.pdf#page=2`)
    expect(root.textContent).not.toContain('开始内部分析')
  })
  it('withdrawn or changed publication never leaves a stale answer visible', async () => {
    fullAnalysisBetaCatalog.mockResolvedValue({ enabled: true, items: [item()] })
    readFullAnalysisBeta.mockRejectedValue(new Error('withdrawn'))
    await mount(); root.querySelector('button').click(); await flush()
    expect(root.textContent).toContain('这份报告暂不可读取')
    expect(root.textContent).not.toContain('自动分析完成')
  })
})
