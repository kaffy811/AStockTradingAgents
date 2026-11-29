import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import QuickActions from '../components/chat/ChatQuickActions.vue'
import CompanySection from '../components/company-v2/CompanyV2Section.vue'
import { getChatSuggestions } from '../api/chat.js'

vi.mock('../api/chat.js', () => ({ getChatSuggestions: vi.fn() }))
let app
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); await nextTick() }
afterEach(() => { app?.unmount(); vi.clearAllMocks() })

describe('questions backed by current data', () => {
  it('refreshes from the endpoint and fills the selected question', async () => {
    const fill = vi.fn()
    getChatSuggestions.mockResolvedValueOnce({ items: [{ id: '1', kind: 'announcement', prompt: '300666 最新公告是什么？', basis: '回购公告', as_of: '2026-11-09' }], next_offset: 1 })
      .mockResolvedValueOnce({ items: [{ id: '2', kind: 'watchlist', prompt: '002428 行情', basis: '来自你的自选股' }], next_offset: 2 })
    const root = document.createElement('div')
    app = createApp(QuickActions, { onFill: fill })
    app.mount(root)
    await flush()
    root.querySelector('.qa-chip').click()
    expect(fill).toHaveBeenCalledWith('300666 最新公告是什么？')
    expect(root.textContent).toContain('回购公告')
    root.querySelector('.qa-shuffle').click()
    await flush()
    expect(getChatSuggestions.mock.calls[1][1]).toBe(1)
    expect(root.textContent).toContain('002428 行情')
    expect(root.textContent).not.toContain('300666 最新公告是什么？')
  })

  it('shows a retryable error when current sources are unavailable', async () => {
    getChatSuggestions.mockRejectedValue(new Error('unavailable'))
    const root = document.createElement('div')
    app = createApp(QuickActions)
    app.mount(root)
    await flush()
    expect(root.querySelector('.qa-chip')).toBeNull()
    expect(root.textContent).toContain('问题推荐暂不可用')
    expect(root.querySelector('.qa-shuffle').disabled).toBe(false)
  })
})

it('displays a single financial period without a contradictory unavailable message', async () => {
  const root = document.createElement('div')
  app = createApp(CompanySection, {
    title: '盈利能力', moduleKey: 'profitability',
    envelope: { normalized: { rows: [{ period: '2022-12-31', roe: 0.097 }] }, render: { table_renderable: true } },
    historyData: { latest: { period: '2022-12-31', roe: 0.097 }, history: [{ period: '2022-12-31', roe: 0.097 }] },
  })
  app.mount(root)
  await flush()
  expect(root.textContent).toContain('9.70%')
  expect(root.querySelector('.cv2-unavailable')).toBeNull()
})

it('keeps annual, half-year and quarterly reports visible to ordinary users', async () => {
  const { default: Timeline } = await import('../components/company-v2/CompanyV2ReportTimeline.vue')
  const root = document.createElement('div')
  const reports = [
    ['annual', 'annual_full'], ['semi_annual', 'semi_annual_full'], ['q3', 'quarterly'],
    ['annual', 'annual_summary'], ['annual', 'other_announcement'],
  ].map(([report_type, report_document_kind], i) => ({
    id: i + 1, report_type, report_document_kind, report_year: 2025,
    title: report_document_kind, pdf_url: `https://static.cninfo.com.cn/${i}.pdf`,
  }))
  app = createApp(Timeline, { market: 'CN', symbol: '300666', reports })
  app.mount(root)
  await flush()
  expect(root.querySelectorAll('[data-testid="open-pdf-btn"]')).toHaveLength(3)
  expect(root.textContent).toContain('semi_annual_full')
  expect(root.textContent).toContain('quarterly')
  expect(root.textContent).not.toContain('annual_summary')
  expect(root.textContent).not.toContain('other_announcement')
})
