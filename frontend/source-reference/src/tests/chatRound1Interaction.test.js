import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatCopilotView from '../views/ChatCopilotView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../components/AppHeader.vue', () => ({ default: { template: '<header />' } }))
vi.mock('../components/chat/ConversationMarkers.vue', () => ({ default: { template: '<div />' } }))

const sessionId = 'chat-round1-session'
const session = { session_id: sessionId, messages: [] }
const progress = 'data: {"event_type":"agent_started","payload":{}}\n\n'
const frame = (event_type, payload) => `data: ${JSON.stringify({ event_type, payload })}\n\n`
const json = (body, status = 200) => new Response(JSON.stringify(body), { status })
const stream = (body) => new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
const confirmation = { id: 'server-confirmation', status: 'pending', text: '确认加入自选股？' }
const storedMessage = { message_id: 'persisted-assistant', role: 'assistant', content: '', confirmation }
let app
let el

function mountChat(fetcher) {
  vi.stubGlobal('fetch', fetcher)
  el = document.createElement('div')
  document.body.append(el)
  app = createApp(ChatCopilotView).use(createPinia())
  app.mount(el)
}

async function send(text = '600519 半年报怎么样') {
  await nextTick()
  const input = el.querySelector('.chat-textarea')
  await vi.waitFor(() => expect(input.disabled).toBe(false))
  input.value = text
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await nextTick()
  const button = el.querySelector('.chat-send-btn')
  await vi.waitFor(() => expect(button.disabled).toBe(false))
  button.click()
}

function withSession(onStream) {
  return vi.fn(async (url, options) => {
    if (url.endsWith('/messages/stream')) return onStream(options)
    if (url.endsWith('/messages')) return json({ answer: '不应出现的同步答复' })
    if (url.endsWith(`/sessions/${sessionId}`)) return json(session)
    return json({ items: [] })
  })
}

beforeEach(() => {
  localStorage.setItem('ta_token', 'isolated-token')
  localStorage.setItem('ta_chat_session_id', sessionId)
})
afterEach(() => {
  app?.unmount()
  el?.remove()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.useRealTimers()
  localStorage.clear()
  sessionStorage.clear()
})

