import { createApp, h, nextTick, reactive } from 'vue'
import { afterEach, describe, expect, it } from 'vitest'
import Panel from '../components/chat/ChatThinkingMiniPanel.vue'
import StatusCard from '../components/chat/ChatResearchStatusCard.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'

const cleanups = []
afterEach(() => { cleanups.splice(0).forEach(fn => fn()) })

function mount(component, initial) {
  const props = reactive(initial)
  const host = document.createElement('div')
  const app = createApp({ render: () => h(component, props) })
  app.mount(host)
  cleanups.push(() => app.unmount())
  return { host, props }
}

describe('real chat progress instead of keyword-generated checklists', () => {
  it('a completed PE answer without events does not invent financial research steps', async () => {
    const { host } = mount(Panel, { query: 'PE是什么？', status: 'done', fulfillment: 'fulfilled' })
    host.querySelector('.think-mini-header')?.click()
    await nextTick()
    expect(host.querySelectorAll('.think-step')).toHaveLength(0)
    expect(host.textContent).not.toMatch(/财报分析类请求|关键数据检索|风险审查|深度思考/)
  })

  it('loading without events shows one neutral pending step, with no claimed checks', () => {
    const { host } = mount(Panel, { query: 'PE是什么？', status: 'streaming', isStreaming: true })
    expect(host.querySelectorAll('.dot-check')).toHaveLength(0)
    expect(host.textContent).not.toMatch(/财报分析|官方财报|行情数据/)
  })

  it('done does not turn a still-running backend step into a success', async () => {
    const { host } = mount(Panel, {
      status: 'done', fulfillment: 'unavailable',
      thinkingEvents: [{ phase: 'agent_observation', content: '核对所需数据', status: 'running' }],
    })
    host.querySelector('.think-mini-header').click()
    await nextTick()
    expect(host.querySelectorAll('.dot-check')).toHaveLength(0)
    expect(host.querySelector('.think-step--done')).toBeNull()
  })

  it('only the backend completed event earns a step check', async () => {
    const { host, props } = mount(Panel, {
      status: 'streaming', isStreaming: true,
      thinkingEvents: [{ phase: 'problem_analysis', content: '说明金融概念', status: 'running' }],
    })
    expect(host.querySelectorAll('.dot-check')).toHaveLength(0)
    props.thinkingEvents = [{ phase: 'problem_analysis', content: '说明金融概念', status: 'completed' }]
    await nextTick()
    expect(host.querySelectorAll('.dot-check')).toHaveLength(1)
  })

  it('restored failures keep their failure label without inventing any steps', async () => {
    const { host } = mount(Panel, { status: 'error', fulfillment: 'failed', query: 'PE是什么？' })
    expect(host.querySelector('.think-mini-title').textContent).toBe('执行失败')
    host.querySelector('.think-mini-header').click()
    await nextTick()
    expect(host.querySelectorAll('.think-step')).toHaveLength(0)
  })

  it('an event with no completion status remains unconfirmed', async () => {
    const { host } = mount(Panel, {
      status: 'done', fulfillment: 'partial',
      thinkingEvents: [{ phase: 'agent_observation', content: '核对数据范围' }],
    })
    host.querySelector('.think-mini-header').click()
    await nextTick()
    expect(host.querySelectorAll('.dot-check')).toHaveLength(0)
  })

  it('education metadata survives normalization without fabricated data provenance', () => {
    const research = normalizeResearchMetadata({
      response_kind: 'education', fulfillment: 'fulfilled',
      knowledge_basis: 'reviewed_investor_education', coverage: '金融基础知识，不含个股实时数据',
    })
    expect(research.responseKind).toBe('education')
    expect(research.coverage).not.toBe('已验证数据范围')
    const { host } = mount(StatusCard, { research })
    expect(host.textContent).toContain('金融知识解答')
    expect(host.textContent).not.toMatch(/数据截至时间|未提供/)
  })

  it('missing company identity requests clarification instead of a generic data shortage', () => {
    const research = normalizeResearchMetadata({ fulfillment: 'unavailable', reason_code: 'COMPANY_NOT_RESOLVED' })
    expect(research.title).toBe('请确认查询对象')
    expect(research.reason).toContain('公司名称')
  })
})
