import events from '../../../backend/tests/fixtures/chat_r2_answer_protocol.json'
import { describe, expect, it } from 'vitest'
import { parseSseStream } from '../api/chat.js'
import { normalizeChatEvent } from '../utils/chatEventNormalizer.js'
import { applyChatUiEvent } from '../utils/chatReducer.js'

// The Python SSE regression asserts that these exact answer events are emitted.
const fullText = events[1].payload.full_text

async function applyWireEvents(sequence) {
  const body = new ReadableStream({
    start(controller) {
      const encoder = new TextEncoder()
      for (const event of sequence) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`))
      }
      controller.close()
    },
  })
  const message = {
    content: '', answerContent: '', isStreaming: true, reasoningSteps: [],
    toolTrace: [], agentTrace: [], thinkingItems: [],
  }
  const snapshots = []
  await parseSseStream(body.getReader(), (type, payload) => {
    applyChatUiEvent(message, normalizeChatEvent(type, payload))
    snapshots.push([message.content, message.answerContent])
  })
  return snapshots
}

describe('checked answer event contract', () => {
  it('preserves one copy of the body at every event in the backend fixture', async () => {
    expect(await applyWireEvents(events)).toEqual(events.map(() => [fullText, fullText]))
  })

  it('ignores duplicate delta from the older full-text-first sequence', async () => {
    expect(await applyWireEvents([events[1], events[0], events[2]]))
      .toEqual(events.map(() => [fullText, fullText]))
  })
})
