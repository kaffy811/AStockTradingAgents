// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import MyFullReportsView from '../views/MyFullReportsView.vue'
import * as api from '../api/fullAnalysis.js'
import { loadReportIntent, saveReportIntent, userJobStateLabel } from '../utils/reportUserIntent.js'
const navigation = vi.hoisted(() => ({ query: {}, replace: vi.fn().mockResolvedValue() }))
vi.mock('vue-router', () => ({ useRoute: () => navigation, useRouter: () => navigation }))
vi.mock('../api/fullAnalysis.js', async original => ({ ...await original(),
  userReportCatalog: vi.fn(), startUserReport: vi.fn(), readUserReport: vi.fn(),
  cancelUserReport: vi.fn(), retryUserReport: vi.fn(), askUserReport: vi.fn(), readFullAnalysisBeta: vi.fn(),
}))
const OWNER = 'c'.repeat(64), BUILD = 'a'.repeat(64), PDF = 'b'.repeat(64)
const ID = '11111111-1111-4111-8111-111111111111', KEY = '22222222-2222-4222-8222-222222222222'
const identity = { ts_code: '000333.SZ', title: '测试三季报', report_id: 901, period_end: '2025-09-30' }
const job = (changes = {}) => ({ job_id: ID, request_key: KEY, kind: 'generation', status: 'queued', generation: 0,
  total_units: 3, processed_units: 0, identity, pdf_sha256: PDF, ...changes })
const catalog = changes => ({ enabled: true, owner_scope: OWNER,
  items: [{ build_id: BUILD, identity, generation_allowed: true }], jobs: [], ...changes })
