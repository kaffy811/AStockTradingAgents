import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { useRoute } from 'vue-router'
import { describe, it, expect, vi, afterEach } from 'vitest'
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ params: { market: 'CN', symbol: '600186' }, query: {} })
  return { useRoute: () => route, useRouter: () => ({ back: vi.fn() }) }
})
// Compatibility-only positive test; production remains closed and quarantine tests assert that default.
vi.mock('../utils/researchCapabilities.js', async (importOriginal) => ({
  ...await importOriginal(), REPORT_QA_UI_ENABLED: true,
}))
vi.mock('../api/companyV2.js', () => ({
  getCompanyV2Profile: vi.fn(), getCompanyV2History: vi.fn(), getCompanyV2Eod: vi.fn(),
  getCompanyV2FullDebug: vi.fn(), refreshCompanyV2Debug: vi.fn(),
}))
vi.mock('../components/company-v2/CompanyV2Section.vue', () => ({ default: {
  props: ['title'], template: '<section class="history-test-module">{{title}}</section>',
} }))
import * as api from '../api/companyV2.js'
import CompanyPage from '../views/CompanyV2View.vue'
let app
async function flush() { for (let i = 0; i < 6; i++) await Promise.resolve(); await nextTick() }
afterEach(() => {
  app?.unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  useRoute().params.symbol = '600186'
  localStorage.clear()
  window.__COMPANY_V2_PAGE_CACHE__?.clear()
})
function mount(props = {}) {
  const el = document.createElement('div')
  app = createApp(CompanyPage, props)
  app.use(createPinia())
  app.mount(el)
  return el
}