describe('round 1 chat interaction safety', () => {
  it.each([['empty', ''], ['progress only', progress]])('marks an %s stream as interrupted without a sync POST', async (_case, body) => {
    const fetcher = withSession(() => stream(body))
    mountChat(fetcher)
    await send()
    await vi.waitFor(() => expect(el.textContent).toContain('连接中断，未收到完整结果'))
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/messages/stream'))).toHaveLength(1)
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/messages'))).toHaveLength(0)
    expect(el.textContent).not.toContain('分析完成')
    expect(el.querySelector('.chat-textarea').disabled).toBe(false)
  })

  it('keeps an explicit terminal answer when the transport closes before agent_completed', async () => {
    const fetcher = withSession(() => stream(progress + frame('answer_completed', { answer: '已提交的正文', status: 'completed' })))
    mountChat(fetcher)
    await send()
    await vi.waitFor(() => expect(el.textContent).toContain('已提交的正文'))
    expect(el.textContent).not.toContain('连接中断')
    expect(el.querySelector('.chat-textarea').disabled).toBe(false)
  })

  it('does not publish a partial body even if agent_completed declares a longer answer', async () => {
    const body = frame('answer_delta', { delta: '正文片段' }) +
      frame('agent_completed', { answer_length: 20, status: 'completed' })
    mountChat(withSession(() => stream(body)))
    await send()
    await vi.waitFor(() => expect(el.textContent).toContain('连接中断'))
    expect(el.textContent).not.toContain('正文片段')
    expect(el.textContent).not.toContain('分析完成')
  })

  it('keeps an explicit failed terminal even if the stream disconnects immediately', async () => {
    mountChat(withSession(() => stream(frame('answer_completed', { answer: '回答生成失败', status: 'failed' }))))
    await send()
    await vi.waitFor(() => expect(el.textContent).toContain('回答生成失败'))
    expect(el.textContent).not.toContain('连接中断')
    expect(el.textContent).not.toContain('分析完成')
  })

  it.each([401, 403, 429, 503])('preserves HTTP %s without switching protocols', async (status) => {
    const fetcher = withSession(() => json({ detail: { message: '拒绝本次发送' } }, status))
    mountChat(fetcher)
    await send()
    await vi.waitFor(() => expect(el.textContent).toContain(`HTTP ${status}`))
    if (status !== 401) expect(el.textContent).toContain('拒绝本次发送')
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/messages'))).toHaveLength(0)
  })

  it.each(['stop', 'timeout'])('aborts the active SSE on %s and does not show success', async (action) => {
    let signal
    const fetcher = withSession((options) => {
      signal = options.signal
      return new Response(new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(progress))
          signal.addEventListener('abort', () => controller.error(new DOMException('Aborted', 'AbortError')), { once: true })
        },
      }), { headers: { 'Content-Type': 'text/event-stream' } })
    })
    mountChat(fetcher)
    await nextTick()
    await vi.waitFor(() => expect(el.querySelector('.chat-textarea').disabled).toBe(false))
    if (action === 'timeout') vi.useFakeTimers()
    await send()
    await vi.waitFor(() => expect(signal).toBeDefined())
    if (action === 'stop') {
      el.querySelector('.chat-soft-timeout .btn-stop').click()
    } else {
      await vi.advanceTimersByTimeAsync(120_000)
    }
    await nextTick()
    expect(signal.aborted).toBe(true)
    expect(el.textContent).toContain(action === 'stop' ? '已停止接收' : '等待超时，未收到完整结果')
    expect(el.textContent).not.toContain('分析完成')
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/messages'))).toHaveLength(0)
  })

  it('keeps the draft on session creation failure and retries opening only on user action', async () => {
    localStorage.removeItem('ta_chat_session_id')
    let available = false
    const fetcher = vi.fn(async (url, options) => {
      if (url.endsWith('/sessions') && options.method === 'POST') {
        return available ? json(session, 201) : json({ detail: '服务暂时不可用' }, 503)
      }
      return json({ items: [] })
    })
    mountChat(fetcher)
    await send('必须保留的输入')
    await vi.waitFor(() => expect(el.querySelector('.chat-textarea').disabled).toBe(false))
    await vi.waitFor(() => expect(el.querySelector('.chat-textarea').value).toBe('必须保留的输入'))
    expect(el.textContent).toContain('暂时无法打开会话')
    expect(el.querySelector('.msg-row--assistant')).toBeNull()
    available = true
    el.querySelector('.chat-session-error button').click()
    await vi.waitFor(() => expect(el.querySelector('.chat-session-error')).toBeNull())
    expect(el.querySelector('.chat-textarea').value).toBe('必须保留的输入')
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/messages'))).toHaveLength(0)
  })

  it.each([
    ['confirmed', '已确认'], ['failed', '执行失败'], ['expired', '操作已超时'], ['cancelled', '已取消'],
  ])('renders the returned confirmation state %s', async (status, label) => {
    let finish
    const fetcher = vi.fn(async (url, options) => {
      if (url.endsWith('/confirm')) {
        expect(JSON.parse(options.body)).toEqual({ confirmation_id: confirmation.id, confirmed: status !== 'cancelled' })
        return new Promise(resolve => { finish = resolve })
      }
      if (url.endsWith(`/sessions/${sessionId}`)) return json({ ...session, messages: [storedMessage] })
      return json({ items: [] })
    })
    mountChat(fetcher)
    const selector = status === 'cancelled' ? '.confirm-btn--cancel' : '.confirm-btn--ok'
    await vi.waitFor(() => expect(el.querySelector(selector)?.disabled).toBe(false))
    el.querySelector(selector).click()
    await vi.waitFor(() => expect(el.querySelector('.confirm-resolved').textContent).toContain('正在核对操作状态'))
    expect(el.querySelector('.confirm-card').textContent).not.toContain('已确认')
    finish(json({ status, answer: '', cards: [], tool_events: [] }))
    await vi.waitFor(() => expect(el.querySelector('.confirm-resolved').textContent).toContain(label))
  })

  it.each(['conflict', 'lost response'])('reads persisted confirmation after %s without repeating the action', async (failure) => {
    let reads = 0
    const fetcher = vi.fn(async (url) => {
      if (url.endsWith('/confirm')) {
        if (failure === 'conflict') return json({ detail: 'already processed' }, 409)
        throw new TypeError('Network connection lost')
      }
      if (url.endsWith(`/sessions/${sessionId}`)) {
        const status = reads++ ? 'cancelled' : 'pending'
        return json({ ...session, messages: [{ ...storedMessage, confirmation: { ...confirmation, status } }] })
      }
      return json({ items: [] })
    })
    mountChat(fetcher)
    await vi.waitFor(() => expect(el.querySelector('.confirm-btn--ok')?.disabled).toBe(false))
    el.querySelector('.confirm-btn--ok').click()
    await vi.waitFor(() => expect(el.querySelector('.confirm-resolved')?.textContent).toContain('已取消'))
    expect(reads).toBe(2)
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/confirm'))).toHaveLength(1)
  })
})

