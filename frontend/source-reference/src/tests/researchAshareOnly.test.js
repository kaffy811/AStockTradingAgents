import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import StockInputPanel from '../components/StockInputPanel.vue'
import HomeHeroPanel from '../components/HomeHeroPanel.vue'
import DiscoveryPanel from '../components/DiscoveryPanel.vue'
import RecentSearchList from '../components/RecentSearchList.vue'
import AboutProductPanel from '../components/AboutProductPanel.vue'
import { onlyAshares, researchSelection } from '../utils/researchMarket.js'
import { setLocale } from '../utils/i18n.js'
import { EXAMPLES } from '../utils/warningMap.js'

vi.mock('../components/StockSearchBox.vue', () => ({ default: {
  props: ['symbol', 'market', 'disabled'],
  template: '<input :value="symbol" :disabled="disabled" @input="$emit(\'update:symbol\', $event.target.value)">',
} }))
const mounted = []
function mount(component, props = {}) {
  const host = document.createElement('div'); document.body.appendChild(host)
  const app = createApp(component, props); const vm = app.mount(host)
  mounted.push(() => { app.unmount(); host.remove() })
  return { host, vm }
}
afterEach(() => {
  mounted.splice(0).forEach(clean => clean()); localStorage.clear(); setLocale('zh-CN')
})

describe('A-share-only research entry', () => {
  it.each(['HK', 'US'])('does not relabel a legacy %s ticker as an A share', async market => {
    const analyze = vi.fn()
    const { host, vm } = mount(StockInputPanel, { initialMarket: market, initialSymbol: '00700', onAnalyze: analyze })
    expect([...host.querySelectorAll('option')].map(o => o.value)).toEqual(['CN'])
    expect(host.querySelector('input').value).toBe('')
    vm.fill(market, 'AAPL'); await nextTick()
    expect(host.querySelector('input').value).toBe('')
    expect(host.querySelector('button').disabled).toBe(true)
    expect(analyze).not.toHaveBeenCalled()
    vm.fill('CN', '600519'); await nextTick(); host.querySelector('button').click()
    expect(analyze).toHaveBeenCalledWith({ market: 'CN', symbol: '600519' })
  })
  it('drops non-A-share URL and dashboard selections without changing stored records', () => {
    expect(researchSelection('HK', '00700')).toEqual({ market: 'CN', symbol: '' })
    expect(researchSelection('US', 'AAPL')).toEqual({ market: 'CN', symbol: '' })
    expect(researchSelection(undefined, '600519')).toEqual({ market: 'CN', symbol: '600519' })
    const records = [{ market: 'HK', symbol: '00700' }, { market: 'CN', symbol: '600519' }]
    expect(onlyAshares(records)).toEqual([records[1]])
    expect(records).toHaveLength(2)
    expect(EXAMPLES.every(x => x.market === 'CN')).toBe(true)
  })
  it('hides legacy non-A-share local history in both recommendation and recent chips', async () => {
    const raw = JSON.stringify([{ market: 'HK', symbol: '00700', stock_name: '腾讯控股', count: 8 },
      { market: 'CN', symbol: '600519', stock_name: '贵州茅台', count: 2 }])
    localStorage.setItem('tradingagents:recent_searches:v1', raw)
    const recent = mount(RecentSearchList), discover = mount(DiscoveryPanel)
    await nextTick()
    for (const { host } of [recent, discover]) {
      expect(host.textContent).toContain('600519')
      expect(host.textContent).not.toMatch(/00700|腾讯|9988|阿里/)
    }
    expect(localStorage.getItem('tradingagents:recent_searches:v1')).toBe(raw)
  })
  it.each(['zh-CN', 'en-US', 'zh-TW', 'ja-JP', 'ko-KR', 'es-ES'])('advertises only A shares in %s', locale => {
    setLocale(locale)
    const { host } = mount(HomeHeroPanel)
    expect(host.textContent).not.toMatch(/港股|香港株|홍콩|Hong Kong|HK Stocks|Acciones HK/)
    expect(host.querySelectorAll('.hero-chip')).toHaveLength(5)
  })
  it('keeps the research product description within A shares', async () => {
    const { host } = mount(AboutProductPanel)
    host.querySelector('.about-toggle').click(); await nextTick()
    expect(host.textContent).toContain('A 股搜索')
    expect(host.textContent).not.toContain('港股')
  })
})
