import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLocale } from '../utils/i18n.js'
import {
  displayHtml, displayText, englishTextForExport, refreshEnglishCapabilities,
} from '../utils/englishPresentation.js'
import { exportModuleToXlsx } from '../utils/exportFundamentalsExcel.js'
import LocalizedText from '../components/LocalizedText.vue'
import TechnicalInsightCard from '../components/TechnicalInsightCard.vue'
import { buildTechnicalInsightSummary } from '../utils/technicalInsights.js'
import PrintReportView from '../views/PrintReportView.vue'
import { usePrintStore } from '../stores/print.js'

const writeFile = vi.hoisted(() => vi.fn())
vi.mock('xlsx', async importOriginal => ({ ...await importOriginal(), writeFile }))

let app, element
function mount(component, props, plugins = []) {
  element = document.createElement('div')
  document.body.appendChild(element)
  app = createApp(component, props)
  plugins.forEach(plugin => app.use(plugin))
  app.mount(element)
}

beforeEach(() => {
  localStorage.clear()
  writeFile.mockClear()
  setLocale('en-US')
})
afterEach(() => {
  app?.unmount()
  app = null
  element?.remove()
  setLocale('zh-CN')
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('renders original news immediately and retains static English copy', async () => {
  vi.stubGlobal('fetch', vi.fn())
  mount(LocalizedText, { tag: 'p', text: '净利润同比下降 20%' })
  await nextTick()
  expect(element.querySelector('[lang="zh-CN"]').textContent).toBe('净利润同比下降 20%')
  expect(element.textContent).toContain('Original text (Chinese)')
  expect(displayText('营业收入')).toBe('Revenue')
  expect(fetch).not.toHaveBeenCalled()
})

it('never publishes translations from an older or late capability response', async () => {
  let reply
  const fetch = vi.fn().mockImplementation(() => new Promise(resolve => { reply = resolve }))
  vi.stubGlobal('fetch', fetch)
  localStorage.setItem('english:en-v2', '{"净利润同比下降 20%":"Net profit increased by 20% year over year."}')
  const request = refreshEnglishCapabilities()
  const source = '净利润同比下降 20%'
  expect(displayText(source)).toContain(source)
  reply({ ok: true, json: async () => ({
    dynamic_english_mode: 'trusted_nonfinancial', presentation_policy_version: 'en-v2',
    translations: ['Net profit increased by 20% year over year.'],
  }) })
  expect(await request).toEqual({ dynamic_english_mode: 'off', presentation_policy_version: 'en-original-v1' })
  expect(displayText(source)).not.toContain('increased')
  expect(fetch).toHaveBeenCalledOnce()
  expect(fetch.mock.calls[0][0]).toContain('/localization/capabilities')
  expect(fetch.mock.calls[0][1].body).toBeUndefined()
})

it('preserves original Markdown and marked report HTML, including evidence links', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  const source = '未通过审计；净利润同比下降 20%'
  const markdown = `# 报告\n\n${source}\n\n[证据](https://example.test/report.pdf#page=5)`
  const output = await englishTextForExport(markdown)
  expect(output).toContain('Original text (Chinese)')
  expect(output.endsWith(markdown)).toBe(true)
  const rendered = displayHtml(`<p>${source}</p><a href="https://example.test/report.pdf#page=5">证据</a>`)
  expect(rendered).toContain(source)
  expect(rendered).toContain('Original text (Chinese)')
  expect(rendered).toContain('href="https://example.test/report.pdf#page=5"')
})

it('preserves original Excel values and marks the workbook even when capabilities are offline', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  const source = '净利润同比下降 20%'
  await exportModuleToXlsx({
    code: '600519', moduleKey: 'financial', moduleName: '营业收入',
    viewModel: { columns: ['title', 'value'], rows: [{ title: source, value: -20 }] },
    moduleMeta: { field_labels: { title: '项目', value: '营业收入' } },
  })
  expect(writeFile).toHaveBeenCalledOnce()
  const [workbook] = writeFile.mock.calls[0]
  expect(workbook.SheetNames).toContain('Language note')
  expect(Object.values(workbook.Sheets.Revenue).some(cell => cell.v === source)).toBe(true)
  expect(Object.values(workbook.Sheets.Revenue).some(cell => cell.v === -20 && cell.t === 'n')).toBe(true)
})

it('prints the original report with the source language marked when the policy probe is offline', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  const print = vi.fn()
  vi.stubGlobal('print', print)
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: PrintReportView }],
  })
  const source = '未通过审计，净利润同比下降 20%'
  usePrintStore(pinia).setResult({ market: 'CN', symbol: '600519', report: source, output_language: 'en-US' })
  mount(PrintReportView, {}, [pinia, router])
  await nextTick()
  expect(element.querySelector('.print-body').textContent).toContain(`Original text (Chinese) · ${source}`)
  await vi.advanceTimersByTimeAsync(350)
  expect(print).toHaveBeenCalledOnce()
  expect(fetch.mock.calls.every(([url]) => url.endsWith('/localization/capabilities'))).toBe(true)
})

it('renders the technical card offline, including indicators and disclaimer', async () => {
  vi.stubGlobal('fetch', vi.fn())
  mount(TechnicalInsightCard, { insight: buildTechnicalInsightSummary({}) })
  await nextTick()
  expect(element.textContent).not.toMatch(/[\u3400-\u9fff]|Translating|unavailable/)
  expect(element.textContent).toContain('Technical insights')
  expect(fetch).not.toHaveBeenCalled()
})