describe('round 2 chat recovery', () => {
  const question = '提交后丢失响应'

  function clickAction(label) {
    const button = [...el.querySelectorAll('.msg-action-btn')].findLast(item => item.textContent.trim() === label)
    expect(button?.disabled).toBe(false)
    button.click()
  }

  it('reads the original turn without sending again and gives regeneration a different ID', async () => {
    const sends = []
    let reads = 0
    const fetcher = vi.fn(async (url, options) => {
      if (url.endsWith('/messages/stream')) {
        sends.push(JSON.parse(options.body))
        return stream('')
      }
      if (url.includes('/turns/')) {
        if (reads++ === 0) return json({ detail: 'temporarily unavailable' }, 503)
        const key = url.split('/').at(-1)
        return json({
          client_turn_id: key, status: 'completed',
          result: { message_id: 'original-user', assistant_message_id: 'original-assistant', status: 'completed',
            answer: '已恢复原正文', metadata: { client_turn_id: key } },
        })
      }
      if (url.endsWith(`/sessions/${sessionId}`)) return json({ ...session, turn_protocol: 1 })
      return json({ items: [] })
    })
    mountChat(fetcher)
    await send(question)
    await vi.waitFor(() => expect(reads).toBe(1))
    await vi.waitFor(() => expect(el.querySelector('.msg-action-bar--ai button:nth-child(2)')?.disabled).toBe(false))
    clickAction('恢复原轮次')
    await vi.waitFor(() => expect(el.textContent).toContain('已恢复原正文'))
    expect(sends).toHaveLength(1)
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/turns/')).every(([url]) => url.endsWith(sends[0].client_turn_id))).toBe(true)
    clickAction('重新生成')
    await vi.waitFor(() => expect(sends).toHaveLength(2))
    expect(sends[0].client_turn_id).not.toBe(sends[1].client_turn_id)
  })

  it('restores a committed failure as a failure', async () => {
    mountChat(vi.fn(async url => url.endsWith(`/sessions/${sessionId}`)
      ? json({ ...session, turn_protocol: 1, messages: [
        { message_id: 'user', role: 'user', content: question },
        { message_id: 'failed-answer', role: 'assistant', content: '已保存失败正文', metadata: { status: 'failed' } },
      ] })
      : json({ items: [] })))
    await vi.waitFor(() => expect(el.textContent).toContain('已保存失败正文'))
    expect(el.querySelector('.think-mini-title').textContent).toBe('执行失败')
  })

  it.each([false, true])('only allows an explicit same-ID resend when rollout is enabled (%s)', async enabled => {
    vi.stubEnv('VITE_CHAT_TURN_RESEND', String(enabled))
    const sends = []
    const fetcher = vi.fn(async (url, options) => {
      if (url.endsWith('/messages/stream')) {
        sends.push(JSON.parse(options.body))
        return stream('')
      }
      if (url.includes('/turns/')) return json({ detail: 'CHAT_TURN_NOT_FOUND' }, 404)
      if (url.endsWith(`/sessions/${sessionId}`)) return json({ ...session, turn_protocol: 1 })
      return json({ items: [] })
    })
    mountChat(fetcher)
    await send(question)
    await vi.waitFor(() => expect(fetcher.mock.calls.some(([url]) => url.includes('/turns/'))).toBe(true))
    expect(sends).toHaveLength(1)
    if (enabled) {
      await vi.waitFor(() => expect(el.textContent).toContain('发送原轮次'))
      clickAction('发送原轮次')
      await vi.waitFor(() => expect(sends).toHaveLength(2))
      expect(sends[1]).toEqual(sends[0])
    } else {
      expect(el.textContent).not.toContain('发送原轮次')
    }
  })
})

