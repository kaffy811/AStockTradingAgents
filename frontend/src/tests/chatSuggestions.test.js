import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import QuickActions from '../components/chat/ChatQuickActions.vue'
import CompanySection from '../components/company-v2/CompanyV2Section.vue'
import { getChatSuggestions } from '../api/chat.js'

vi.mock('../api/chat.js', () => ({ getChatSuggestions: vi.fn() }))
let app
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); await nextTick() }
afterEach(() => { app?.unmount(); vi.clearAllMocks(); vi.restoreAllMocks() })

describe('questions backed by current data', () => {
  it('renders four educational supplements with their own basis and fills without sending', async () => {
    const fill = vi.fn()
    getChatSuggestions.mockResolvedValue({ items: ['PE是什么？', 'PB是什么？', 'ROE是什么？', '每股收益是什么？'].map((prompt, index) => ({
      id: `education:${index}`, kind: 'education', prompt, basis: '基础知识 · 无需实时数据', as_of: null,
    })), next_offset: 4 })
    const root = document.createElement('div')
    app = createApp(QuickActions, { onFill: fill })
    app.mount(root)
    await flush()
    expect(root.querySelectorAll('.qa-chip')).toHaveLength(4)
    expect(root.textContent).toContain('基础知识 · 无需实时数据')
    expect(root.textContent).not.toContain('来自你的自选股')
    expect(root.querySelectorAll('.qa-learning')).toHaveLength(1)
    expect(root.querySelector('.qa-learning h3').textContent).toBe('基础入门')
    expect(root.querySelectorAll('.qa-card')).toHaveLength(0)
    root.querySelector('.qa-chip').click()
    expect(fill).toHaveBeenCalledExactlyOnceWith('PE是什么？')
  })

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

  it('groups market questions separately from learning and fills the full source-bound question', async () => {
    const fill = vi.fn()
    const prompt = '江丰电子（300666）最近有哪些公告？重点看《股份回购进展公告》。'
    getChatSuggestions.mockResolvedValue({ items: [
      { id: 'announcement:a', kind: 'announcement', prompt, symbol: '300666', basis: '股份回购进展公告', as_of: '2026-11-16' },
      { id: 'education:pe', kind: 'education', prompt: 'PE是什么？', basis: '基础知识 · 无需实时数据' },
    ] })
    const root = document.createElement('div')
    app = createApp(QuickActions, { onFill: fill }); app.mount(root); await flush()
    expect(root.querySelectorAll('.qa-card')).toHaveLength(1)
    expect(root.querySelectorAll('.qa-learning-chip')).toHaveLength(1)
    expect(root.querySelector('.qa-question').textContent).toBe('江丰电子（300666）最近有哪些公告？')
    expect(root.querySelector('time').getAttribute('datetime')).toBe('2026-11-16')
    expect(root.querySelector('.qa-basis').textContent).toBe('股份回购进展公告')
    root.querySelector('.qa-card').click()
    expect(fill).toHaveBeenCalledExactlyOnceWith(prompt)
    expect(getChatSuggestions).toHaveBeenCalledTimes(1)
    expect([...root.querySelectorAll('button')].every(button => button.type === 'button')).toBe(true)
  })

  it('does not expose closed report suggestions, duplicate questions or malformed entries', async () => {
    getChatSuggestions.mockResolvedValue({ items: [
      { id: 'report:1', kind: 'report', prompt: '分析财报' },
      { id: 'watch:1', kind: 'watchlist', prompt: '查看300666行情', as_of: '2026-02-31' },
      { id: 'watch:2', kind: 'watchlist', prompt: '查看300666行情' },
      { id: 'empty', kind: 'education', prompt: '' }, null,
    ] })
    const root = document.createElement('div')
    app = createApp(QuickActions); app.mount(root); await flush()
    expect(root.querySelectorAll('.qa-chip')).toHaveLength(1)
    expect(root.textContent).not.toContain('分析财报')
    expect(root.querySelector('time')).toBeNull()
  })

  it('retains usable questions after a failed refresh and lets the user retry', async () => {
    getChatSuggestions.mockResolvedValueOnce({ items: [{ id: 'w', kind: 'watchlist', prompt: '查看300666行情' }], next_offset: 1 })
      .mockRejectedValueOnce(new Error('offline'))
    const root = document.createElement('div')
    app = createApp(QuickActions); app.mount(root); await flush()
    root.querySelector('.qa-shuffle').click(); await flush()
    expect(root.querySelector('.qa-card').textContent).toContain('查看300666行情')
    expect(root.querySelector('[role=status]').textContent).toContain('仍可选择已有问题')
    expect(root.querySelector('.qa-shuffle').disabled).toBe(false)
  })

  it('ignores late responses after a visibility refresh', async () => {
    let resolveFirst
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    getChatSuggestions.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockResolvedValueOnce({ items: [{ id: 'new', kind: 'watchlist', prompt: '新问题' }] })
    const root = document.createElement('div')
    app = createApp(QuickActions); app.mount(root); await flush()
    document.dispatchEvent(new Event('visibilitychange')); await flush()
    resolveFirst({ items: [{ id: 'old', kind: 'watchlist', prompt: '旧问题' }] }); await flush()
    expect(root.textContent).toContain('新问题')
    expect(root.textContent).not.toContain('旧问题')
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
