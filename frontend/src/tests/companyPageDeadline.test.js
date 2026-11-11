import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { useRoute } from 'vue-router'
import { describe, it, expect, vi, afterEach } from 'vitest'
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ params: { market: 'CN', symbol: '600186' }, query: {} })
  return { useRoute: () => route, useRouter: () => ({ back: vi.fn() }) }
})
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
    expect(el.querySelector('.history-test-module')).toBeNull()
  })
  it('renders successful history modules without requiring the debug endpoint', async () => {
    api.getCompanyV2Profile.mockResolvedValue({ company_name: '测试公司' })
    api.getCompanyV2History.mockResolvedValue({ ok: true, modules: {
      profitability: { data_success: true, latest: { roe: 12 }, history: [{ period: '2025-12-31', roe: 12 }] },
    } })
    api.getCompanyV2Eod.mockResolvedValue({})
    const el = mount()
    await flush()
    expect(el.querySelector('.history-test-module')?.textContent).toBe('盈利能力')
    expect(el.textContent).not.toContain('加载超时')
  })

  it('mounts report chat before history resolves and keeps the stock session on the shared API', async () => {
    api.getCompanyV2Profile.mockResolvedValue({ company_name: '测试公司' })
    api.getCompanyV2History.mockImplementation(() => new Promise(() => {}))
    api.getCompanyV2Eod.mockResolvedValue({})
    localStorage.setItem('ta_token', 'test-token')
    localStorage.setItem('rcp_session_600186', 'existing-report-session')
    const fetchReport = vi.fn().mockImplementation(async (url) => ({
      ok: true,
      json: async () => url.endsWith('/status')
        ? { status: 'ready', period_end: '2025-06-30' }
        : { answer: '已核验的财报事实', source_chunks: [] },
    }))
    vi.stubGlobal('fetch', fetchReport)
    const el = mount({ embedded: true })
    const chat = el.querySelector('.company-v2-page .cv2-report-chat')
    expect(chat?.querySelector('h2')?.textContent).toBe('问财报')
    const input = chat.querySelector('textarea')
    input.value = '2025年半年报基本每股收益'
    input.dispatchEvent(new Event('input'))
    await nextTick()
    chat.querySelector('.rcp-send-btn').click()
    await flush()
    expect(fetchReport.mock.calls[0][0]).toBe('/api/v1/stock/600186/report-chat/status')
    expect(chat.textContent).toContain('最新财报已建立索引')
    const [url, request] = fetchReport.mock.calls.find(([, options]) => options.method === 'POST')
    expect(url).toBe('/api/v1/stock/600186/report-chat')
    expect(request.headers.Authorization).toBe('Bearer test-token')
    expect(JSON.parse(request.body)).toMatchObject({
      question: '2025年半年报基本每股收益',
      session_id: 'existing-report-session',
      use_memory: true,
    })
    expect(chat.querySelector('.rcp-answer')?.textContent).toBe('已核验的财报事实')
    useRoute().params.symbol = '600519'
    await flush()
    expect(el.querySelector('.cv2-report-chat .rcp-answer')).toBeNull()
    expect(el.querySelector('.cv2-report-chat textarea')).not.toBe(input)
  })
})