const flush = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await nextTick() }
let app, root
const button = text => [...root.querySelectorAll('button')].find(b => b.textContent.includes(text))
async function mount() {
  root = document.createElement('div'); document.body.append(root)
  app = createApp(MyFullReportsView); app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(root); await flush()
}
async function choose() {
  const select = root.querySelector('select'); select.value = BUILD
  select.dispatchEvent(new Event('change', { bubbles: true })); await nextTick()
}
beforeEach(() => {
  vi.clearAllMocks(); sessionStorage.clear(); navigation.query = {}
  api.userReportCatalog.mockResolvedValue(catalog()); api.readUserReport.mockResolvedValue(job())
  api.startUserReport.mockResolvedValue(job())
})
afterEach(() => { app?.unmount(); root?.remove(); app = null })
describe('ordinary user private full reports', () => {
  it('open entrance truthfully shows paused generation without submitting a task', async () => {
    api.userReportCatalog.mockResolvedValue(catalog({ generation_paused: true, pause_code: 'ANALYSIS_PHASE_BUDGET_INSUFFICIENT',
      items: [{ build_id: BUILD, identity, generation_allowed: false }] }))
    await mount()
    expect(root.textContent).toContain('当前额度不足，生成暂时暂停')
    expect(root.querySelector('select')).not.toBeNull()
    expect(button('申请新的分析').disabled).toBe(true)
    expect(api.startUserReport).not.toHaveBeenCalled()
    expect(api.askUserReport).not.toHaveBeenCalled()
  })
  it('default closed reads only and never starts a model task', async () => {
    api.userReportCatalog.mockResolvedValue(catalog({ enabled: false, items: [] })); await mount()
    expect(root.textContent).toContain('本入口尚未开放')
    expect(api.startUserReport).not.toHaveBeenCalled(); expect(api.askUserReport).not.toHaveBeenCalled()
    expect(root.querySelector('select')).toBeNull()
  })
  it('lost response keeps original key; recovery never allocates a second round', async () => {
    api.startUserReport.mockRejectedValueOnce(new Error('lost')).mockResolvedValueOnce(job())
    await mount(); await choose(); button('申请新的分析').click(); await flush()
    const key = api.startUserReport.mock.calls[0][1]
    expect(loadReportIntent(sessionStorage, OWNER).requestKey).toBe(key)
    expect(api.startUserReport).toHaveBeenCalledTimes(1)
    expect(root.textContent).toContain('页面不会自动重新申请')
    button('恢复原请求').click(); await flush()
    expect(api.startUserReport.mock.calls[1]).toEqual([BUILD, key])
    expect(loadReportIntent(sessionStorage, OWNER)).toBeNull()
    expect(api.startUserReport).toHaveBeenCalledTimes(2)
    expect(navigation.replace).toHaveBeenCalledWith({ name: 'MyFullReports', query: { job: ID } })
  })
  it('reload recovers committed original by GET only', async () => {
    saveReportIntent(sessionStorage, OWNER, { kind: 'generation', target: BUILD, requestKey: KEY })
    api.userReportCatalog.mockResolvedValue(catalog({ jobs: [job()] })); await mount()
    expect(api.readUserReport).toHaveBeenCalledWith(ID); expect(api.startUserReport).not.toHaveBeenCalled()
    expect(root.textContent).not.toContain('有一条请求尚未确认')
  })
  it('another account pending request cannot be recovered', async () => {
    saveReportIntent(sessionStorage, 'd'.repeat(64), { kind: 'generation', target: BUILD, requestKey: KEY }); await mount()
    expect(root.textContent).not.toContain('恢复原请求'); expect(api.startUserReport).not.toHaveBeenCalled()
  })
  it('cancel uses actual server state and refresh keeps cancelled', async () => {
    navigation.query = { job: ID }; api.cancelUserReport.mockResolvedValue(job({ status: 'cancelled', generation: 1 }))
    await mount(); button('取消任务').click(); await flush()
    expect(root.textContent).toContain('已取消'); expect(root.textContent).not.toContain('全文分析完成')
    api.readUserReport.mockResolvedValue(job({ status: 'cancelled', generation: 1 }))
    button('刷新状态').click(); await flush()
    expect(root.textContent).toContain('已取消'); expect(api.startUserReport).not.toHaveBeenCalled()
  })
  it('draft escapes text and links only its bound hash', async () => {
    navigation.query = { job: ID }
    api.readUserReport.mockResolvedValue(job({ status: 'draft_ready', result: {
      chapters: [{ module: 'M04', claims: [{ claim_id: 'one', text: '<img src=x onerror=alert(1)>', kind: 'judgment',
        evidence: [{ quote: '原文', page: 2, pdf_sha256: PDF }, { quote: '其他版本', page: 3, pdf_sha256: 'e'.repeat(64) }] }] }], synthesis: { groups: {} },
    } })); await mount()
    expect(root.querySelector('img')).toBeNull(); expect(root.textContent).toContain('草稿已生成，待独立验收')
    expect(root.querySelectorAll('figure a')).toHaveLength(1)
    expect(root.querySelector('figure a').href).toContain(`${PDF}.pdf#page=2`)
    expect(root.textContent).not.toContain('全文分析完成')
  })
  it('followup carries original report and prior conversation job', async () => {
    navigation.query = { job: ID }; const source = '33333333-3333-4333-8333-333333333333'
    api.readUserReport.mockResolvedValue(job({ kind: 'followup', source_job_id: source, status: 'draft_ready', result: { claims: [] } }))
    api.askUserReport.mockResolvedValue(job({ kind: 'followup', source_job_id: source })); await mount()
    const input = root.querySelector('textarea'); input.value = '解释本报告的现金流限制'
    input.dispatchEvent(new Event('input', { bubbles: true })); await nextTick(); button('提交问题').click(); await flush()
    expect(api.askUserReport).toHaveBeenCalledWith(source, '解释本报告的现金流限制', expect.any(String), { publication: false, previousJobId: ID })
    expect(api.startUserReport).not.toHaveBeenCalled()
  })
  it('unavailable original withholds followup input', async () => {
    navigation.query = { job: ID }; api.readUserReport.mockResolvedValue(job({ status: 'draft_ready', source_status: 'unavailable', result: null }))
    await mount(); expect(root.textContent).toContain('原件或报告暂不可读取'); expect(root.querySelector('textarea')).toBeNull()
  })
  it('storage failure stops submission', async () => {
    await mount(); await choose()
    const failure = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    button('申请新的分析').click(); await flush()
    expect(api.startUserReport).not.toHaveBeenCalled(); expect(root.textContent).toContain('尚未提交'); failure.mockRestore()
  })
})
describe('intent validation', () => {
  it('malformed stored values cannot become a submission', () => {
    saveReportIntent(sessionStorage, OWNER, { kind: 'question', target: ID, requestKey: KEY, question: '问本报告', publication: 'true' })
    expect(loadReportIntent(sessionStorage, OWNER)).toBeNull()
    saveReportIntent(sessionStorage, OWNER, { kind: 'retry', target: ID, requestKey: KEY, generation: -1 })
    expect(loadReportIntent(sessionStorage, OWNER)).toBeNull()
  })
  it('partial and draft never say analysis completed', () => {
    for (const state of ['partial', 'draft_ready', 'unknown']) expect(userJobStateLabel(state)).not.toContain('分析完成')
  })
})
