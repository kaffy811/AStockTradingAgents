import { createApp, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
vi.mock('../api/chat.js', () => ({ getChatMessageEvidence: vi.fn() }))
import { getChatMessageEvidence } from '../api/chat.js'
import Evidence from '../components/chat/ChatEvidencePanel.vue'
const apps = []
afterEach(() => { apps.splice(0).forEach(app => app.unmount()); vi.clearAllMocks() })
function payload() {
  return { version: 7, kind: 'market_news', source_count: 1,
    scope: { market: 'CN', query_keyword: 'A股' }, records: [{ evidence_id: 'a'.repeat(64),
      title: 'A股合成媒体标题 <img src=x onerror=alert(1)>', source: '证券时报', source_type: 'media_report',
      source_url: 'https://www.stcn.com/article/detail/123456.html', relevance: 'market_keyword',
      reported_claims_verified: false, published_at: '2026-11-17T08:00:00Z', available_at: '2026-11-17T09:00:00Z' }] }
}
async function mount(data) {
  getChatMessageEvidence.mockResolvedValue({ message_id: 'm', payload: data })
  const host = document.createElement('div')
  const app = createApp({ render: () => h(Evidence, { sessionId: 's', messageId: 'm' }) })
  app.mount(host); apps.push(app)
  host.querySelector('button').click(); await nextTick()
  await vi.waitFor(() => expect(host.textContent).not.toContain('正在读取'))
  return host
}
it('shows market media evidence without claiming official disclosure or a stock ranking', async () => {
  const host = await mount(payload())
  await vi.waitFor(() => expect(host.textContent).toContain('A股合成媒体标题'))
  expect(host.textContent).toContain('媒体')
  expect(host.querySelector('img')).toBeNull()
  expect(host.querySelector('a').href).toContain('www.stcn.com')
  expect(host.textContent).not.toContain('热股')
})
it.each(['url', 'unverified', 'kind', 'date'])('rejects corrupt market news %s', async key => {
  const data = payload()
  if (key === 'url') data.records[0].source_url = 'javascript:alert(1)'
  if (key === 'unverified') data.records[0].reported_claims_verified = true
  if (key === 'kind') data.kind = 'company_news'
  if (key === 'date') data.records[0].published_at = 'tomorrow'
  const host = await mount(data)
  await vi.waitFor(() => expect(host.querySelector('[role="alert"]')).not.toBeNull())
  expect(host.querySelector('a')).toBeNull()
})