describe('company page progressive loading', () => {
  it('ends skeletons and keeps profile when history never responds', async () => {
    vi.useFakeTimers()
    api.getCompanyV2Profile.mockResolvedValue({ company_name: '测试公司' })
    let finishHistory
    api.getCompanyV2History.mockImplementation(() => new Promise(resolve => { finishHistory = resolve }))
    api.getCompanyV2Eod.mockResolvedValue({})
    const el = mount()
    await flush()
    expect(el.textContent).toContain('测试公司')
    await vi.advanceTimersByTimeAsync(30001)
    expect(el.textContent).toContain('部分数据加载超时')
    expect(el.textContent).not.toContain('正在刷新数据')
    expect(el.querySelector('[data-testid="financial-module-skeletons"]')).toBeNull()
    finishHistory({ modules: { profitability: { data_success: true } } })
    await flush()
    expect(el.querySelector('.history-test-module:not(#company-v2-report-documents)')).toBeNull()
  })
  it('renders successful history modules without requiring the debug endpoint', async () => {
    api.getCompanyV2Profile.mockResolvedValue({ company_name: '测试公司' })
    api.getCompanyV2History.mockResolvedValue({ ok: true, modules: {
      profitability: { data_success: true, latest: { roe: 12 }, history: [{ period: '2025-12-31', roe: 12 }] },
    } })
    api.getCompanyV2Eod.mockResolvedValue({})
    const el = mount()
    await flush()
    expect(el.querySelector('.history-test-module:not(#company-v2-report-documents)')?.textContent).toBe('盈利能力')
    expect(el.querySelector('#company-v2-report-documents')?.textContent).toBe('报告文件')
    expect(el.textContent).not.toContain('加载超时')
  })

  it('pins the selected report and links verified answers to the original page', async () => {
    api.getCompanyV2Profile.mockResolvedValue({ company_name: '测试公司' })
    api.getCompanyV2History.mockImplementation(() => new Promise(() => {}))
    api.getCompanyV2Eod.mockResolvedValue({})
    localStorage.setItem('ta_token', 'test-token')
    localStorage.setItem('rcp_session_CN_600186_21', 'existing-report-session')
    const filings = [
      { report_id: 22, title: '2025年第三季度报告', period_end: '2025-09-30' },
      { report_id: 21, title: '2025年半年度报告', period_end: '2025-06-30' },
    ]
    const pdf = 'https://static.cninfo.com.cn/report.pdf'
    const digest = 'a'.repeat(64)
    const evidence = reportId => ({ pdf_url: pdf, pdf_sha256: digest, report_id: reportId, page_start: 2 })
    const archiveUrl = reportId => `/api/v1/stocks/CN/600186/reports/${reportId}/pdf/${digest}.pdf#page=2`
    let originalStatus = 'ready'
    const fetchReport = vi.fn().mockImplementation(async (url, options) => {
      const body = options.body && JSON.parse(options.body)
      if (body?.question.includes('贵州茅台')) return {
        ok: false,
        status: 422,
        json: async () => ({ answer: '请确认要查询的公司。', error_code: 'REPORT_SECURITY_CONFLICT' }),
      }
      if (body?.question === '本公司三季报 EPS') {
        originalStatus = 'missing_original'
        return { ok: true, json: async () => ({ answer: '原件缺失。', error_code: 'NO_VERIFIED_REPORT_FACTS' }) }
      }
      return {
        ok: true,
        json: async () => {
          if (url.endsWith('include_reports=true')) return { status: 'ready', ...filings[0], reports: filings }
          if (url.endsWith('report_id=21')) return { status: 'ready', ...filings[1] }
          if (url.endsWith('report_id=22')) return { status: originalStatus, ...filings[0] }
          if (body.question.includes('现金流')) return {
            answer: '该栏未披露此口径。', source_chunks: [{ chunk_id: 'blank', cell_status: 'not_disclosed', ...evidence(22) }],
          }
          return { answer: '已核验的财报事实', source_chunks: [], report_facts: [{
            fact_id: 'eps', metric: 'eps', value: '0.269', unit: 'CNY_per_share', basis: 'cumulative',
            scope: 'issuer_disclosed', period_end: '2025-06-30', evidence: [evidence(21)],
          }] }
        },
      }
    })
    vi.stubGlobal('fetch', fetchReport)
    const el = mount({ embedded: true })
    const chat = el.querySelector('.company-v2-page .cv2-report-chat')
    expect(chat?.querySelector('h2')?.textContent).toBe('问财报')
    await flush()
    const picker = chat.querySelector('select')
    expect(picker.value).toBe('22')
    picker.value = '21'
    picker.dispatchEvent(new Event('change'))
    await flush()
    const input = chat.querySelector('textarea')
    input.value = '2025年半年报基本每股收益'
    input.dispatchEvent(new Event('input'))
    await nextTick()
    chat.querySelector('.rcp-send-btn').click()
    await flush()
    expect(fetchReport.mock.calls[0][0]).toBe('/api/v1/stock/600186/report-chat/status?include_reports=true')
    expect(fetchReport.mock.calls[1][0]).toBe('/api/v1/stock/600186/report-chat/status?include_reports=true&report_id=21')
    expect(chat.textContent).toContain('所选财报原文可检索')
    const [url, request] = fetchReport.mock.calls.find(([, options]) => options.method === 'POST')
    expect(url).toBe('/api/v1/stock/600186/report-chat')
    expect(request.headers.Authorization).toBe('Bearer test-token')
    expect(JSON.parse(request.body)).toMatchObject({
      question: '2025年半年报基本每股收益',
      report_id: 21,
      session_id: 'existing-report-session',
      use_memory: true,
    })
    expect(chat.querySelector('.rcp-facts a')?.getAttribute('href')).toBe(archiveUrl(21))
    expect(chat.querySelector('.rcp-facts a')?.textContent).toContain('0.269 元/股')
    picker.value = '22'
    picker.dispatchEvent(new Event('change'))
    await flush()
    expect(chat.querySelector('.rcp-facts')).toBeNull()
    expect(chat.querySelector('.rcp-history-turn')).toBeNull()
    input.value = '第三季度单季经营现金流'
    input.dispatchEvent(new Event('input'))
    await nextTick()
    chat.querySelector('.rcp-send-btn').click()
    await flush()
    expect(JSON.parse(fetchReport.mock.calls.at(-1)[1].body)).toMatchObject({ report_id: 22 })
    expect(chat.querySelector('.rcp-answer')?.textContent).toContain('未披露')
    expect(chat.querySelector('.rcp-result > a')?.getAttribute('href')).toBe(archiveUrl(22))
    for (const [question, expected] of [['贵州茅台三季报 EPS', '请确认要查询的公司'], ['本公司三季报 EPS', '原件缺失']]) {
      input.value = question
      input.dispatchEvent(new Event('input'))
      await nextTick()
      chat.querySelector('.rcp-send-btn').click()
      await flush()
      expect(chat.querySelector('.rcp-answer')?.textContent).toContain(expected)
    }
    expect(input.disabled).toBe(true)
    expect(chat.textContent).toContain('财报原件不可用')
    useRoute().params.symbol = '600519'
    await flush()
    expect(el.querySelector('.cv2-report-chat .rcp-answer')).toBeNull()
    expect(el.querySelector('.cv2-report-chat textarea')).not.toBe(input)
  })
})
