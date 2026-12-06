// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import FullReportAnalysisView from '../views/FullReportAnalysisView.vue'
import { fullAnalysisEvidenceUrl, analysisProgress, analysisStateLabel,
  analysisCatalog, readFullAnalysis, startFullAnalysis, cancelFullAnalysis, askAnalysisFollowup } from '../api/fullAnalysis.js'

const route = { query: {} }
const replace = vi.fn(async ({ query }) => { route.query = query })
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => ({ replace }) }))
vi.mock('../api/fullAnalysis.js', async importOriginal => ({ ...await importOriginal(),
  analysisCatalog: vi.fn(), readFullAnalysis: vi.fn(), startFullAnalysis: vi.fn(),
  cancelFullAnalysis: vi.fn(), retryFullAnalysis: vi.fn(),
  askAnalysisFollowup: vi.fn(),
}))

let app, root
const flush = async () => { await new Promise(r => setTimeout(r, 0)); await nextTick() }
const identity = { ts_code: '300750.SZ', report_id: 92000, title: '年报原件' }
const baseRun = { run_id: 'a4ce19d1-ff30-43dc-8b74-6765dd583ff1', build_id: 'b'.repeat(64),
  identity, status: 'running', stage: 'unit', total_pages: 231, total_units: 12, processed_units: 3,
  readiness: { blockers: ['FORMAL_TEMPLATE_NOT_ACTIVATED'] }, result: null }
async function mount() {
  root = document.createElement('div'); document.body.append(root)
  app = createApp(FullReportAnalysisView)
  app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(root); await flush()
}
beforeEach(() => {
  vi.clearAllMocks(); sessionStorage.clear(); route.query = {}
  analysisCatalog.mockResolvedValue({ items: [{ build_id: baseRun.build_id, identity, physical_pages: 231 }] })
  readFullAnalysis.mockResolvedValue({ ...baseRun }); startFullAnalysis.mockResolvedValue({ ...baseRun })
})
afterEach(() => { app?.unmount(); root?.remove(); app = null })

