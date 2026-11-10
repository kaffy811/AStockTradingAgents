import { createApp, nextTick, h } from 'vue'
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { setLocale, t } from '../utils/i18n.js'
import { getSettings, saveSettings } from '../utils/settings.js'
import { displayText, displayHtml, setLocalizedChartOption, englishTextForExport } from '../utils/englishPresentation.js'
import englishMessages from '../locales/en-US.js'
import { uniqueIndustries } from '../utils/industries.js'
import { localizeTemplateSource } from '../../plugins/localizedTemplates.js'
import IndustryHeatOverviewCard from '../components/IndustryHeatOverviewCard.vue'
import LoginView from '../views/LoginView.vue'
import { createAnalysisRun } from '../api/analysis.js'
import { queryCompanyV2ReportRag } from '../api/companyV2.js'

const mocks = vi.hoisted(() => ({ render: vi.fn(), config: vi.fn(), store: { sessionExpired: false, loginGoogle: vi.fn() } }))
vi.mock('../stores/auth.js', () => ({ useAuthStore: () => mocks.store }))
vi.mock('vue-router', () => ({ useRouter: () => ({ replace: vi.fn() }) }))
vi.mock('../api/auth.js', () => ({
  googleConfigApi: (...args) => mocks.config(...args),
  emailLoginConfigApi: async () => ({ enabled: false }),
}))
vi.mock('../utils/googleIdentity.js', () => ({ loadGoogleIdentity: () => Promise.resolve() }))

let app, element
async function flush() { for (let i = 0; i < 12; i++) await Promise.resolve(); await nextTick() }
async function mount(component, props) {
  element = document.createElement('div'); document.body.appendChild(element)
  app = createApp(component, props); app.mount(element); await flush()
}
beforeEach(() => {
  localStorage.clear(); setLocale('zh-CN'); vi.clearAllMocks()
  mocks.config.mockResolvedValue({ enabled: true, client_id: 'test', nonce: 'nonce' })
  vi.stubGlobal('google', { accounts: { id: { initialize: vi.fn(), cancel: vi.fn(), renderButton: (el, options) => {
    mocks.render(options); el.textContent = options.locale === 'en' ? 'Sign in with Google' : '使用 Google 登录'
  } } } })
})
afterEach(() => { app?.unmount(); app = null; element?.remove(); setLocale('zh-CN'); vi.unstubAllGlobals(); vi.useRealTimers() })

