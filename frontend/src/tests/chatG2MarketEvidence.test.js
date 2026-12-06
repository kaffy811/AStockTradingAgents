import { createApp, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
vi.mock('../api/chat.js', () => ({ getChatMessageEvidence: vi.fn() }))
import { getChatMessageEvidence } from '../api/chat.js'
import Evidence from '../components/chat/ChatEvidencePanel.vue'

const apps = []
afterEach(() => { apps.splice(0).forEach(app => app.unmount()); vi.clearAllMocks() })
function fact(values = {}) {
  return { evidence_id: 'a'.repeat(64), entity_id: '600519.SH', field: 'price', value: '123.45', unit: 'CNY',
    observed_at: '2026-11-16T07:00:00Z', published_at: null, available_at: null, source_id: 'fixture_quote',
    quality_status: 'stale', price_basis: 'not_applicable', ...values }
}
async function mount(payload) {
  getChatMessageEvidence.mockResolvedValue({ message_id: 'm', payload })
  const host = document.createElement('div')
  const app = createApp({ render: () => h(Evidence, { sessionId: 's', messageId: 'm' }) })
  app.mount(host); apps.push(app)
  host.querySelector('button').click(); await nextTick()
  await vi.waitFor(() => expect(host.textContent).not.toContain('正在读取'))
  await nextTick()
  return host
}
function payload(rows = [fact()], related = null) {
  return { version: 6, kind: 'market_bundle', market: [{ entity_id: '600519.SH', facts: rows }], related_evidence: related }
}

it('shows stale observation without exposing adapter brand or claiming current price', async () => {
  const host = await mount(payload())
  await vi.waitFor(() => expect(host.textContent).toContain('123.45'))
  expect(host.textContent).toContain('过期缓存')
  expect(host.textContent).toContain('2026-11-16T07:00:00Z')
  expect(host.textContent).not.toContain('fixture_quote')
  expect(host.textContent).not.toContain('当前价')
})

it('keeps market numbers and media evidence in separate sections', async () => {
  const related = { version: 3, kind: 'company_news', source_count: 1, records: [{
    evidence_id: 'media', source_type: 'media_report', relevance: 'company_direct', title: '样本媒体报道',
    source_url: 'https://www.stcn.com/article/sample.html', published_at: '2026-11-16T06:00:00Z',
  }] }
  const host = await mount(payload([fact()], related))
  await vi.waitFor(() => expect(host.textContent).toContain('样本媒体报道'))
  expect(host.textContent).toContain('123.45')
  expect(host.textContent).not.toContain('已核验官方公告')
})

it.each([{ value: '<img src=x onerror=alert(1)>' }, { entity_id: '000333.SZ' }])('rejects corrupt market rows', async values => {
  const host = await mount(payload([fact(values)]))
  await vi.waitFor(() => expect(host.querySelector('[role="alert"]')).not.toBeNull())
  expect(host.querySelector('img')).toBeNull()
})

it('displays formula and adjustment uncertainty beside the two inputs', async () => {
  const rows = [fact({ field: 'start_close', value: '100', price_basis: 'requested_qfq' }),
    fact({ evidence_id: 'b'.repeat(64), field: 'end_close', value: '110', price_basis: 'requested_qfq' }),
    fact({ evidence_id: 'c'.repeat(64), field: 'period_change_pct', value: '10.00', unit: 'percent',
      formula: '(end_close/start_close-1)*100;round=0.01', price_basis: 'requested_qfq', adjustment_version: null })]
  const host = await mount(payload(rows))
  await vi.waitFor(() => expect(host.textContent).toContain('10.00'))
  expect(host.textContent).toContain('末价÷初价')
  expect(host.textContent).toContain('因子版本尚未独立核验')
})
