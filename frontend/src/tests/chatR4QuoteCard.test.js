import { createApp, h } from 'vue'
import { expect, it } from 'vitest'
import ChatResultCard from '../components/chat/ChatResultCard.vue'

function renderQuote(data) {
  const host = document.createElement('div')
  const app = createApp({
    render: () => h(ChatResultCard, {
      card: {
        type: 'stock_summary',
        data: { name: '测试证券', market: 'CN', symbol: '600036', ...data },
      },
    }),
  })
  app.mount(host)
  const content = host.textContent
  app.unmount()
  return content
}

it('shows the currency, observation time, and stale status of a dated cached quote', () => {
  const content = renderQuote({
    price: '123.45', changePct: '+1.18%', currency: 'CNY', quoteStatus: 'stale',
    asOf: '2024-07-01T07:00:00+00:00',
  })
  expect(content).toContain('123.45 CNY')
  expect(content).toContain('过期缓存报价')
  expect(content).toContain('2024-07-01T07:00:00+00:00')
})

it('hides numbers from old cards without an observation time', () => {
  const content = renderQuote({
    price: '123.45', changePct: '+1.18%', currency: 'CNY', summary: '当前价 123.45',
  })
  expect(content).toContain('报价观察时间未提供')
  expect(content).not.toContain('123.45')
  expect(content).not.toContain('+1.18%')
})