describe('committed answer evidence', () => {
  const messageId = 'persisted-evidence-answer'
  const answer = '已保存行情'
  const metadata = { evidence_available: true }
  const snapshot = {
    message_id: messageId,
    payload: {
      facts: [{
        metric: 'close', canonical_value: '1290.88', display_value: '1,290.88',
        display_unit: '元', as_of: '2026-09-09', source: 'tushare',
      }],
    },
  }
  const terminal = frame('agent_completed', {
    assistant_message_id: messageId, status: 'completed', metadata,
  })
  const evidencePath = `/sessions/${sessionId}/messages/${messageId}/evidence`

  it.each(['stream', 'missing terminal', 'history'])('opens one evidence request for %s', async origin => {
    const fetcher = vi.fn(async (url, options) => {
      if (url.endsWith(evidencePath)) return json(snapshot)
      if (url.endsWith('/messages/stream')) {
        const { client_turn_id } = JSON.parse(options.body)
        const body = frame('turn_state', { client_turn_id, status: 'completed' }) +
          frame('answer_completed', { answer, status: 'completed' }) +
          frame('message_persisted', { assistant_message_id: messageId })
        return stream(body + (origin === 'stream' ? terminal : ''))
      }
      if (url.includes('/turns/')) {
        return json({
          client_turn_id: url.split('/').at(-1), status: 'completed',
          result: { message_id: 'user', assistant_message_id: messageId, answer, metadata },
        })
      }
      if (url.endsWith(`/sessions/${sessionId}`)) {
        const messages = origin === 'history'
          ? [{ message_id: messageId, role: 'assistant', content: answer, metadata }]
          : []
        return json({ ...session, messages, turn_protocol: 1 })
      }
      return json({ items: [] })
    })
    mountChat(fetcher)
    if (origin !== 'history') await send('600519行情')
    await vi.waitFor(() => expect(el.querySelector('.chat-evidence-toggle')?.textContent).toBe('查看证据'))
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith(evidencePath))).toHaveLength(0)
    const toggle = el.querySelector('.chat-evidence-toggle')
    toggle.click()
    toggle.click()
    toggle.click()
    await vi.waitFor(() => expect(el.querySelector('.chat-evidence tbody tr')?.textContent).toContain('1,290.88'))
    expect(el.querySelector('.chat-evidence tbody tr').textContent).toContain('2026-09-09')
    expect(el.querySelector('.chat-evidence tbody tr').textContent).not.toMatch(/tushare/i)
    toggle.click()
    toggle.click()
    const reads = fetcher.mock.calls.filter(([url]) => url.endsWith(evidencePath))
    expect(reads).toHaveLength(1)
    expect(reads[0][1].cache).toBe('no-store')
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/turns/'))).toHaveLength(origin === 'missing terminal' ? 1 : 0)
  })

  it.each([404, 503])('keeps the answer and hides evidence on HTTP %s', async status => {
    const fetcher = vi.fn(async url => {
      if (url.endsWith(evidencePath)) return json({ detail: 'private error' }, status)
      if (url.endsWith(`/sessions/${sessionId}`)) {
        return json({ ...session, messages: [{ message_id: messageId, role: 'assistant', content: answer, metadata }] })
      }
      return json({ items: [] })
    })
    mountChat(fetcher)
    await vi.waitFor(() => expect(el.querySelector('.chat-evidence-toggle')).not.toBeNull())
    el.querySelector('.chat-evidence-toggle').click()
    await vi.waitFor(() => expect(el.textContent).toContain(status === 404 ? '证据暂不可用' : '无法读取或核验证据'))
    expect(el.textContent).toContain(answer)
    expect(el.textContent).not.toContain('private error')
    expect(el.querySelector('.chat-evidence table')).toBeNull()
  })

  it.each([
    ['company_news', {
      evidence_id: 'news-1', title: '<strong>已核验公告</strong>', source_url: 'https://static.cninfo.com.cn/fixture.pdf',
      published_at: '2026-11-08', available_at: '2026-11-08T15:59:59Z', time_precision: 'date',
    }, '<strong>已核验公告</strong>'],
    ['industry_hot_stocks', {
      evidence_id: 'rank-1', rank: 1, symbol: '688146', name: '中船特气', score: 0.82,
      trade_date: '2026-11-09', source: 'akshare_stock_zh_a_spot',
    }, '0.8200', {
      ranking_kind: 'close', trade_date: '2026-11-10', source: 'tushare_daily',
      eligible_count: 184, constituent_count: 188, coverage_pct: 97.9, constituent_version: 'version-sha256',
    }],
  ])('replays the %s snapshot from persisted history', async (kind, record, expected, scope) => {
    const fetcher = vi.fn(async url => {
      if (url.endsWith(evidencePath)) return json({ message_id: messageId, payload: {
        version: 2, kind, records: [record], source_count: 1, scope,
      } })
      if (url.endsWith(`/sessions/${sessionId}`)) {
        return json({ ...session, messages: [{ message_id: messageId, role: 'assistant', content: answer, metadata }] })
      }
      return json({ items: [] })
    })
    mountChat(fetcher)
    await vi.waitFor(() => expect(el.querySelector('.chat-evidence-toggle')).not.toBeNull())
    el.querySelector('.chat-evidence-toggle').click()
    await vi.waitFor(() => expect(el.querySelector('.chat-evidence tbody tr')?.textContent).toContain(expected))
    expect(el.querySelectorAll('.chat-evidence tbody tr')).toHaveLength(1)
    expect(el.querySelector('.chat-evidence tbody strong')).toBeNull()
    if (kind === 'company_news') {
      expect(el.querySelector('.chat-evidence tbody a').href).toBe(record.source_url)
      expect(el.querySelector('.chat-evidence tbody a').rel).toBe('noopener noreferrer')
    }
    if (scope) {
      const evidence = el.querySelector('.chat-evidence-panel').textContent
      expect(el.querySelector('.chat-evidence-panel').textContent).not.toMatch(/tushare/i)
      for (const value of ['收盘榜', '2026-11-10', '184/188 (97.9%)', 'version-sha256']) {
        expect(evidence).toContain(value)
      }
    }
    expect(fetcher.mock.calls.filter(([url]) => url.endsWith(evidencePath))).toHaveLength(1)
  })
})