describe('English UI and request parity', () => {
  it('switches the login dropdown, Google widget and report preference together', async () => {
    await mount(LoginView)
    const select = element.querySelector('select')
    select.value = 'en-US'; select.dispatchEvent(new Event('change', { bubbles: true })); await flush()
    expect(element.textContent).not.toMatch(/[\u3400-\u9fff]/u)
    expect(element.textContent).toContain('Sign in with Google')
    expect(mocks.render).toHaveBeenLastCalledWith(expect.objectContaining({ locale: 'en' }))
    expect(getSettings()).toMatchObject({ language: 'en-US', report_language: 'en-US' })
    expect(document.documentElement.lang).toBe('en-US')
    select.value = 'zh-CN'; select.dispatchEvent(new Event('change', { bubbles: true })); await flush()
    expect(element.textContent).toContain('登录 AI 股票研究工作台')
    expect(getSettings().report_language).toBe('zh-CN')
  })

  it('English mode cannot silently send a stale Chinese report preference', () => {
    localStorage.setItem('tradingagents:settings:v1', JSON.stringify({ language: 'en-US', report_language: 'zh-CN' }))
    expect(getSettings().report_language).toBe('en-US')
    expect(saveSettings({ report_language: 'zh-CN' }).report_language).toBe('en-US')
  })

  it('sends the same analysis scope and security with English output, even with an old report preference', async () => {
    saveSettings({ language: 'en-US', report_language: 'zh-CN' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 200, ok: true, json: async () => ({ run_id: 'unit' }) }))
    const request = { market: 'CN', symbol: '600519', analysis_scope: 'technical_fundamental', output_language: 'zh-CN' }
    await createAnalysisRun(request)
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ ...request, output_language: 'en-US' })
    expect(request.output_language).toBe('zh-CN')
  })

  it('uses English for report Q&A while preserving the question, report and security', async () => {
    saveSettings({ language: 'en-US' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 200, ok: true, json: async () => ({ status: 'answered' }) }))
    const body = { question: 'What was revenue in 2024?', top_k: 6 }
    await queryCompanyV2ReportRag('CN', '600519', 42, body)
    expect(fetch.mock.calls[0][0]).toContain('/CN/600519/reports/42/rag/query')
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ ...body, language: 'en' })
    expect(body).toEqual({ question: 'What was revenue in 2024?', top_k: 6 })
  })

  it('renders one food and bank tile and translates their labels without changing codes', async () => {
    setLocale('en-US')
    const industries = [
      { industry_code: '801120', industry_name: '食品饮料', source: 'sample', hot_score: 0.17 },
      { industry_code: '801120', industry_name: '食品饮料', source: 'sw_2021_swsresearch', hot_score: 0.17 },
      { industry_code: '801780', industry_name: '银行', hot_score: 0.25 },
      { industry_code: '801780', industry_name: '银行', hot_score: 0.25 },
    ]
    const select = vi.fn()
    await mount(IndustryHeatOverviewCard, { industries, onSelect: select })
    expect(element.querySelectorAll('.ihoc-tile')).toHaveLength(2)
    expect(element.textContent).toContain('Food & Beverages')
    expect(element.textContent).toContain('Banks')
    expect(element.textContent).not.toMatch(/[\u3400-\u9fff]/u)
    expect(uniqueIndustries(industries).map(x => x.industry_code)).toEqual(['801120', '801780'])
    expect(industries).toHaveLength(4)
    element.querySelector('.ihoc-tile').click()
    expect(select).toHaveBeenCalledWith('801120')
  })

  it('localizes text and tooltips at compile time without touching values or actions', () => {
    const source = '<template><button title="返回" :value="code" @click="send(\'加入自选\')">{{ name }} 返回</button></template><script setup>const code = "801120"; const name = "食品饮料"</script>'
    const { code } = localizeTemplateSource(source, 'Test.vue')
    expect(code).toContain('__displayText(name)')
    expect(code).toContain(':title="__displayText(')
    expect(code).toContain(':value="code"')
    expect(code).toContain('@click="send(\'加入自选\')"')
    expect(code).toContain('const name = "食品饮料"')
  })

  it('renders unknown financial text verbatim without a translation request', async () => {
    setLocale('en-US')
    vi.stubGlobal('fetch', vi.fn())
    const source = '测试营收12.50，同比-2.4%'
    await mount({ render: () => h('p', displayText(source)) })
    expect(element.textContent).toBe(`Original text (Chinese) · ${source}`)
    expect(fetch).not.toHaveBeenCalled()
  })

  it('keeps translations as text rather than injecting markup into reports', () => {
    setLocale('en-US')
    const result = displayHtml('<h2>营业收入</h2><p>12.50</p>')
    expect(result).toBe('<h2>Revenue</h2><p>12.50</p>')
  })

  it('chart labels react to language changes while numeric data stays identical', async () => {
    const chart = { setOption: vi.fn(), dispose: vi.fn() }
    const option = { series: [{ name: '营业收入', data: [0, -2.4, 12.5] }] }
    setLocalizedChartOption(chart, option)
    setLocale('en-US'); await nextTick()
    expect(chart.setOption).toHaveBeenLastCalledWith({ series: [{ name: 'Revenue', data: [0, -2.4, 12.5] }] })
    expect(option.series[0].name).toBe('营业收入')
    chart.dispose()
  })

  it('never falls back to a Chinese locale entry in English mode', () => {
    setLocale('en-US')
    expect(t('login_language')).toBe('Language')
    expect(displayText('银行')).toBe('Banks')
    expect(Object.values(englishMessages).join(' ')).not.toMatch(/[\u3400-\u9fff]/u)
  })

  it('exports original Markdown with a language notice while capabilities are unavailable', async () => {
    setLocale('en-US')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    const source = '# 报告\n\n收入12.50'
    const result = await englishTextForExport(source)
    expect(result).toContain('Original text (Chinese)')
    expect(result.endsWith(source)).toBe(true)
    expect(fetch).toHaveBeenCalledOnce()
    expect(fetch.mock.calls[0][0]).toContain('/localization/capabilities')
  })
})
