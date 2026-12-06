import { createApp, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
vi.mock('../api/chat.js', () => ({ getChatMessageEvidence: vi.fn() }))
import { getChatMessageEvidence } from '../api/chat.js'
import Evidence from '../components/chat/ChatEvidencePanel.vue'
const apps = []
afterEach(() => { apps.splice(0).forEach(app => app.unmount()); vi.clearAllMocks() })
async function mount(records) {
  getChatMessageEvidence.mockResolvedValue({ message_id: 'message', payload: {
    version: records.some(row => row.source_type === 'media_report') ? 3 : 2,
    kind: 'company_news', source_count: records.length, records,
  } })
  const host = document.createElement('div')
  const app = createApp({ render: () => h(Evidence, { sessionId: 'session', messageId: 'message' }) })
  app.mount(host); apps.push(app)
  host.querySelector('button').click(); await nextTick()
  await vi.waitFor(() => expect(host.querySelector('table')).not.toBeNull())
  return host
}
const media = { evidence_id: 'media', source_type: 'media_report', title: '行业榜单',
  relevance: 'company_mentioned', source_url: 'https://www.stcn.com/article/123.html', published_at: '2026-11-13T10:00:00Z' }
const official = { evidence_id: 'official', source_type: 'official_disclosure', title: '公司公告',
  source_url: 'https://static.cninfo.com.cn/finalpage/test.pdf', published_at: '2026-11-12', available_at: '2026-11-13T00:00:00Z' }
it('keeps mixed evidence labels and both original links after replay', async () => {
  const host = await mount([media, official])
  expect(host.textContent).toContain('消息来源快照')
  const rows = host.querySelectorAll('tbody tr')
  expect(rows[0].textContent).toContain('行业或榜单提及（未经独立核验）')
  expect(rows[0].textContent).not.toContain('已核验官方公告')
  expect(rows[0].querySelector('a').href).toBe(media.source_url)
  expect(rows[1].textContent).toContain('已核验官方公告')
  expect(rows[1].querySelector('a').href).toBe(official.source_url)
})
it.each(['javascript:alert(1)', 'https://stcn.com.evil.test/a', 'https://user:pass@stcn.com/a'])(
  'does not make an unsafe replay link clickable: %s', async source_url => {
    const host = await mount([{ ...media, source_url }])
    expect(host.querySelector('a')).toBeNull()
    expect(host.textContent).toContain('未经独立核验')
  })
it('preserves the official-only evidence contract', async () => {
  const host = await mount([official])
  expect(host.textContent).toContain('已核验官方公告')
  expect(host.textContent).not.toContain('媒体报道')
})
