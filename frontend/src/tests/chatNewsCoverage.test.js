import { createApp, h } from 'vue'
import { afterEach, describe, expect, it } from 'vitest'
import StatusCard from '../components/chat/ChatResearchStatusCard.vue'
import NewsPanel from '../components/NewsTimelinePanel.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
import { newsExcerpt, newsSourceLink } from '../utils/newsInsights.js'

const apps = []
afterEach(() => apps.splice(0).forEach(app => app.unmount()))
function mount(component, props) {
  const host = document.createElement('div')
  const app = createApp({ render: () => h(component, props) })
  app.mount(host)
  apps.push(app)
  return host
}
const metadata = {
  route: 'company_news', response_kind: 'news', fulfillment: 'partial',
  reason_code: 'COMPANY_NEWS_SCOPE_LIMITED', as_of: '2026-11-13T10:00:00Z',
  coverage: 'company_news_mixed', limitations: ['媒体报道不等同于公司公告，采集覆盖可能不完整。'],
  sources: [{ source_name: '证券时报', source_type: 'media_report', source_url: 'https://www.stcn.com/article/123.html' }],
}

describe('news coverage is useful and labelled', () => {
  it('renders partial media results without the generic approved-data rejection', () => {
    const research = normalizeResearchMetadata(metadata)
    const host = mount(StatusCard, { research })
    expect(host.textContent).toContain('已整理现有消息')
    expect(host.textContent).toContain('非全网完整覆盖')
    expect(host.textContent).not.toMatch(/未提供|已批准|当前缺少所需数据|已验证来源/)
    expect(host.querySelector('a').href).toBe(metadata.sources[0].source_url)
    expect(host.querySelector('a').textContent).toContain('证券时报报道原文')
    expect(host.querySelector('button')).toBeNull()
  })

  it.each([
    ['NO_VERIFIED_COMPANY_NEWS', '本次范围内未找到匹配消息', false],
    ['COMPANY_NEWS_QUERY_FAILED', '新闻查询暂不可用', true],
    ['COMPANY_NEWS_SUBJECT_UNRESOLVED', '请确认查询对象', false],
    ['NEWS_WINDOW_NEEDS_CLARIFICATION', '请确认查询时间', false],
  ])('distinguishes %s', (reason_code, title, retryable) => {
    const research = normalizeResearchMetadata({ route: 'company_news', fulfillment: 'unavailable', reason_code })
    expect(research.title).toBe(title)
    expect(research.retryable).toBe(retryable)
    const host = mount(StatusCard, { research })
    expect(host.textContent).not.toContain('未提供')
  })

  it('keeps other-source results and offers retry when only one source failed', () => {
    const host = mount(StatusCard, { research: normalizeResearchMetadata({ ...metadata, reason_code: 'COMPANY_NEWS_SOURCE_PARTIAL' }) })
    expect(host.textContent).toContain('已保留其他来源')
    expect(host.querySelector('a')).not.toBeNull()
    expect(host.querySelector('button')).not.toBeNull()
  })

  it('rejects unsafe source links while preserving safe ones', () => {
    expect(newsSourceLink('javascript:alert(1)')).toBe('')
    expect(newsSourceLink('https://user:secret@stcn.com/a')).toBe('')
    expect(normalizeResearchMetadata({ ...metadata, sources: [{ source_name: '媒体', source_type: 'media_report', source_url: 'javascript:alert(1)' }] }).sources).toEqual([])
  })

  it('company news panel explains scope and replaces flattened numeric tables', () => {
    const summary = '2.12 6.36 8357.71 301421 波长光电 6.30 10.94 7687.67 688820 盛合晶微 -3.92 9.84 6753.88 688110 东芯股份 -2.68 5.71 6654.13 688146'
    expect(newsExcerpt(summary)).toBe('')
    const host = mount(NewsPanel, { hours: 24, newsItems: [{
      title: '电子行业资金流出', summary, source: '证券时报网', publish_time: '2026-11-13T10:00:00Z', url: 'https://www.stcn.com/article/123.html',
    }] })
    expect(host.textContent).toContain('行业或榜单提及')
    expect(host.textContent).toContain('请查看原文核对字段和单位')
    expect(host.textContent).not.toContain('8357.71')
    expect(host.textContent).toContain('近 24 小时')
    expect(host.querySelector('a').href).toContain('stcn.com')
  })

  it('keeps meaningful numerical financial summaries', () => {
    expect(newsExcerpt('公司营收10亿元，同比增长20%，净利润2亿元。')).toContain('营收10亿元')
  })
})
