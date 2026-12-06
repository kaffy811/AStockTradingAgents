import { createApp, h, nextTick, reactive } from 'vue'
import { expect, it } from 'vitest'
import progress from '../../../backend/tests/fixtures/chat_r3_tool_progress.json'
import ChatReasoningPanel from '../components/chat/ChatReasoningPanel.vue'
import { parseSseStream } from '../api/chat.js'
import { normalizeChatEvent } from '../utils/chatEventNormalizer.js'
import { applyChatUiEvent } from '../utils/chatReducer.js'

it('renders status from the backend wire and hides legacy quote values in the panel', async () => {
  const legacy = {
    event_type: 'tool_completed',
    payload: { tool_event: { name: 'get_quote_tool', status: 'failed', summary: '9876.54 于 2099-01-01' } },
  }
  const message = reactive({ isStreaming: true, reasoningSteps: [], toolTrace: [], thinkingItems: [] })
  const host = document.createElement('div')
  const app = createApp({
    render: () => h(ChatReasoningPanel, {
      isStreaming: true,
      status: 'streaming',
      reasoningSteps: message.reasoningSteps,
      toolTrace: [...message.toolTrace, { name: 'stock_quote_tool', detail: '旧记录 9876.54' }],
    }),
  })
  app.mount(host)
  const reader = new ReadableStream({
    start(controller) {
      const encoder = new TextEncoder()
      for (const event of [progress, legacy]) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`))
      }
      controller.close()
    },
  }).getReader()
  try {
    const renders = []
    await parseSseStream(reader, (type, payload) => {
      applyChatUiEvent(message, normalizeChatEvent(type, payload))
      renders.push(nextTick().then(() => host.textContent))
    })
    expect(renders).toHaveLength(2)
    for (const text of await Promise.all(renders)) {
      expect(text).toContain('查询')
      expect(text).not.toContain('9876.54')
      expect(text).not.toContain('2099-01-01')
    }
    expect(message.toolTrace.find(step => step.key === 'tool:stock_quote_tool')?.status).toBe('error')
  } finally {
    app.unmount()
  }
})
