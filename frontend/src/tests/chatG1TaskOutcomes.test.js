import { createApp, h } from 'vue'
import { afterEach, expect, it } from 'vitest'
import Status from '../components/chat/ChatResearchStatusCard.vue'
import Thinking from '../components/chat/ChatThinkingMiniPanel.vue'
import { normalizeResearchMetadata, normalizeTaskOutcomes } from '../utils/researchFulfillment.js'

const apps = []
afterEach(() => apps.splice(0).forEach(app => app.unmount()))

function render(metadata) {
  const research = normalizeResearchMetadata(metadata)
  const host = document.createElement('div')
  const app = createApp({ render: () => h(Status, { research }) })
  app.mount(host); apps.push(app)
  return { host, research }
}

it('recognizes unavailable industry tasks without claiming collected coverage', () => {
  const { host, research } = render({ fulfillment: 'unavailable', response_kind: 'industry_market',
    reason_code: 'INDUSTRY_MARKET_SNAPSHOT_MISSING', coverage: 'industry_market_samples',
    task_outcomes: [{ task_id: 'industry_market', kind: 'industry_market', state: 'unavailable' }],
  })
  expect(host.textContent).toContain('行业行情：未完成数据任务')
  expect(host.textContent).not.toContain('任务状态待核对')
  expect(host.textContent).not.toContain('已覆盖申万')
  expect(research.coverage).toBe('本次未取得可展示的行业行情样本')
  expect(research.completed).toBe(false)
  expect(research.taskCompletion).toBe('unavailable')
})

it('keeps available industry samples partial and unknown task types rejected', () => {
  const { research } = render({ fulfillment: 'partial', response_kind: 'industry_market',
    coverage: 'industry_market_samples', task_outcomes: [
      { task_id: 'industry_market', kind: 'industry_market', state: 'partial' },
    ],
  })
  expect(research.taskCompletion).toBe('partial')
  expect(research.coverage).toContain('已覆盖申万')
  expect(research.completed).toBe(false)
  expect(normalizeTaskOutcomes([{ task_id: 'unknown', kind: 'industry_trade', state: 'answered' }])).toEqual([])
})

it('describes company query scope without claiming every source returned data', () => {
  const { research } = render({ fulfillment: 'partial', response_kind: 'company_overview',
    coverage: 'company_market_and_news', task_outcomes: [
      { task_id: 'company_overview', kind: 'company_overview', state: 'partial' },
    ],
  })
  expect(research.coverage).toContain('各项可用性见正文')
  expect(research.coverage).not.toContain('当前可用行情快照、最近日线')
})

it('shows separate quote/news outcomes without a false complete mark', () => {
  const { host, research } = render({ fulfillment: 'partial', response_kind: 'news', task_outcomes: [
    { task_id: 'quote', kind: 'quote', state: 'answered' },
    { task_id: 'news', kind: 'news', state: 'unavailable' },
  ] })
  expect(research.completed).toBe(false)
  expect(host.textContent).toContain('仅完成部分任务')
  expect(host.textContent).toContain('行情：已回答')
  expect(host.textContent).toContain('消息：未完成数据任务')
  expect(host.textContent).not.toContain('✓')
})

it.each(['investment_advice', 'loss_support'])('safety response for %s is not a completed trade decision', kind => {
  const { host, research } = render({ fulfillment: 'unavailable', response_kind: 'support', task_outcomes: [
    { task_id: kind, kind, state: 'safety_reframed' },
  ] })
  expect(research.completed).toBe(false)
  expect(research.retryable).toBe(false)
  expect(host.textContent).toContain('已提供风险梳理')
  expect(host.textContent).not.toContain('已完成研究')
})

it('clarification stays pending even if an older status says fulfilled', () => {
  const { research } = render({ fulfillment: 'fulfilled', response_kind: 'support', task_outcomes: [
    { task_id: 'request_clarification', kind: 'request_clarification', state: 'needs_clarification' },
  ] })
  expect(research.completed).toBe(false)
  expect(research.title).toBe('需要补充信息')
})

it('bounds untrusted task payloads and never renders raw identifiers as labels', () => {
  expect(normalizeTaskOutcomes([{ task_id: '<script>', kind: 'quote', state: 'answered' }])).toEqual([])
  expect(normalizeTaskOutcomes(Array(9).fill({ task_id: 'quote', kind: 'quote', state: 'answered' }))).toEqual([])
  const { research } = render({ fulfillment: 'fulfilled', task_outcomes: [{ task_id: 'x', kind: 'private_prompt', state: 'answered' }] })
  expect(research.completed).toBe(false)
  expect(research.title).toBe('任务状态待核对')
})

it('report shutdown wording takes priority over all task presentations', () => {
  const { research } = render({ fulfillment: 'unavailable', reason_code: 'REPORT_QA_DISABLED', task_outcomes: [
    { task_id: 'request_clarification', kind: 'request_clarification', state: 'needs_clarification' },
  ] })
  expect(research.title).toBe('问财报已下线')
  expect(research.retryable).toBe(false)
})


it.each([
  ['safety_reframed', '已提供风险梳理'], ['needs_clarification', '待补充信息'],
  ['unavailable', '请求尚未完成'], ['partial', '仅完成部分任务'],
])('progress completion does not overwrite %s business state', (taskCompletion, title) => {
  const host = document.createElement('div')
  const app = createApp({ render: () => h(Thinking, { status: 'done', fulfillment: 'fulfilled', taskCompletion }) })
  app.mount(host); apps.push(app)
  expect(host.textContent).toContain(title)
  expect(host.textContent).not.toMatch(/已完成分析|已完成研究/)
  expect(host.querySelector('.think-done-check')).toBeNull()
})