describe('full report internal analysis', () => {
  it('shows old snapshots as unassessed with summary before chapters and all candidate rows retained', async () => {
    route.query = { run: baseRun.run_id }
    const calc = id => ({ calculation_id: id, formula_id: 'parent_profit_margin', value_decimal: '20', unit: 'percent',
      ts_code: identity.ts_code, period_start: '2025-01-01', period_end: '2025-12-31', operands: [{
        fact_id: id, metric: 'parent_net_profit', value: '100', unit: 'CNY', scope: 'consolidated', basis: 'cumulative',
        evidence: [{ evidence_id: id, row_index: id === 'one' ? 3 : 7, column_index: 1, raw_value: '100', raw_unit: '元',
          page_start: 2, pdf_sha256: 'a'.repeat(64) }],
      }] })
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'draft_ready', result: {
      coverage: { processed_pages: 231, page_ledger: [] }, synthesis: { groups: {} },
      chapters: [{ module: 'M02', claims: [], gaps: [] }], binding: {}, calculations: [calc('one'), calc('two')],
    } })
    await mount()
    expect(root.textContent).toContain('旧快照未按本版内容契约验收')
    expect(root.textContent).toContain('全部 2 个来源候选')
    expect(root.textContent).toContain('事实 ID one'); expect(root.textContent).toContain('事实 ID two')
    const summary = root.querySelector('[aria-label="经营与盈利摘要"]')
    expect(summary.compareDocumentPosition(root.querySelector('#chapter-M02')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(root.querySelector('nav[aria-label="分析目录"]')).not.toBeNull()
    expect(startFullAnalysis).not.toHaveBeenCalled()
  })
  it('renders structured table context as text and preserves hash-bound original links', async () => {
    route.query = { run: baseRun.run_id }
    const claim = { claim_id: 't', kind: 'judgment', text: '经营变化', reasoning: '证据联系', limitations: '尚需复核', evidence: [{
      page: 192, quote: '原始表行', pdf_sha256: 'b'.repeat(64), fact_binding: {
        row_label: '归母净利润', column_label: '2023年度', column_index: 1, raw_value: '100', raw_unit: '万元',
        period_start: '2023-01-01', period_end: '2023-12-31', header: { column_path: ['2023年度', '2022年度'] },
        raw_row: '<img src=x onerror=alert(1)> 100 90', row_index: 7, printed_page: 190,
      },
    }] }
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'partial', result: {
      content_contract_version: 'full-analysis-content-v3-quarter-scope', content_readiness: 'partial', content_gaps: [{ topic_id: 'M02.profit', label: '利润变化' }],
      coverage: { processed_pages: 231, page_ledger: [] }, synthesis: { groups: { operations: claim } }, chapters: [], binding: {},
    } })
    await mount()
    expect(root.textContent).toContain('内容局部可用'); expect(root.textContent).toContain('列：2023年度')
    expect(root.textContent).toContain('印刷页 190'); expect(root.textContent).toContain('100 万元')
    expect(root.querySelector('img')).toBeNull()
    expect([...root.querySelectorAll('a')].some(a => a.href.includes(`/pdf/${'b'.repeat(64)}.pdf#page=192`))).toBeTruthy()
  })
  it.each([
    ['ANALYSIS_PROVIDER_PAYMENT_REQUIRED', '模型接口返回 402', false],
    ['ANALYSIS_PROVIDER_RATE_LIMITED', '模型接口暂时限流', true],
    ['ANALYSIS_PROVIDER_UNAVAILABLE', '模型接口暂时不可用', false],
    ['ANALYSIS_QUOTA_EXCEEDED', '本轮已到预算上限', true],
  ])('separates provider errors and local quota: %s', async (code, label, retryable) => {
    route.query = { run: baseRun.run_id }
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'failed', error_code: code, retryable })
    await mount()
    expect(root.textContent).toContain(label)
    expect(root.textContent).not.toContain('余额耗尽')
    expect([...root.querySelectorAll('button')].some(b => b.textContent === '恢复已登记的失败轮次')).toBe(retryable)
    expect(startFullAnalysis).not.toHaveBeenCalled()
  })
  it('evidence URL binds original hash and page, rejects arbitrary paths', () => {
    const a = fullAnalysisEvidenceUrl(identity, 'a'.repeat(64), 2)
    const b = fullAnalysisEvidenceUrl(identity, 'b'.repeat(64), 2)
    expect(a).not.toBe(b); expect(a).toContain('/pdf/' + 'a'.repeat(64) + '.pdf#page=2')
    expect(fullAnalysisEvidenceUrl({ ...identity, ts_code: 'javascript:alert(1)' }, 'a'.repeat(64), 2)).toBe('')
  })
  it('work package progress is not completion', () => {
    expect(analysisProgress({ total_units: 12, processed_units: 12 })).toBe(100)
    expect(analysisStateLabel('running')).toBe('正在分析')
    expect(analysisStateLabel('draft_ready')).not.toContain('完成')
  })
  it('loading the page does not automatically start a model run', async () => {
    await mount(); expect(startFullAnalysis).not.toHaveBeenCalled()
    expect(root.textContent).toContain('未经人工复核')
  })
  it('refresh restores same run without a new POST', async () => {
    route.query = { run: baseRun.run_id }; await mount()
    expect(readFullAnalysis).toHaveBeenCalledWith(baseRun.run_id)
    expect(startFullAnalysis).not.toHaveBeenCalled()
    expect(root.textContent).toContain('3 / 12')
  })
  it('recover button from a direct result link never allocates a new turn key', async () => {
    route.query = { run: baseRun.run_id }
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'draft_ready' })
    await mount()
    const button = [...root.querySelectorAll('button')].find(b => b.textContent === '恢复本轮结果')
    button.click(); await flush()
    expect(startFullAnalysis).not.toHaveBeenCalled()
    expect(readFullAnalysis.mock.calls.length).toBe(2)
  })
  it('changing the report clears the prior report and never starts generation', async () => {
    route.query = { run: baseRun.run_id }
    analysisCatalog.mockResolvedValue({ items: [
      { build_id: baseRun.build_id, identity, physical_pages: 231 },
      { build_id: 'c'.repeat(64), identity: { ...identity, report_id: 92001 }, physical_pages: 11 },
    ] })
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'draft_ready' }); await mount()
    const select = root.querySelector('select'); select.value = 'c'.repeat(64)
    select.dispatchEvent(new Event('change', { bubbles: true })); await flush()
    expect(root.querySelector('progress')).toBeNull()
    expect(route.query.run).toBeUndefined(); expect(route.query.report).toBe(92001)
    expect(startFullAnalysis).not.toHaveBeenCalled()
  })
  it('cancellation displays committed server status after refresh', async () => {
    route.query = { run: baseRun.run_id }; await mount()
    cancelFullAnalysis.mockResolvedValue({ ...baseRun, status: 'cancelled' })
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'cancelled', stage: 'cancelled' })
    const cancel = [...root.querySelectorAll('button')].find(b => b.textContent === '取消任务')
    cancel.click(); await flush()
    expect(cancelFullAnalysis).toHaveBeenCalledWith(baseRun.run_id)
    expect(root.textContent).toContain('已取消'); expect(root.textContent).not.toContain('全文分析完成')
  })
  it('ordinary account rejection offers no start button', async () => {
    analysisCatalog.mockRejectedValue({ status: 403 }); await mount()
    expect(root.textContent).toContain('内部开发账号')
    expect(startFullAnalysis).not.toHaveBeenCalled()
  })
  it('generated HTML remains literal text and cannot execute', async () => {
    route.query = { run: baseRun.run_id }
    const claim = { claim_id: 'c', kind: 'judgment', text: '<img src=x onerror=alert(1)>', reasoning: '依据', limitations: '内部草稿', evidence: [] }
    readFullAnalysis.mockResolvedValue({ ...baseRun, status: 'partial', result_sha256: 's', result: {
      coverage: { processed_pages: 231, page_ledger: [] }, synthesis: { groups: { operations: claim } }, chapters: [], binding: { pdf_sha256: 'a'.repeat(64) },
    } })
    await mount(); expect(root.querySelector('img')).toBeNull(); expect(root.textContent).toContain('<img src=x')
  })
  it('regenerating the report isolates followup state and allocates a new question key', async () => {
    route.query = { run: baseRun.run_id }
    const parent = { ...baseRun, status: 'partial', result: {
      coverage: { processed_pages: 231, page_ledger: [] }, synthesis: { groups: {} }, chapters: [], binding: {},
    } }
    const child = { run_id: 'child', status: 'partial', result: { claims: [] } }
    let current = parent
    readFullAnalysis.mockImplementation(async id => id === 'child' ? child : current)
    askAnalysisFollowup.mockResolvedValue(child)
    await mount()
    const ask = async () => {
      const textarea = root.querySelector('textarea'); textarea.value = '解释经营现金流'
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
      root.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await flush()
    }
    await ask(); const first = askAnalysisFollowup.mock.calls[0]
    current = { ...parent, run_id: 'new-parent' }; startFullAnalysis.mockResolvedValue(current)
    ;[...root.querySelectorAll('button')].find(b => b.textContent === '重新生成一轮').click(); await flush()
    expect(root.querySelector('textarea').value).toBe('')
    await ask(); const second = askAnalysisFollowup.mock.calls[1]
    expect(second[0]).toBe('new-parent'); expect(second[2]).not.toBe(first[2])
  })
})
